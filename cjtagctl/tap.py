# SPDX-License-Identifier: MIT
"""IEEE 1149.1 TAP controller with IEEE 1149.7 (cJTAG) scan helpers."""

from __future__ import annotations

from typing import cast

from .bits import TAP_NEXT, bits_to_int, int_to_bits, tms_path
from .link import PicoLink

# IEEE 1149.7 command codes used by the scan format / command-level handling.
STMC = 0
STC1 = 1
STFMT = 3
CCE = 7


class TapController:
    def __init__(self, link: PicoLink):
        self.link = link
        self.state = link.state
        # Idempotent DP/AP write cache.  None means "unknown, write it".  A
        # cJTAG reset, a system reset, power-up or re-routing invalidates
        # this (see invalidate_dap()).
        self.dp_select: int | None = None
        self.ap_csw: dict[int, int] = {}
        # Cached CPU-side JTAG IR (the 4-bit CPU instruction when the
        # ICEPick is kept in bypass).  None means unknown.
        self.cpu_ir: int | None = None

    def invalidate_dap(self):
        """Forget cached DP SELECT / AP CSW after reset or re-routing."""
        self.dp_select = None
        self.ap_csw.clear()
        self.cpu_ir = None

    def _sync(self):
        # The firmware reports its state after every state-changing command.
        self.state = self.link.state

    def pathmove(self, states: list[str]):
        if not states:
            return
        if states[0] != self.state:
            raise ValueError(f"pathmove starts in {states[0]}, TAP is in {self.state}")
        bits = self._path_bits(states)
        if bits:
            self.link.move_bits(bits)
            self._sync()
        if self.state != states[-1]:
            raise RuntimeError(f"TAP desync: host {states[-1]}, firmware {self.state}")

    @staticmethod
    def _path_bits(states: list[str]) -> list[int]:
        """TMS bits for an explicit sequence of TAP states."""
        bits: list[int] = []
        for first, second in zip(states, states[1:]):
            if TAP_NEXT[first][0] == second:
                bits.append(0)
            elif TAP_NEXT[first][1] == second:
                bits.append(1)
            else:
                raise ValueError(f"invalid TAP transition {first} -> {second}")
        return bits

    def move_to(self, dst: str):
        self.pathmove(tms_path(self.state, dst))

    def _scan_reg(self, shift: str, value: int, nbits: int, end: str) -> int:
        tdo = self.script([
            ("move", shift),
            ("scan", int_to_bits(value, nbits)),
            ("move", end),
        ])
        return bits_to_int(tdo[0])

    def irscan(self, value: int, nbits: int, end: str = "IDLE") -> int:
        return self._scan_reg("IRSHIFT", value, nbits, end)

    def drscan(self, value: int, nbits: int, end: str = "IDLE") -> int:
        return self._scan_reg("DRSHIFT", value, nbits, end)

    def drscan_batch(self, values: list[int], nbits: int,
                     end: str = "IDLE") -> list[int]:
        """Run many same-width DR scans in one firmware round trip.

        Uses the firmware ``D`` command to combine entry move + batch DR scans
        + exit move into one USB round trip. The firmware performs the DR
        update after every packet except the last, which still ends in DREXIT1
        like a single scan, so the exit move does the final update once.
        """
        if not values:
            return []
        pre = self._path_bits(tms_path(self.state, "DRSHIFT"))
        post = self._path_bits(tms_path("DREXIT1", end))
        tdo = self.link.drscan_batch_script(
            pre, [int_to_bits(value, nbits) for value in values], post)
        self._sync()
        if self.state != end:
            raise RuntimeError(f"TAP desync: host {end}, firmware {self.state}")
        return [bits_to_int(bits) for bits in tdo]

    def script(self, ops: list[tuple[str, object]]) -> list[list[int]]:
        """Run moves and scans in one firmware round trip.

        ``ops`` holds ``("move", state)`` and ``("scan", bits)`` entries in
        execution order.  Move targets are resolved against the tracked state
        (the host still owns the TAP model); scan entries must be issued from
        IRSHIFT or DRSHIFT.  Returns the TDO bits of every scan, in order.
        """
        wire: list[tuple[str, list[int]]] = []
        widths: list[int] = []
        state = self.state
        for kind, arg in ops:
            if kind == "move":
                target = cast(str, arg)
                wire_bits = self._path_bits(tms_path(state, target))
                if wire_bits:
                    wire.append(("move", wire_bits))
                state = target
            elif kind == "scan":
                bits = cast(list[int], arg)
                if not bits:
                    raise ValueError("empty scan op")
                if state not in ("IRSHIFT", "DRSHIFT"):
                    raise ValueError(f"scan op in {state}, not IR/DR shift")
                wire.append(("scan", bits))
                widths.append(len(bits))
                state = "IREXIT1" if state == "IRSHIFT" else "DREXIT1"
            else:
                raise ValueError(f"unknown script op {kind!r}")
        if not wire:
            return []
        tdo = self.link.scan_script(wire)
        self._sync()
        if self.state != state:
            raise RuntimeError(f"TAP desync: host {state}, firmware {self.state}")
        if len(tdo) != len(widths):
            raise RuntimeError(
                f"script returned {len(tdo)} scans, expected {len(widths)}")
        return tdo

    # -- TAP.7 ---------------------------------------------------------

    def _ctrl_path(self, path: list[str], nbits: int, start: str, end: str):
        if start in ("IDLE", "DRUPDATE"):
            path.extend(["DRSELECT", "DRCAPTURE"])
        elif start == "DRPAUSE":
            path.append("DREXIT2")
        elif start != "DREXIT2":
            raise ValueError(f"bad start state {start}")

        path.extend(["DRSHIFT"] * nbits)

        if end != "DRSHIFT" and (nbits or start not in ("DRPAUSE", "DREXIT2")):
            path.append("DREXIT1")

        if end == "DRPAUSE":
            path.extend(["DRUPDATE", "DRSELECT", "DRCAPTURE", "DREXIT1", "DRPAUSE"])
        elif end == "IDLE":
            path.extend(["DRUPDATE", "IDLE"])
        elif end == "DRUPDATE":
            path.append("DRUPDATE")
        elif end != "DRSHIFT":
            raise ValueError(f"bad end state {end}")

    def tap7_control_level(self, level: int):
        """IEEE 1149.7 6.2 extended control scan: n zero-bit scans then a
        one-bit scan, ending in IDLE (the TI sequence)."""
        self.move_to("IDLE")
        path: list[str] = ["IDLE"]
        start = "IDLE"
        for _ in range(level):
            self._ctrl_path(path, 0, start, "DRUPDATE")
            start = "DRUPDATE"
        self._ctrl_path(path, 1, start, "IDLE")
        self.pathmove(path)

    def tap7_command(self, cmd: int, operand: int, auto_check_packet: bool = True):
        """Encode a TAP.7 command as two DR scan lengths (IEEE 1149.7 6.2).

        The framework appends a check packet after a command whenever the
        advanced protocol is active (or the command switches to it).  That
        automatic packet is the only one the target needs: on real silicon an
        extra explicit packet pushes the total out of the valid 7+3k grid in
        OScan1 and drops the target out of check-process-active mode.
        """
        self.move_to("IDLE")
        path: list[str] = ["IDLE"]
        self._ctrl_path(path, cmd, "IDLE", "DRUPDATE")
        self._ctrl_path(path, operand, "DRUPDATE", "IDLE")
        self.pathmove(path)

        if not auto_check_packet:
            return

        advanced = self.link.fmt in ("oscan1", "oscan2")
        switching_to_advanced = cmd == STFMT and operand > 3
        if not (advanced or switching_to_advanced):
            return

        size = 5 if switching_to_advanced else 4
        if advanced:
            # cjtag_add_chk_pkt() first emits one scan-packet clock, which in
            # IDLE is a single TMS=0 bit in the *current* format.  The body
            # that follows is raw TCKC clocks, not scan packets.
            self.link.raw_bits([0])
        self.link.slow_bits(self.check_packet_bits(size))
        self._sync()

    @staticmethod
    def check_packet_bits(size: int) -> list[int]:
        """IEEE 1149.7 11.7.9: preamble, CP_NOP body, postamble."""
        if size < 4:
            raise ValueError("check packet must be at least 4 packets")
        bits = [0] * size
        index = size - 4
        while index >= 1:
            bits[index] = 1
            index -= 2
        return bits

    def check_packet(self, size: int = 4):
        if self.state != "IDLE":
            self.move_to("IDLE")
        self.link.slow_bits(self.check_packet_bits(size))
        self._sync()


__all__ = [
    "TapController",
    "STMC",
    "STC1",
    "STFMT",
    "CCE",
]
