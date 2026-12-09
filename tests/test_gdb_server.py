#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""
Offline tests for the GDB RSP server and the Cortex-M3 FPB helper.

No Pico and no target are required: the FPB tests use a tiny register file
and the RSP tests call dispatch() directly with a fake target.
"""

import os
import struct
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from cjtagctl import gdb_memory, gdb_server
from cjtagctl.gdb_server import (
    TARGET_XML,
    Fpb,
    RspServer,
    reg_from_hex,
    reg_to_hex,
    rsp_escape,
    rsp_unescape,
    xfer_chunk,
)


class FakeRegs:
    """A 32-bit register file that behaves enough like the FPB."""

    def __init__(self, fp_ctrl):
        self.regs = {gdb_server.FPB_CTRL: fp_ctrl}

    def read32(self, address):
        return self.regs.get(address, 0)

    def write32(self, address, value):
        # FP_CTRL.KEY reads as zero; every other bit reads back.
        if address == gdb_server.FPB_CTRL:
            self.regs[address] = value & ~0x2
        else:
            self.regs[address] = value


class FpbTests(unittest.TestCase):
    def make(self, fp_ctrl):
        regs = FakeRegs(fp_ctrl)
        return regs, Fpb(regs.read32, regs.write32, log=lambda _text: None)

    def test_revision0_has_four_comparators(self):
        # 0x130 = revision 0, NUM_CODE=3 (four comparators), NUM_LIT=1.
        _, fpb = self.make(0x00000130)
        fpb.init()
        self.assertTrue(fpb.available)
        self.assertEqual(fpb.revision, 0)
        self.assertEqual(fpb.count, 4)

    def test_revision1_has_six_comparators(self):
        # 0x10000050 = revision 1, NUM_CODE=5 (six comparators).
        _, fpb = self.make(0x10000050)
        fpb.init()
        self.assertTrue(fpb.available)
        self.assertEqual(fpb.revision, 1)
        self.assertEqual(fpb.count, 6)

    def test_revision1_programs_full_address(self):
        regs, fpb = self.make(0x10000050)
        fpb.init()
        ok, message = fpb.set(0x00001235)
        self.assertTrue(ok, message)
        index = fpb.by_addr[0x00001234]
        self.assertEqual(regs.read32(gdb_server.FPB_COMP0 + 4 * index),
                         0x00001235)

    def test_revision0_programs_lower_halfword(self):
        regs, fpb = self.make(0x00000130)
        fpb.init()
        ok, message = fpb.set(0x00001235)
        self.assertTrue(ok, message)
        index = fpb.by_addr[0x00001234]
        # REPLACE=01 (lower halfword), COMP in [28:2], ENABLE in bit 0.
        self.assertEqual(regs.read32(gdb_server.FPB_COMP0 + 4 * index),
                         0x40001235)

    def test_revision0_programs_upper_halfword(self):
        regs, fpb = self.make(0x00000130)
        fpb.init()
        ok, message = fpb.set(0x0000C15E)
        self.assertTrue(ok, message)
        index = fpb.by_addr[0x0000C15E]
        # REPLACE=10 (upper halfword), word address 0x0000C15C.
        self.assertEqual(regs.read32(gdb_server.FPB_COMP0 + 4 * index),
                         0x8000C15D)

    def test_revision0_rejects_sram(self):
        _, fpb = self.make(0x00000130)
        fpb.init()
        ok, message = fpb.set(0x20000100)
        self.assertFalse(ok)
        self.assertIn("0x00000000", message)

    def test_revision1_accepts_sram(self):
        _, fpb = self.make(0x10000050)
        fpb.init()
        ok, message = fpb.set(0x20000101)
        self.assertTrue(ok, message)
        # Bit 0 is alignment, not part of the comparison.
        self.assertIn(0x20000100, fpb.by_addr)

    def test_reuse_and_exhaustion(self):
        _, fpb = self.make(0x00000130)
        fpb.init()
        addresses = [0x1000, 0x2000, 0x3000, 0x4000]
        for address in addresses:
            ok, message = fpb.set(address)
            self.assertTrue(ok, message)
        ok, message = fpb.set(0x5000)
        self.assertFalse(ok)
        self.assertIn("in use", message)

        # Freeing comparator 2 lets the next address reuse it.
        fpb.clear(0x3000)
        self.assertNotIn(0x3000, fpb.by_addr)
        ok, message = fpb.set(0x5000)
        self.assertTrue(ok, message)
        self.assertEqual(fpb.by_addr[0x5000], 2)

    def test_clear_all(self):
        regs, fpb = self.make(0x00000130)
        fpb.init()
        fpb.set(0x1000)
        fpb.set(0x2000)
        fpb.clear_all()
        self.assertEqual(fpb.by_addr, {})
        for index in range(fpb.count):
            self.assertEqual(regs.read32(gdb_server.FPB_COMP0 + 4 * index), 0)

    def test_suspend_and_restore_comparator_at_pc(self):
        regs, fpb = self.make(0x00000130)
        fpb.init()
        fpb.set(0x00001234)
        fpb.set(0x00002000)
        index = fpb.by_addr[0x00001234]
        comp = gdb_server.FPB_COMP0 + 4 * index

        suspended = fpb.suspend_for_step(0x00001234)
        self.assertEqual(suspended, [(0x00001234, index)])
        # Only the matching comparator is disabled; the mapping is kept so the
        # breakpoint can be re-armed after the step.
        self.assertEqual(regs.read32(comp), 0)
        self.assertIn(0x00001234, fpb.by_addr)
        self.assertNotEqual(regs.read32(gdb_server.FPB_COMP0 +
                                        4 * fpb.by_addr[0x00002000]), 0)

        fpb.restore_after_step(suspended)
        self.assertEqual(regs.read32(comp), 0x40001235)

    def test_suspend_ignores_other_addresses(self):
        _, fpb = self.make(0x00000130)
        fpb.init()
        fpb.set(0x00001234)
        self.assertEqual(fpb.suspend_for_step(0x00002000), [])

    def test_unavailable(self):
        _, fpb = self.make(0x00000000)
        fpb.init()
        self.assertFalse(fpb.available)
        ok, message = fpb.set(0x1000)
        self.assertFalse(ok)
        self.assertIn("unavailable", message)


class RspFramingTests(unittest.TestCase):
    def test_escape_round_trip(self):
        payload = b"$#}*\x00\xffhello"
        self.assertEqual(rsp_unescape(rsp_escape(payload)), payload)
        self.assertNotIn(b"#", rsp_escape(b"a#b"))

    def test_register_hex_is_little_endian(self):
        self.assertEqual(reg_to_hex(0x12345678), "78563412")
        self.assertEqual(reg_from_hex("78563412"), 0x12345678)

    def test_xfer_chunking(self):
        data = b"0123456789"
        self.assertEqual(xfer_chunk(data, 0, 4), b"m0123")
        self.assertEqual(xfer_chunk(data, 8, 4), b"l89")
        self.assertEqual(xfer_chunk(data, 10, 4), b"l")


class FakeTarget:
    def __init__(self):
        self.regs = [0x1000 + index for index in range(17)]
        self.memory = bytearray(b"\xAA" * 0x1000)
        self.base = 0x20000000
        self.halted = True
        self.dfsr = 0
        self.fpb_regs = FakeRegs(0x00000130)
        self.fpb = Fpb(self.fpb_regs.read32, self.fpb_regs.write32,
                       log=lambda _text: None)
        self.fpb.init()
        self.resumed = False
        self.detached = False

    def halt(self):
        self.halted = True

    def resume(self):
        self.resumed = True

    def step(self):
        pass

    def read_regs(self):
        return list(self.regs)

    def read_reg(self, number):
        return self.regs[number]

    def write_reg(self, number, value):
        self.regs[number] = value

    def write_regs(self, values):
        self.regs = list(values)

    def read_memory(self, address, length):
        offset = address - self.base
        if offset < 0 or offset + length > len(self.memory):
            raise ValueError("bad address")
        return bytes(self.memory[offset:offset + length])

    def write_memory(self, address, data):
        if address < 0x20000000:
            raise PermissionError("flash writes are not supported")
        offset = address - self.base
        self.memory[offset:offset + len(data)] = data

    def read_dfsr(self):
        return self.dfsr

    def clear_dfsr(self):
        self.dfsr = 0

    def detach(self):
        self.detached = True
        self.resumed = True

    def reset(self):
        pass

    def status(self):
        return "fake target status"


class DispatchTests(unittest.TestCase):
    def setUp(self):
        self.target = FakeTarget()
        self.server = RspServer(self.target, "127.0.0.1", 0)

    def call(self, packet):
        response, close = self.server.dispatch(packet)
        self.assertFalse(close)
        # A few handlers return str; the socket layer accepts both.
        if isinstance(response, str):
            response = response.encode("latin1")
        return response

    def test_stop_reply(self):
        response = self.call(b"?")
        self.assertTrue(response.startswith(b"T05"))
        self.assertTrue(self.target.halted)

    def test_read_all_registers(self):
        response = self.call(b"g")
        raw = bytes.fromhex(response.decode("ascii"))
        self.assertEqual(len(raw), 17 * 4)
        values = [int.from_bytes(raw[i:i + 4], "little")
                  for i in range(0, len(raw), 4)]
        self.assertEqual(values, self.target.regs)

    def test_write_all_registers(self):
        values = list(range(17))
        payload = b"".join(struct.pack("<I", value) for value in values)
        response = self.call(b"G" + payload.hex().encode("ascii"))
        self.assertEqual(response, b"OK")
        self.assertEqual(self.target.regs, values)

    def test_single_register(self):
        # GDB numbers are hexadecimal: "0a" is register 10.
        self.assertEqual(self.call(b"p0a"), reg_to_hex(0x1000 + 10).encode())
        self.assertEqual(self.call(b"P0a=efbeadde"), b"OK")
        self.assertEqual(self.target.regs[10], 0xDEADBEEF)
        self.assertEqual(self.call(b"p11"), b"E01")

    def test_read_memory(self):
        self.target.memory[0:4] = b"\x01\x02\x03\x04"
        response = self.call(b"m20000000,4")
        self.assertEqual(response, b"01020304")

    def test_write_memory_sram(self):
        response = self.call(b"M20000010,4:efbeadde")
        self.assertEqual(response, b"OK")
        self.assertEqual(self.target.read_memory(0x20000010, 4),
                         b"\xef\xbe\xad\xde")

    def test_write_memory_flash_rejected(self):
        response = self.call(b"M00001000,4:efbeadde")
        self.assertEqual(response, b"E01")

    def test_binary_write_memory(self):
        payload = bytes([0x00, 0x7D, 0x23, 0x24])
        response = self.call(b"X20000020,4:" + payload)
        self.assertEqual(response, b"OK")
        self.assertEqual(self.target.read_memory(0x20000020, 4), payload)

    def test_hardware_breakpoint(self):
        response = self.call(b"Z0,00001234,2")
        self.assertEqual(response, b"OK")
        self.assertIn(0x00001234, self.target.fpb.by_addr)
        response = self.call(b"z0,00001234,2")
        self.assertEqual(response, b"OK")
        self.assertNotIn(0x00001234, self.target.fpb.by_addr)

    def test_hbreak_kind1_uses_fpb(self):
        response = self.call(b"Z1,00002340,2")
        self.assertEqual(response, b"OK")
        self.assertIn(0x00002340, self.target.fpb.by_addr)
        self.assertEqual(self.call(b"z1,00002340,2"), b"OK")
        self.assertNotIn(0x00002340, self.target.fpb.by_addr)

    def test_unsupported_breakpoint_kind(self):
        self.assertEqual(self.call(b"Z2,00001234,4"), b"")

    def test_features_xml(self):
        response = self.call(b"qXfer:features:read:target.xml:0,1000")
        self.assertEqual(response[:1], b"l")
        self.assertIn(b"org.gnu.gdb.arm.m-profile", response)
        self.assertTrue(TARGET_XML.endswith(b"</target>\n"))

    def test_features_xml_offset(self):
        response = self.call(b"qXfer:features:read:target.xml:10,8")
        self.assertEqual(response[:1], b"m")
        self.assertEqual(response[1:], TARGET_XML[0x10:0x18])

    def test_memory_map_is_valid_xml(self):
        response = self.call(b"qXfer:memory-map:read::0,1000")
        self.assertEqual(response[:1], b"l")
        self.assertIn(b"<memory-map>", response)
        self.assertIn(b"<memory type=\"ram\"", response)
        self.assertIn(b"<memory type=\"rom\"", response)
        # Flash and ROM must be listed so GDB does not treat them as
        # inaccessible, but not as "flash" (vFlash is not implemented).
        self.assertIn(b"start=\"0x00000000\"", response)
        self.assertNotIn(b"type=\"flash\"", response)
        self.assertIn(b"</memory-map>", response)

    def test_memory_map_offset(self):
        response = self.call(b"qXfer:memory-map:read::4,8")
        self.assertEqual(response[:1], b"m")
        self.assertEqual(response[1:], gdb_server.MEMORY_MAP[4:12])

    def test_qsupported(self):
        response = self.call(b"qSupported:multiprocess+;swbreak+;hwbreak+")
        self.assertIn(b"qXfer:features:read+", response)
        self.assertIn(b"hwbreak+", response)

    def test_monitor(self):
        response = self.call(b"qRcmd," + b"status".hex().encode())
        text = bytes.fromhex(response.decode("ascii"))
        self.assertEqual(text, b"fake target status\n")

    def test_threads_and_attached(self):
        self.assertEqual(self.call(b"qAttached"), b"1")
        self.assertEqual(self.call(b"qC"), b"QC1")
        self.assertEqual(self.call(b"qfThreadInfo"), b"m1")
        self.assertEqual(self.call(b"qsThreadInfo"), b"l")

    def test_detach_closes(self):
        response, close = self.server.dispatch(b"D")
        self.assertEqual(response, b"OK")
        self.assertTrue(close)
        self.assertTrue(self.target.detached)


class ResumeTests(unittest.TestCase):
    """An immediate breakpoint must not be reported as a failed resume."""

    def setUp(self):
        self.original_read32 = gdb_server.cjtag.mem_read32
        self.original_resume = gdb_server.cjtag.cpu_resume
        gdb_server.cjtag.cpu_resume = lambda _tap: None
        self.target = object.__new__(gdb_server.Target)
        self.target.tap = None
        self.target.fpb = None

    def tearDown(self):
        gdb_server.cjtag.mem_read32 = self.original_read32
        gdb_server.cjtag.cpu_resume = self.original_resume

    def script(self, dhcsr_values, dfsr=0):
        reads = iter(dhcsr_values)

        def fake_read32(_tap, address):
            if address == gdb_server.DFSR:
                return dfsr
            return next(reads)
        gdb_server.cjtag.mem_read32 = fake_read32

    def test_immediate_breakpoint_sets_retire(self):
        # Pre-read (clear sticky), then S_HALT plus S_RETIRE_ST.
        self.script([0x00030003, 0x01030003])
        self.target.resume()

    def test_immediate_breakpoint_sets_dfsr(self):
        # No instruction retired, but the FPB reports a breakpoint halt.
        self.script([0x00030003, 0x00030003], dfsr=gdb_server.FPB_DFSR_BKPT)
        self.target.resume()

    def test_running_core_returns(self):
        self.script([0x00030003, 0x01050001])
        self.target.resume()


class MemoryWritePolicyTests(unittest.TestCase):
    """GDB ``load`` must accept GPRAM even though it is below SRAM."""

    def test_gpram_is_writable(self):
        self.assertTrue(gdb_memory._writable_range(0x11000000, 4))
        self.assertTrue(gdb_memory._writable_range(0x11001FFC, 4))

    def test_gpram_edge_is_rejected(self):
        # The last valid byte is 0x11001FFF; a range that crosses the end
        # would silently wrap into ROM/SRAM if it were accepted.
        self.assertFalse(gdb_memory._writable_range(0x11002000, 4))
        self.assertFalse(gdb_memory._writable_range(0x11001FFE, 4))
        self.assertFalse(gdb_memory._writable_range(0x10FFFFFC, 8))

    def test_flash_and_rom_stay_read_only(self):
        self.assertFalse(gdb_memory._writable_range(0x00000000, 4))
        self.assertFalse(gdb_memory._writable_range(0x00010000, 4))
        self.assertFalse(gdb_memory._writable_range(0x10000000, 4))
        self.assertFalse(gdb_memory._writable_range(0x10FFFFFC, 4))

    def test_sram_and_peripherals_are_writable(self):
        self.assertTrue(gdb_memory._writable_range(0x20000000, 4))
        self.assertTrue(gdb_memory._writable_range(0x40022000, 4))
        self.assertTrue(gdb_memory._writable_range(0xE000E010, 4))


if __name__ == "__main__":
    unittest.main()
