#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""
Offline tests: no Pico and no target required.

They check the host-side TAP model, the TAP.7 encoding and the CC26x0
bring-up sequence against the behaviour described in the OpenOCD cJTAG
patches (10151 for the encoding, 10276 for the TI sequence).
"""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cjtagctl as cjtag
from cjtagctl import (
    TAP_NEXT,
    TapController,
    bits_to_bytes,
    bits_to_hex,
    bits_to_int,
    bytes_to_bits,
    cc26x0_bringup,
    hex_to_bits,
    int_to_bits,
    tms_path,
)


class FakeLink:
    """Mimics the firmware contract closely enough to test the host."""

    def __init__(self):
        self.state = "RESET"
        self.fmt = "jscan0"
        self.log = []
        self.batch_seq = 0

    # -- helpers ------------------------------------------------------
    def _learn(self, state=None, fmt=None):
        if state is not None:
            self.state = state
        if fmt is not None:
            self.fmt = fmt

    # -- protocol -----------------------------------------------------
    def info(self):
        return "cjtagctl fake"

    def set_speed(self, khz):
        self.log.append(("speed", khz))

    def set_format(self, fmt):
        self.fmt = fmt
        self.log.append(("format", fmt))

    def escape(self, edges):
        self.log.append(("escape", edges))
        if edges >= 8:
            self.state = "RESET"
            self.fmt = "jscan0"

    def move_bits(self, bits):
        for bit in bits:
            self.state = TAP_NEXT[self.state][bit & 1]
        self.log.append(("move", len(bits)))

    def raw_bits(self, bits, endstate=None):
        self.log.append(("raw", len(bits), endstate))
        if endstate is not None:
            self.state = endstate

    def slow_bits(self, bits):
        self.log.append(("slow", len(bits)))

    def scan_bits(self, tdi):
        if self.state not in ("DRSHIFT", "IRSHIFT"):
            raise AssertionError(f"scan in {self.state}")
        self.log.append(("scan", len(tdi), tuple(tdi)))
        # The firmware drives TMS = 1 on the last scan bit.
        self.state = "IREXIT1" if self.state == "IRSHIFT" else "DREXIT1"
        return [0] * len(tdi)

    def scan_bits_batch(self, packets):
        if not packets:
            return []
        if self.state not in ("DRSHIFT", "IRSHIFT"):
            raise AssertionError(f"batch in {self.state}")
        nbits = len(packets[0])
        if any(len(packet) != nbits for packet in packets):
            raise AssertionError("mixed width batch")
        self.log.append(("batch", nbits, len(packets)))
        # Keep the individual packets visible to the existing helpers, the
        # way the firmware performs one DR scan per packet.
        for packet in packets:
            self.log.append(("scan", nbits, tuple(packet)))
        # Deterministic TDO so tests can check which packets the caller keeps.
        seq = self.batch_seq
        self.batch_seq += 1
        self.state = "DREXIT1"
        return [int_to_bits(((seq << 16) + index) << 3, nbits)
                for index in range(len(packets))]

    def drscan_batch_script(self, pre, packets, post):
        if pre:
            self.move_bits(pre)
        tdo = self.scan_bits_batch(packets)
        if post:
            self.move_bits(post)
        return tdo

    def scan_script(self, ops):
        if not ops:
            return []
        self.log.append(("script", tuple((kind, len(bits))
                                         for kind, bits in ops)))
        tdo = []
        for kind, bits in ops:
            if kind == "move":
                for bit in bits:
                    self.state = TAP_NEXT[self.state][bit & 1]
                self.log.append(("move", len(bits)))
            elif kind == "scan":
                if self.state not in ("DRSHIFT", "IRSHIFT"):
                    raise AssertionError(f"scan in {self.state}")
                self.log.append(("scan", len(bits), tuple(bits)))
                self.state = ("IREXIT1" if self.state == "IRSHIFT"
                              else "DREXIT1")
                tdo.append([0] * len(bits))
            else:
                raise AssertionError(kind)
        return tdo

    def clocks(self, cycles):
        self.log.append(("clocks", cycles))

    def close(self):
        pass


class ModelTests(unittest.TestCase):
    def test_c_table_matches_host_table(self):
        """The firmware and host must agree on every TAP transition."""
        import pathlib
        import re

        source = pathlib.Path(__file__).resolve().parent.parent / "firmware" / "tap.c"
        text = source.read_text()
        entries = re.findall(
            r"\[TAP_([A-Z0-9]+)\]\s*=\s*\{\s*TAP_([A-Z0-9]+),\s*TAP_([A-Z0-9]+)\s*\}",
            text,
        )
        self.assertEqual(len(entries), len(TAP_NEXT))
        c_table = {state: (low, high) for state, low, high in entries}
        self.assertEqual(c_table, TAP_NEXT)

    def test_shortest_paths(self):
        self.assertEqual(tms_path("RESET", "IDLE"), ["RESET", "IDLE"])
        self.assertEqual(
            tms_path("IDLE", "DRSHIFT"),
            ["IDLE", "DRSELECT", "DRCAPTURE", "DRSHIFT"],
        )
        self.assertEqual(
            tms_path("DRSHIFT", "IDLE"),
            ["DRSHIFT", "DREXIT1", "DRUPDATE", "IDLE"],
        )

    def test_bit_packing(self):
        bits = [1, 0, 0, 1, 1, 0, 0, 0, 1]
        text = bits_to_hex(bits)
        self.assertEqual(hex_to_bits(text, len(bits)), bits)
        self.assertEqual(bits_to_int(bits), 0b1_0001_1001)

    def test_check_packet_bit_patterns(self):
        # IEEE 1149.7 11.7.9 and OpenOCD cjtag_add_chk_pkt().
        self.assertEqual(TapController.check_packet_bits(4), [0, 0, 0, 0])
        self.assertEqual(TapController.check_packet_bits(5), [0, 1, 0, 0, 0])
        self.assertEqual(TapController.check_packet_bits(6), [0, 0, 1, 0, 0, 0])
        self.assertEqual(TapController.check_packet_bits(7), [0, 1, 0, 1, 0, 0, 0])


class Tap7Tests(unittest.TestCase):
    def test_control_level_end_state(self):
        link = FakeLink()
        tap = TapController(link)
        tap.state = link.state = "RESET"

        link.raw_bits([1] * 10, endstate="RESET")
        tap.state = "RESET"

        tap.tap7_control_level(2)
        self.assertEqual(tap.state, "IDLE")
        self.assertEqual(link.state, "IDLE")

    def test_command_ends_in_idle(self):
        link = FakeLink()
        tap = TapController(link)
        tap.state = link.state = "IDLE"

        tap.tap7_command(cjtag.STC1, 1)
        self.assertEqual(link.state, "IDLE")

        tap.tap7_command(cjtag.STFMT, 9)
        self.assertEqual(link.state, "IDLE")

    def test_command_level_path_lengths(self):
        # Level 2 is two zero-bit DR scans and one one-bit scan.
        # Count the clocks of the pathmove in a fresh controller.
        link = FakeLink()
        tap = TapController(link)
        tap.state = link.state = "IDLE"

        start = len(link.log)
        tap.tap7_control_level(2)
        moves = [entry for entry in link.log[start:] if entry[0] == "move"]
        self.assertEqual(sum(entry[1] for entry in moves), 4 + 4 + 6)


class BringupTests(unittest.TestCase):
    def test_bringup_sequence(self):
        link = FakeLink()
        tap = TapController(link)
        tap.state = link.state = "RESET"

        cc26x0_bringup(link, tap, fmt="oscan1", speed_khz=5000,
                       settle_us=1000, verbose=False)

        self.assertEqual(link.fmt, "oscan1")
        self.assertEqual(tap.state, "IDLE")

        # The format must switch exactly once, after STFMT.
        formats = [entry for entry in link.log if entry[0] == "format"]
        self.assertEqual(formats, [("format", "jscan0"), ("format", "oscan1")])

        # The settle is the first clock burst: 1 ms worth of clocks, capped by
        # the link command limit (5000 kHz * 1000 us = 5000, capped to 4096).
        first_raw = next(entry for entry in link.log if entry[0] == "raw")
        self.assertEqual(first_raw[1], 4096)

        # Only the check packet appended by tap7_command is sent: STFMT cp(5),
        # CCE cp(4), STMC cp(4).  Adding another explicit packet on real
        # silicon breaks OScan1, so it is opt-in via explicit_check.
        slow = [entry[1] for entry in link.log if entry[0] == "slow"]
        self.assertEqual(slow, [5, 4, 4])

        # Once the advanced protocol is active each command gets one extra
        # scan-packet clock before its check packet body.
        raw = [entry[1] for entry in link.log if entry[0] == "raw"]
        # 5000 kHz * 1000 us = 5000 clocks, capped to 4096 by raw_bits.
        self.assertEqual(raw, [4096, 1, 1])

    def test_bringup_explicit_check_opt_in(self):
        link = FakeLink()
        tap = TapController(link)
        tap.state = link.state = "RESET"

        cc26x0_bringup(link, tap, fmt="oscan1", speed_khz=5000,
                       settle_us=1000, explicit_check=4, verbose=False)

        slow = [entry[1] for entry in link.log if entry[0] == "slow"]
        self.assertEqual(slow, [5, 4, 4, 4, 4, 4])

    def test_bringup_oscan2(self):
        link = FakeLink()
        tap = TapController(link)
        tap.state = link.state = "RESET"

        cc26x0_bringup(link, tap, fmt="oscan2", speed_khz=5000,
                       settle_us=1000, verbose=False)

        self.assertEqual(link.fmt, "oscan2")
        self.assertEqual(tap.state, "IDLE")
        slow = [entry[1] for entry in link.log if entry[0] == "slow"]
        self.assertEqual(slow, [5, 4, 4])
        raw = [entry[1] for entry in link.log if entry[0] == "raw"]
        # 5000 kHz * 1000 us = 5000 clocks, capped to 4096 by raw_bits.
        self.assertEqual(raw, [4096, 1, 1])


class SpeedTests(unittest.TestCase):
    """Host-side speed handling away from the 1 MHz default (no hardware)."""

    def test_speed_and_settle_across_rates(self):
        # The firmware caps the settle burst at 4096 clocks.  At 1 MHz a
        # 1000 us settle is 1000 clocks; other speeds scale it accordingly.
        cases = [(100, 100), (250, 250), (500, 500), (1000, 1000),
                 (2000, 2000), (5000, 4096)]
        for khz, expected in cases:
            with self.subTest(khz=khz):
                link = FakeLink()
                tap = TapController(link)
                tap.state = link.state = "RESET"
                cc26x0_bringup(link, tap, fmt="oscan1", speed_khz=khz,
                               settle_us=1000, verbose=False)
                self.assertEqual(link.log[0], ("speed", khz))
                first_raw = next(e for e in link.log if e[0] == "raw")
                self.assertEqual(first_raw[1], expected)
                self.assertEqual(tap.state, "IDLE")

    def test_speed_is_set_before_reset_escape(self):
        link = FakeLink()
        tap = TapController(link)
        tap.state = link.state = "RESET"
        cc26x0_bringup(link, tap, fmt="oscan2", speed_khz=4000,
                       settle_us=1000, reset_first=True, verbose=False)
        kinds = [entry[0] for entry in link.log]
        self.assertEqual(link.log[0], ("speed", 4000))
        self.assertLess(kinds.index("speed"), kinds.index("escape"))

    def test_pico_link_sends_k_command(self):
        calls = []
        link = object.__new__(cjtag.PicoLink)
        link.cmd = lambda line: calls.append(line)
        for khz in (100, 250, 2000, 5000):
            link.set_speed(khz)
        self.assertEqual(calls, ["K 100", "K 250", "K 2000", "K 5000"])


class RouteTests(unittest.TestCase):
    """ICEPick-C routing encoding and scan widths (no hardware)."""

    def _routed(self):
        link = FakeLink()
        tap = TapController(link)
        tap.state = link.state = "RESET"
        cjtag.cc26x0_route(link, tap, fmt="oscan2", speed_khz=5000,
                           settle_us=1000, reset_first=False, verbose=False)
        return link, tap

    @staticmethod
    def _scans(link):
        return [entry for entry in link.log if entry[0] == "scan"]

    @staticmethod
    def _value(entry):
        return bits_to_int(list(entry[2]))

    def test_icepick_router_encoding(self):
        # Values from OpenOCD tcl/target/ti/icepick.cfg.
        self.assertEqual(cjtag.icepick_router_value(1, 0x0, 0x1, 0x001000), 0x81001000)
        self.assertEqual(cjtag.icepick_router_value(1, 0x2, 0x0, 0x110048), 0xA0110048)
        self.assertEqual(cjtag.icepick_router_value(1, 0x2, 0x0, 0x112048), 0xA0112048)
        self.assertEqual(cjtag.icepick_router_value(1, 0x2, 0x0, 0x112148), 0xA0112148)

    def test_route_scan_sequence(self):
        link, _ = self._routed()
        scans = self._scans(link)
        self.assertEqual(len(scans), 11)

        self.assertEqual((scans[0][1], self._value(scans[0])), (6, cjtag.ICEPICK_IR_CONNECT))
        self.assertEqual((scans[1][1], self._value(scans[1])), (8, 0x89))
        expected = [
            (6, cjtag.ICEPICK_IR_ROUTER),
            (32, 0x81001000),
            (6, cjtag.ICEPICK_IR_ROUTER),
            (32, 0xA0110048),
            (6, cjtag.ICEPICK_IR_ROUTER),
            (32, 0xA0112048),
            (6, cjtag.ICEPICK_IR_ROUTER),
            (32, 0xA0112148),
            (6, cjtag.ICEPICK_IR_BYPASS),
        ]
        for entry, (width, value) in zip(scans[2:], expected):
            self.assertEqual((entry[1], self._value(entry)), (width, value))

    def test_cpu_ir_is_ten_bits_and_high_half_bypass(self):
        link, tap = self._routed()
        cjtag.cpu_irscan(tap, cjtag.CPU_IR_IDCODE)
        scan = self._scans(link)[-1]
        self.assertEqual(scan[1], cjtag.CHAIN_IR_BITS)
        self.assertEqual(self._value(scan), cjtag.CPU_IR_IDCODE | (cjtag.ICEPICK_IR_BYPASS << 4))

    def test_cpu_idcode_and_dap_scan_widths(self):
        link, tap = self._routed()
        cjtag.read_cpu_idcode(tap)
        scans = self._scans(link)
        ir, dr = scans[-2:]
        self.assertEqual((ir[1], self._value(ir)), (10, cjtag.CPU_IR_IDCODE))
        self.assertEqual(dr[1], 33)

        # dp_read packs two DR scans into one Q script and reuses cached IR.
        cjtag.dp_read(tap, cjtag.DP_CTRL_STAT)
        scans = self._scans(link)
        ir2, dr2, dr3 = scans[-3:]
        self.assertEqual((ir2[1], self._value(ir2)), (10, cjtag.CPU_IR_DPACC))
        self.assertEqual((dr2[1], dr3[1]), (cjtag.DAP_DR_BITS, cjtag.DAP_DR_BITS))


class MemApTests(unittest.TestCase):
    """AHB-AP memory access and GPIO pulse encoding (no hardware)."""

    def _routed(self):
        link = FakeLink()
        tap = TapController(link)
        tap.state = link.state = "RESET"
        cjtag.cc26x0_route(link, tap, fmt="oscan2", speed_khz=5000,
                           settle_us=1000, reset_first=False, verbose=False)
        return link, tap

    @staticmethod
    def _scans(link):
        return [entry for entry in link.log if entry[0] == "scan"]

    @staticmethod
    def _value(entry):
        return bits_to_int(list(entry[2]))

    @classmethod
    def _pairs(cls, scans):
        """Pair each 10-bit CPU IR scan with the 36-bit DAP scans that follow.

        The IR may be loaded once and then cached, so a DR scan can appear
        without an immediately preceding IR scan.
        """
        pairs = []
        ir = None
        for entry in scans:
            if entry[1] == cjtag.CHAIN_IR_BITS:
                ir = entry
                continue
            if entry[1] == cjtag.DAP_DR_BITS and ir is not None:
                pairs.append((ir, entry))
        return pairs

    def test_mem_ap_constants(self):
        self.assertEqual(cjtag.GPIO_BASE, 0x40022000)
        self.assertEqual(cjtag.IOC_BASE, 0x40081000)
        self.assertEqual(cjtag.GPIO_DOE, 0x400220D0)
        self.assertEqual(cjtag.MEM_AP_CSW_32BIT, 0xA2000012)
        self.assertEqual(cjtag.PRCM_PDCTL0, 0x4008212C)
        self.assertEqual(cjtag.PRCM_PDCTL1, 0x4008217C)
        self.assertEqual(cjtag.PRCM_GPIOCLKGR, 0x40082048)
        self.assertEqual(cjtag.PRCM_CLKLOADCTL, 0x40082028)
        self.assertEqual(cjtag.IOCFG_GPIO_INPUT & (1 << 29), 1 << 29)

    def test_dap_power_up_clears_sticky_errors(self):
        link, tap = self._routed()
        cjtag.dap_power_up(tap, settle_s=0)

        ctrl_writes = []
        for ir, dr in self._pairs(self._scans(link)):
            if self._value(ir) != cjtag.CPU_IR_DPACC:
                continue
            raw = self._value(dr)
            if raw & 0x7 != (cjtag.DP_CTRL_STAT << 1):
                continue
            ctrl_writes.append((raw >> 3) & 0xFFFFFFFF)

        self.assertTrue(ctrl_writes)
        self.assertTrue(ctrl_writes[0] & cjtag.CSYSPWRUPREQ)
        self.assertTrue(ctrl_writes[0] & cjtag.CDBGPWRUPREQ)
        self.assertEqual(ctrl_writes[0] & cjtag.CTRL_STAT_CLEAR,
                         cjtag.CTRL_STAT_CLEAR)

    def test_target_prepare_enables_periph_domain_and_gpio_clock(self):
        link, tap = self._routed()
        cjtag.target_prepare(tap)

        tar_writes = []
        for ir, dr in self._pairs(self._scans(link)):
            if self._value(ir) != cjtag.CPU_IR_APACC:
                continue
            raw = self._value(dr)
            if raw & 0x7 != (cjtag.MEM_AP_TAR_A << 1):
                continue
            tar_writes.append((raw >> 3) & 0xFFFFFFFF)

        self.assertIn(cjtag.PRCM_PDCTL0, tar_writes)
        self.assertIn(cjtag.PRCM_PDCTL1, tar_writes)
        self.assertIn(cjtag.PRCM_GPIOCLKGR, tar_writes)
        self.assertIn(cjtag.PRCM_CLKLOADCTL, tar_writes)

    def test_select_ap_encoding(self):
        link, tap = self._routed()
        cjtag.select_ap(tap, 0, 0)
        pairs = self._pairs(self._scans(link))
        ir, dr = pairs[-1]
        self.assertEqual((ir[1], self._value(ir)), (10, cjtag.CPU_IR_DPACC))
        self.assertEqual((self._value(dr) >> 3) & 0xFFFFFFFF, 0)

        cjtag.select_ap(tap, 1, 2)
        pairs = self._pairs(self._scans(link))
        ir, dr = pairs[-1]
        self.assertEqual((ir[1], self._value(ir)), (10, cjtag.CPU_IR_DPACC))
        self.assertEqual((self._value(dr) >> 3) & 0xFFFFFFFF, 0x01000020)

    def test_mem_write32_packet_sequence(self):
        link, tap = self._routed()
        cjtag.mem_write32(tap, 0x20000000, 0x12345678)

        ops = self._ap_ops(link)[-4:]
        expected = [
            (cjtag.MEM_AP_CSW_A, False, cjtag.MEM_AP_CSW_32BIT),
            (cjtag.MEM_AP_TAR_A, False, 0x20000000),
            (cjtag.MEM_AP_DRW_A, False, 0x12345678),
            (cjtag.MEM_AP_DRW_A, True, 0),
        ]
        self.assertEqual(ops, expected)

    def test_mem_write32_is_one_script(self):
        link, tap = self._routed()
        cjtag.mem_write32(tap, 0x20000000, 0x12345678)  # warm the cache
        link.log.clear()
        cjtag.mem_write32(tap, 0x20000004, 0xA5A5A5A5)

        scripts = [entry for entry in link.log if entry[0] == "script"]
        self.assertEqual(len(scripts), 1)
        scans = self._scans(link)
        # IR is cached after the warm-up, so only the 3 DR scans are emitted.
        self.assertEqual([entry[1] for entry in scans],
                         [cjtag.DAP_DR_BITS] * 3)

    def test_mem_read32_is_one_script(self):
        link, tap = self._routed()
        cjtag.mem_read32(tap, 0x20000000)  # warm the cache
        link.log.clear()
        cjtag.mem_read32(tap, 0x20000004)

        scripts = [entry for entry in link.log if entry[0] == "script"]
        self.assertEqual(len(scripts), 1)
        scans = self._scans(link)
        # IR is cached after the warm-up, so only the 3 DR scans are emitted.
        self.assertEqual([entry[1] for entry in scans],
                         [cjtag.DAP_DR_BITS] * 3)
        # TAR write, discard read, data read.
        self.assertEqual([(self._value(entry) & 0x7) >> 1
                          for entry in scans],
                         [cjtag.MEM_AP_TAR_A, cjtag.MEM_AP_DRW_A,
                          cjtag.MEM_AP_DRW_A])

    def test_ap_scan_script_rejects_too_many_packets(self):
        link, tap = self._routed()
        with self.assertRaises(ValueError):
            cjtag.ap_scan_script(
                tap, [0] * (cjtag.Q_SCRIPT_MAX_PACKETS + 1))

    def _ap_ops(self, link):
        """APACC packets in order, including the DR scans inside a batch.

        A batch performs one IR scan followed by many 36-bit DR scans, so this
        tracks the last IR value instead of pairing IR/DR scans positionally.
        """
        ops = []
        ir_op = None
        for entry in self._scans(link):
            if entry[1] == cjtag.CHAIN_IR_BITS:
                ir_op = self._value(entry)
                continue
            if entry[1] != cjtag.DAP_DR_BITS or ir_op != cjtag.CPU_IR_APACC:
                continue
            raw = self._value(entry)
            ops.append(((raw & 0x7) >> 1, bool(raw & 1),
                        (raw >> 3) & 0xFFFFFFFF))
        return ops

    def test_mem_write_block_sets_csw_and_tar_once(self):
        link, tap = self._routed()
        data = [0x11111111, 0x22222222, 0x33333333]
        cjtag.mem_write_block(tap, 0x20000100, data)

        ops = self._ap_ops(link)
        self.assertEqual(ops[0],
                         (cjtag.MEM_AP_CSW_A, False, cjtag.MEM_AP_CSW_32BIT))
        self.assertEqual(ops[1],
                         (cjtag.MEM_AP_TAR_A, False, 0x20000100))
        self.assertEqual([op[0] for op in ops[2:5]],
                         [cjtag.MEM_AP_DRW_A] * 3)
        self.assertEqual([op[1] for op in ops[2:5]], [False] * 3)
        self.assertEqual([op[2] for op in ops[2:5]], data)
        # A final DRW read flushes the posted writes.
        self.assertEqual(ops[5][0], cjtag.MEM_AP_DRW_A)
        self.assertTrue(ops[5][1])
        self.assertEqual(len(ops), 6)

    def test_mem_read_block_sets_csw_and_tar_once(self):
        link, tap = self._routed()
        values = cjtag.mem_read_block(tap, 0x20000100, 3)

        ops = self._ap_ops(link)
        self.assertEqual(len(ops), 2 + 1 + 3)  # CSW, TAR, discard, 3 reads
        self.assertEqual(ops[0],
                         (cjtag.MEM_AP_CSW_A, False, cjtag.MEM_AP_CSW_32BIT))
        self.assertEqual(ops[1],
                         (cjtag.MEM_AP_TAR_A, False, 0x20000100))
        for op in ops[2:]:
            self.assertEqual(op[0], cjtag.MEM_AP_DRW_A)
            self.assertTrue(op[1])
        self.assertEqual(len(values), 3)

    def test_mem_read_block_uses_one_batch(self):
        link, tap = self._routed()
        values = cjtag.mem_read_block(tap, 0x20000100, 3)

        batches = [entry for entry in link.log if entry[0] == "batch"]
        self.assertEqual(len(batches), 1)
        # CSW write (cold cache) + TAR write + discard read + 3 data reads.
        self.assertEqual(batches[0], ("batch", cjtag.DAP_DR_BITS, 6))
        # The fake returns packet index (shifted by the AP status bits), so
        # the framing packets are discarded and the last three are kept.
        self.assertEqual(values, [3, 4, 5])

    def test_mem_write_block_uses_one_batch(self):
        link, tap = self._routed()
        data = [0x11111111, 0x22222222, 0x33333333]
        cjtag.mem_write_block(tap, 0x20000100, data)

        batches = [entry for entry in link.log if entry[0] == "batch"]
        self.assertEqual(len(batches), 1)
        # CSW write (cold cache) + TAR write + 3 data writes + flush read.
        self.assertEqual(batches[0], ("batch", cjtag.DAP_DR_BITS, 6))

    def test_mem_read_block_splits_at_1k_boundary(self):
        link, tap = self._routed()
        # 0x200003F0 is 16 bytes below a 1 KiB boundary: 4 words in the first
        # chunk, the remaining 4 after re-programming TAR.
        values = cjtag.mem_read_block(tap, 0x200003F0, 8)

        batches = [entry for entry in link.log if entry[0] == "batch"]
        # First chunk includes cold-cache CSW write; second reuses CSW cache.
        self.assertEqual([entry[2] for entry in batches], [7, 6])
        self.assertEqual(len(values), 8)

    def test_mem_write_block_respects_batch_and_boundary_limits(self):
        link, tap = self._routed()
        data = [0] * 300
        cjtag.mem_write_block(tap, 0x20000000, data)

        batches = [entry for entry in link.log if entry[0] == "batch"]
        self.assertTrue(batches)
        self.assertTrue(all(entry[2] <= cjtag.BATCH_MAX_PACKETS
                            for entry in batches))
        # Each packet is 36 bits = 5 bytes; the firmware payload limit is 2048
        # bytes, so a full batch must also fit.
        self.assertTrue(all(
            ((entry[1] + 7) // 8) * entry[2] <= 2048 for entry in batches))
        # Every word is covered exactly once. Framing packets per batch are
        # TAR+flush (2) and optionally one CSW write on the cold first batch.
        total = 0
        for i, entry in enumerate(batches):
            framing = 3 if i == 0 else 2
            total += entry[2] - framing
        self.assertEqual(total, len(data))

    def test_sram_program_constants(self):
        self.assertEqual(len(cjtag.SRAM_PROG_WORDS), 25)
        self.assertEqual(cjtag.SRAM_PROG_WORDS[16], cjtag.SRAM_RESULT)
        self.assertEqual(cjtag.SRAM_PROG_WORDS[23], cjtag.SRAM_FLAG)
        self.assertEqual(cjtag.SRAM_PROG_WORDS[-1], cjtag.SRAM_DONE_MAGIC)
        self.assertEqual(cjtag.SRAM_EXPECTED_SUM, 5050)
        self.assertEqual(cjtag.SRAM_RESULT % 4, 0)
        self.assertEqual(cjtag.SRAM_FLAG % 4, 0)

    def test_flash_test_uses_rom_api_and_excludes_ccfg_sector(self):
        self.assertEqual(cjtag.FLASH_TEST_ADDRESS, 0x1E000)
        self.assertEqual(cjtag.FLASH_TEST_SECTOR_SIZE, 0x1000)
        self.assertEqual(cjtag.FLASH_TEST_ADDRESS % cjtag.FLASH_TEST_SECTOR_SIZE, 0)
        self.assertLessEqual(
            cjtag.FLASH_TEST_ADDRESS + cjtag.FLASH_TEST_SECTOR_SIZE, 0x1F000)
        self.assertEqual(cjtag.FLASH_TEST_ERASE_API_PTR, 0x100002B4)
        self.assertEqual(cjtag.FLASH_TEST_PROGRAM_API_PTR, 0x100002B8)
        self.assertEqual(len(cjtag.FLASH_TEST_DATA), 16)
        self.assertEqual(len(cjtag.FLASH_TEST_PROG_WORDS) * 4, 84)
        self.assertEqual(cjtag.FLASH_TEST_BUFFER % 4, 0)

    def test_flash_test_rejects_wrong_payload_length_before_touching_hw(self):
        # The length check must run before any TAP/hardware access, so None is
        # safe as the tap argument here.
        with self.assertRaises(ValueError):
            cjtag.flash_test(None, data=[0xFFFFFFFF])
        with self.assertRaises(ValueError):
            cjtag.flash_test(None, data=[0] * 17)

        # A correct-length payload must get past validation and only then hit
        # hardware, so a tap that explodes on first use proves the ordering.
        class _Boom(Exception):
            pass

        class _RaisingTap:
            def __getattr__(self, _name):
                raise _Boom()

        with self.assertRaises(_Boom):
            cjtag.flash_test(_RaisingTap(), data=[0] * 16)

    def test_gpio_pulse_writes_iocfg_and_gpio_registers(self):
        link, tap = self._routed()
        cjtag.gpio_pulse(tap, 6, count=1, period_s=0.0)

        tar_writes = []
        for ir, dr in self._pairs(self._scans(link)):
            if self._value(ir) != cjtag.CPU_IR_APACC:
                continue
            raw = self._value(dr)
            if raw & 0x7 != (cjtag.MEM_AP_TAR_A << 1):
                continue
            tar_writes.append((raw >> 3) & 0xFFFFFFFF)

        iocfg6 = cjtag.IOC_BASE + 4 * 6
        self.assertIn(iocfg6, tar_writes)
        self.assertIn(cjtag.GPIO_DOE, tar_writes)
        self.assertIn(cjtag.GPIO_DOUTSET, tar_writes)
        self.assertIn(cjtag.GPIO_DOUTCLR, tar_writes)


class TapScriptTests(unittest.TestCase):
    """TapController.script packs moves and scans into one firmware call."""

    def test_script_op_sequence_and_final_state(self):
        link = FakeLink()
        tap = TapController(link)
        tap.state = link.state = "IDLE"

        ir = int_to_bits(cjtag.CPU_IR_DPACC, cjtag.CHAIN_IR_BITS)
        dr = int_to_bits(0x123456789, cjtag.DAP_DR_BITS)
        tdo = tap.script([
            ("move", "IRSHIFT"),
            ("scan", ir),
            ("move", "IDLE"),
            ("move", "DRSHIFT"),
            ("scan", dr),
            ("move", "IDLE"),
        ])

        self.assertEqual(tap.state, "IDLE")
        entry = next(e for e in link.log if e[0] == "script")
        self.assertEqual([(kind, n) for kind, n in entry[1]],
                         [("move", 4), ("scan", cjtag.CHAIN_IR_BITS),
                          ("move", 2), ("move", 3),
                          ("scan", cjtag.DAP_DR_BITS), ("move", 2)])
        self.assertEqual([len(bits) for bits in tdo],
                         [cjtag.CHAIN_IR_BITS, cjtag.DAP_DR_BITS])

    def test_dap_scan_matches_separate_commands_bit_for_bit(self):
        class _Recorder(FakeLink):
            def __init__(self):
                super().__init__()
                self.ops = []

            def move_bits(self, bits):
                self.ops.append(("move", tuple(bits)))
                super().move_bits(bits)

            def scan_bits(self, tdi):
                self.ops.append(("scan", tuple(tdi)))
                return super().scan_bits(tdi)

            def scan_script(self, ops):
                self.ops.extend((kind, tuple(bits)) for kind, bits in ops)
                return super().scan_script(ops)

        old_link = _Recorder()
        old_tap = TapController(old_link)
        old_tap.state = old_link.state = "IDLE"
        # Use TapController methods (now script-backed) as the reference.
        old_tap.irscan(
            cjtag.CPU_IR_DPACC | (cjtag.ICEPICK_IR_BYPASS << cjtag.CPU_IR_BITS),
            cjtag.CHAIN_IR_BITS, end="IDLE")
        old_tap.drscan(0x123456789, cjtag.DAP_DR_BITS, end="IDLE")

        new_link = _Recorder()
        new_tap = TapController(new_link)
        new_tap.state = new_link.state = "IDLE"
        cjtag.route._dap_scan(new_tap, cjtag.CPU_IR_DPACC, 0x123456789)

        self.assertEqual(new_link.ops, old_link.ops)
        self.assertEqual(new_tap.state, "IDLE")

    def test_script_move_only_updates_state(self):
        link = FakeLink()
        tap = TapController(link)
        tap.state = link.state = "IDLE"
        self.assertEqual(tap.script([("move", "DRSHIFT")]), [])
        self.assertEqual(tap.state, "DRSHIFT")

    def test_script_rejects_scan_outside_shift(self):
        link = FakeLink()
        tap = TapController(link)
        tap.state = link.state = "IDLE"
        with self.assertRaises(ValueError):
            tap.script([("scan", [0, 1])])
        with self.assertRaises(ValueError):
            tap.script([("bogus", [0])])


class PicoLinkScriptTests(unittest.TestCase):
    """Q command encoding and concatenated TDO splitting."""

    def _link(self, reply):
        link = cjtag.PicoLink.__new__(cjtag.PicoLink)
        calls = []

        def cmd(text):
            calls.append(text)
            return reply

        link.cmd = cmd
        return link, calls

    def test_builds_one_q_command_and_splits_tdo(self):
        ops = [
            ("move", [0, 1, 0, 0]),
            ("scan", int_to_bits(0x2A, 10)),
            ("move", [1, 0, 1, 0, 0]),
            ("scan", int_to_bits(0x123456789, 36)),
            ("move", [1, 0]),
        ]
        link, calls = self._link("deadbeef001122 state=DREXIT1")
        tdo = link.scan_script(ops)

        self.assertEqual(calls,
                         ["Q M 4 02 S 10 2a00 M 5 05 "
                          "S 36 8967452301 M 2 01"])
        self.assertEqual(tdo, [hex_to_bits("dead", 10),
                               hex_to_bits("beef001122", 36)])

    def test_move_only_reply_has_no_tdo(self):
        link, calls = self._link("state=IDLE")
        self.assertEqual(link.scan_script([("move", [1, 0])]), [])
        self.assertEqual(calls, ["Q M 2 01"])

    def test_rejects_short_and_extra_reply(self):
        link, _ = self._link("aa state=IDLE")
        with self.assertRaises(RuntimeError):
            link.scan_script([("scan", int_to_bits(0, 16))])

        link, _ = self._link("aabbcc state=IDLE")
        with self.assertRaises(RuntimeError):
            link.scan_script([("scan", int_to_bits(0, 8))])

    def test_skips_empty_move_but_rejects_empty_scan(self):
        link, calls = self._link("state=IDLE")
        self.assertEqual(link.scan_script([("move", [])]), [])
        self.assertEqual(calls, [])
        with self.assertRaises(ValueError):
            link.scan_script([("scan", [])])


class PicoLinkBinaryTests(unittest.TestCase):
    """Binary b/d framing: header, payload packing, reply parsing."""

    def _link(self, header, payload=b""):
        link = cjtag.PicoLink.__new__(cjtag.PicoLink)
        link.binary = True
        link.verbose = False
        link.timeout = 2.0
        link.state = "DRSHIFT"
        link._rxbuf = bytearray()
        calls = []
        payloads = []

        def cmd_binary(text, data):
            calls.append(text)
            payloads.append(bytes(data))
            return header

        link.cmd_binary = cmd_binary
        link._read_exact = lambda n, timeout=None: payload
        return link, calls, payloads

    def test_bits_bytes_layout_matches_hex(self):
        bits = [1, 0, 1, 1, 0, 0, 0, 0, 1]
        self.assertEqual(bits_to_bytes(bits), bytes([0b00001101, 1]))
        self.assertEqual(bytes_to_bits(bits_to_bytes(bits), 9), bits)
        self.assertEqual(bits_to_bytes(bits).hex(), bits_to_hex(bits))

    def test_scan_bits_batch_binary_header_and_parse(self):
        packets = [int_to_bits(0x11, 36), int_to_bits(0x22, 36)]
        payload = bits_to_bytes(packets[0]) + bits_to_bytes(packets[1])
        link, calls, sent = self._link("10 state=DRSHIFT", payload)
        tdo = link.scan_bits_batch(packets)

        self.assertEqual(calls, ["b 36 2 10"])
        self.assertEqual(sent, [payload])
        self.assertEqual(tdo, packets)

    def test_scan_bits_batch_binary_rejects_length_mismatch(self):
        packets = [int_to_bits(0x11, 36)]
        link, _, _ = self._link("8 state=DRSHIFT", bits_to_bytes(packets[0]))
        with self.assertRaises(RuntimeError):
            link.scan_bits_batch(packets)

    def test_drscan_batch_script_binary_header_and_parse(self):
        pre = [1, 0, 1]
        packets = [int_to_bits(0x33, 36)]
        post = [0, 1]
        # The reply contains only the TDO block; pre/post travel in the
        # request payload (checked via the header length below).
        link, calls, sent = self._link("5 state=IDLE", bits_to_bytes(packets[0]))
        tdo = link.drscan_batch_script(pre, packets, post)

        self.assertEqual(calls, ["d 36 1 3 2 7"])
        expected_payload = (bits_to_bytes(pre) + bits_to_bytes(packets[0])
                            + bits_to_bytes(post))
        self.assertEqual(sent, [expected_payload])
        self.assertEqual(tdo, packets)

    def test_text_path_still_used_without_binary(self):
        link = cjtag.PicoLink.__new__(cjtag.PicoLink)
        link.binary = False
        link.verbose = False
        link.timeout = 2.0
        calls = []

        def cmd(text):
            calls.append(text)
            return "ff state=DRSHIFT"

        link.cmd = cmd
        tdo = link.scan_bits_batch([int_to_bits(0xFF, 8)])

        self.assertEqual(calls, ["B 8 1 ff"])
        self.assertEqual(tdo, [hex_to_bits("ff", 8)])

    def test_cmd_binary_sends_payload_and_resyncs_on_error(self):
        link = cjtag.PicoLink.__new__(cjtag.PicoLink)
        link.verbose = False
        link.timeout = 2.0
        link.state = "DRSHIFT"
        link.fmt = "oscan1"
        resyncs = []
        link._resync = lambda: resyncs.append(1)
        link._readline = lambda: b"ERR batch too large\n"

        class FakeSer:
            def __init__(self):
                self.written = b""

            def write(self, data):
                self.written += data
                return len(data)

            def flush(self):
                pass

        link.ser = FakeSer()
        with self.assertRaises(RuntimeError):
            link.cmd_binary("b 36 2 10", b"\x11" * 10)

        # The raw payload must travel with the header, and a firmware error
        # must re-align the stream before the exception propagates.
        self.assertEqual(link.ser.written, b"b 36 2 10\n" + b"\x11" * 10)
        self.assertEqual(resyncs, [1])

    def test_learn_tracks_binary_capability(self):
        link = cjtag.PicoLink.__new__(cjtag.PicoLink)
        link.binary = False
        link.state = "IDLE"
        link.fmt = "jscan0"

        link._learn("OK cjtagctl 0.3.0 bin=1 fmt=oscan1 state=IDLE "
                    "speed=1000kHz")
        self.assertTrue(link.binary)
        # A plain command reply without the token must not clear it.
        link._learn("41 state=IDLE")
        self.assertTrue(link.binary)
        link._learn("OK cjtagctl 0.3.0 bin=0 fmt=oscan1 state=IDLE "
                    "speed=1000kHz")
        self.assertFalse(link.binary)


class DapCacheTests(unittest.TestCase):
    """DP SELECT / AP CSW are only rewritten when their value changes."""

    def _routed(self):
        link = FakeLink()
        tap = TapController(link)
        tap.state = link.state = "RESET"
        cjtag.cc26x0_route(link, tap, fmt="oscan2", speed_khz=5000,
                           settle_us=1000, reset_first=False, verbose=False)
        link.log.clear()
        return link, tap

    @staticmethod
    def _ap_ops(link):
        ops = []
        ir_op = None
        for entry in link.log:
            if entry[0] != "scan":
                continue
            if entry[1] == cjtag.CHAIN_IR_BITS:
                ir_op = bits_to_int(list(entry[2]))
                continue
            if entry[1] != cjtag.DAP_DR_BITS or ir_op != cjtag.CPU_IR_APACC:
                continue
            raw = bits_to_int(list(entry[2]))
            ops.append(((raw & 0x7) >> 1, bool(raw & 1),
                        (raw >> 3) & 0xFFFFFFFF))
        return ops

    @staticmethod
    def _select_writes(link, ir_op=None):
        count = 0
        for entry in link.log:
            if entry[0] != "scan":
                continue
            if entry[1] == cjtag.CHAIN_IR_BITS:
                ir_op = bits_to_int(list(entry[2]))
                continue
            if entry[1] != cjtag.DAP_DR_BITS or ir_op != cjtag.CPU_IR_DPACC:
                continue
            raw = bits_to_int(list(entry[2]))
            if (raw & 0x7) == (cjtag.DP_SELECT << 1):
                count += 1
        return count

    def test_repeated_reads_write_select_and_csw_once(self):
        link, tap = self._routed()
        cjtag.mem_read32(tap, 0x20000000)
        cjtag.mem_read32(tap, 0x20000004)
        cjtag.mem_read32(tap, 0x20000008)

        ops = self._ap_ops(link)
        csw = [op for op in ops if op[0] == cjtag.MEM_AP_CSW_A and not op[1]]
        self.assertEqual(len(csw), 1)
        self.assertEqual(csw[0][2], cjtag.MEM_AP_CSW_32BIT)
        self.assertEqual(self._select_writes(link), 1)
        # Every read still programs its own TAR.
        tar = [op for op in ops if op[0] == cjtag.MEM_AP_TAR_A and not op[1]]
        self.assertEqual([op[2] for op in tar],
                         [0x20000000, 0x20000004, 0x20000008])

    def test_one_mem_read_is_one_script(self):
        link, tap = self._routed()
        cjtag.mem_read32(tap, 0x20000000)  # warm SELECT/CSW cache
        link.log.clear()
        cjtag.mem_read32(tap, 0x20000004)

        scripts = [entry for entry in link.log if entry[0] == "script"]
        # TAR write, discard read, data read in a single firmware round trip.
        # IR is already cached, so no IR scan is emitted.
        self.assertEqual(len(scripts), 1)
        self.assertEqual([kind for kind, _ in scripts[0][1]],
                         ["move", "scan", "move",
                          "move", "scan", "move",
                          "move", "scan", "move"])
        self.assertEqual([bits for kind, bits in scripts[0][1]],
                         [3, cjtag.DAP_DR_BITS, 2,
                          3, cjtag.DAP_DR_BITS, 2,
                          3, cjtag.DAP_DR_BITS, 2])

    def test_repeated_blocks_share_the_cached_csw(self):
        link, tap = self._routed()
        cjtag.mem_read_block(tap, 0x20000000, 4)
        cjtag.mem_write_block(tap, 0x20000000, [1, 2, 3, 4])

        ops = self._ap_ops(link)
        csw = [op for op in ops if op[0] == cjtag.MEM_AP_CSW_A and not op[1]]
        self.assertEqual(len(csw), 1)
        self.assertEqual(self._select_writes(link), 1)

    def test_changing_ap_or_csw_rewrites_it(self):
        link, tap = self._routed()
        cjtag.select_ap(tap, cjtag.AHB_AP_APSEL, 0)
        cjtag.write_ap_csw(tap, cjtag.MEM_AP_CSW_32BIT)
        cjtag.write_ap_csw(tap, cjtag.MEM_AP_CSW_32BIT)   # skipped
        cjtag.write_ap_csw(tap, 0x23000002)                # different value
        cjtag.write_ap_csw(tap, 0x23000002)                # skipped

        ops = self._ap_ops(link)
        self.assertEqual([op[2] for op in ops
                          if op[0] == cjtag.MEM_AP_CSW_A],
                         [cjtag.MEM_AP_CSW_32BIT, 0x23000002])

        # A different AP has its own CSW cache, so the same value is written.
        cjtag.select_ap(tap, 1, 0)
        cjtag.write_ap_csw(tap, cjtag.MEM_AP_CSW_32BIT)
        ops = self._ap_ops(link)
        self.assertEqual(ops[-1],
                         (cjtag.MEM_AP_CSW_A, False,
                          cjtag.MEM_AP_CSW_32BIT))

    def test_raw_ap_write_updates_the_cache(self):
        link, tap = self._routed()
        cjtag.select_ap(tap, cjtag.AHB_AP_APSEL, 0)
        cjtag.ap_write(tap, cjtag.MEM_AP_CSW_A, cjtag.MEM_AP_CSW_32BIT)
        before = len(self._ap_ops(link))
        cjtag.write_ap_csw(tap, cjtag.MEM_AP_CSW_32BIT)
        self.assertEqual(len(self._ap_ops(link)), before)

    def test_power_up_and_clear_sticky_invalidate(self):
        cases = {
            "power_up": lambda tap: cjtag.dap_power_up(tap, settle_s=0),
            "clear_sticky": cjtag.dap_clear_sticky,
        }
        for name, invalidate in cases.items():
            with self.subTest(case=name):
                link, tap = self._routed()
                cjtag.mem_read32(tap, 0x20000000)
                self.assertIsNotNone(tap.dp_select)
                invalidate(tap)
                self.assertIsNone(tap.dp_select)
                self.assertEqual(tap.ap_csw, {})
                ir_before = tap.cpu_ir
                link.log.clear()
                cjtag.mem_read32(tap, 0x20000000)
                self.assertEqual(self._select_writes(link, ir_before), 1)
                csw = [op for op in self._ap_ops(link)
                       if op[0] == cjtag.MEM_AP_CSW_A and not op[1]]
                self.assertEqual(len(csw), 1)

    def test_cpu_reset_invalidates(self):
        link, tap = self._routed()
        cjtag.mem_read32(tap, 0x20000000)
        self.assertIsNotNone(tap.dp_select)
        cjtag.cpu_reset(tap)
        self.assertIsNone(tap.dp_select)
        self.assertEqual(tap.ap_csw, {})

    def test_route_invalidates_previous_session(self):
        link, tap = self._routed()
        cjtag.mem_read32(tap, 0x20000000)
        self.assertIsNotNone(tap.dp_select)
        tap.state = link.state = "RESET"
        cjtag.cc26x0_route(link, tap, fmt="oscan2", speed_khz=5000,
                           settle_us=1000, reset_first=False, verbose=False)
        self.assertIsNone(tap.dp_select)
        self.assertEqual(tap.ap_csw, {})


class PicoLinkReadTests(unittest.TestCase):
    """The host reads replies in chunks instead of one byte per syscall."""

    class _FakeSerial:
        def __init__(self, chunks):
            self.chunks = list(chunks)
            self.buf = bytearray()

        @property
        def in_waiting(self):
            return len(self.buf)

        def read(self, size):
            if not self.buf and self.chunks:
                self.buf += self.chunks.pop(0)
            data = bytes(self.buf[:size])
            del self.buf[:size]
            return data

    @classmethod
    def _link(cls, chunks):
        # _readline() only needs the serial object and the line buffer.
        link = cjtag.PicoLink.__new__(cjtag.PicoLink)
        link._rxbuf = bytearray()
        link.ser = cls._FakeSerial(chunks)
        return link

    def test_spans_chunks_and_keeps_leftover(self):
        link = self._link([b"OK 12", b"34 state=IDLE\nOK next", b"\nrest"])
        self.assertEqual(link._readline(), b"OK 1234 state=IDLE\n")
        self.assertEqual(link._readline(), b"OK next\n")
        # A partial trailing line stays buffered for the next call.
        self.assertEqual(link._readline(), b"")
        self.assertEqual(link._rxbuf, b"rest")

    def test_timeout_returns_empty(self):
        link = self._link([])
        self.assertEqual(link._readline(), b"")

    def test_consumes_buffered_lines_before_reading_more(self):
        link = self._link([b"OK one\nOK two\n"])
        self.assertEqual(link._readline(), b"OK one\n")
        # The second line is already buffered; no further serial read needed.
        link.ser.chunks.clear()
        self.assertEqual(link._readline(), b"OK two\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
