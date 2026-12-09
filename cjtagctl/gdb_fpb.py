# SPDX-License-Identifier: MIT
"""Cortex-M3 FPB hardware instruction breakpoints."""

from __future__ import annotations

# Cortex-M3 system control space registers used by the FPB and debug events.
DFSR = 0xE000ED30
FPB_CTRL = 0xE0002000
FPB_COMP0 = 0xE0002008
# FP_CTRL.KEY (bit 1) must be written as one for FP_CTRL/FP_COMP writes to
# take effect; FP_CTRL.ENABLE is bit 0.
FPB_KEY_ENABLE = 0x00000003
FPB_DFSR_BKPT = 1 << 1
FPB_DFSR_HALTED = 1 << 0


class Fpb:
    """Cortex-M3 Flash Patch and Breakpoint unit.

    Cortex-M3 FPB revision 0 compares the code-region word address
    (0x00000000-0x1fffffff) and uses FP_COMP.REPLACE[31:30] to select the
    lower (``01``) or upper (``10``) halfword of that word.  REPLACE=``00``
    means flash patch, not a breakpoint.  Revision 1 and later compare the
    full address bits [31:1].
    """

    def __init__(self, read32, write32, log=print):
        self.read32 = read32
        self.write32 = write32
        self.log = log
        self.available = False
        self.revision = 0
        self.count = 0
        self.by_addr: dict[int, int] = {}

    def init(self):
        self.by_addr.clear()
        ctrl = self.read32(FPB_CTRL)
        if ctrl in (0x00000000, 0xFFFFFFFF):
            self.available = False
            self.log(f"[fpb] unavailable (FP_CTRL=0x{ctrl:08x})")
            return
        self.revision = (ctrl >> 28) & 0xF
        # NUM_CODE is "number of code comparators minus 1".
        self.count = ((ctrl >> 4) & 0xF) + 1
        if self.count > 16:
            self.count = 16
        self.available = self.count > 0
        self.write32(FPB_CTRL, FPB_KEY_ENABLE)
        for index in range(self.count):
            self.write32(FPB_COMP0 + 4 * index, 0)
        self.write32(FPB_CTRL, FPB_KEY_ENABLE)
        self.log(f"[fpb] revision={self.revision} "
                 f"code_comparators={self.count}")

    def _comparator_value(self, addr: int) -> int:
        if self.revision == 0:
            # FP_COMP = REPLACE[31:30] | COMP[28:2] | ENABLE[0].  REPLACE must
            # be 01 (lower halfword) or 10 (upper halfword); 00 is flash patch.
            replace = 0b10 if addr & 2 else 0b01
            return (replace << 30) | (addr & 0x1FFFFFFC) | 1
        # Revision 1+ compares address bits [31:1].
        return (addr & 0xFFFFFFFE) | 1

    def _comparator_matches(self, want: int, got: int) -> bool:
        # Bits [31:1] carry the (possibly halfword-selected) address; bit 0 is
        # ENABLE and reads back as one.
        return (want & 0xFFFFFFFE) == (got & 0xFFFFFFFE) and (got & 1) == 1

    def set(self, addr: int):
        addr &= 0xFFFFFFFE
        if not self.available:
            return False, "FPB unavailable"
        if addr in self.by_addr:
            return True, "already set"
        if self.revision == 0 and addr >= 0x20000000:
            return False, "FPB revision 0 only covers 0x00000000-0x1fffffff"

        used = set(self.by_addr.values())
        for index in range(self.count):
            if index in used:
                continue
            value = self._comparator_value(addr)
            reg = FPB_COMP0 + 4 * index
            self.write32(reg, value)
            got = self.read32(reg)
            if not self._comparator_matches(value, got):
                self.write32(reg, 0)
                self.log(f"[fpb] comparator {index} readback mismatch: "
                         f"wrote 0x{value:08x}, read 0x{got:08x}")
                return False, "FPB comparator write failed"
            self.by_addr[addr] = index
            self.log(f"[fpb] breakpoint 0x{addr:08x} -> comparator {index}")
            return True, "OK"

        return False, "all FPB comparators in use"

    def clear(self, addr: int):
        addr &= 0xFFFFFFFE
        index = self.by_addr.pop(addr, None)
        if index is None:
            return
        self.write32(FPB_COMP0 + 4 * index, 0)
        self.log(f"[fpb] cleared breakpoint 0x{addr:08x}")

    def clear_all(self):
        for index in range(self.count):
            self.write32(FPB_COMP0 + 4 * index, 0)
        self.by_addr.clear()

    def suspend_for_step(self, pc: int):
        """Temporarily disable comparators that match ``pc``.

        GDB does not always send ``z1`` before ``vCont;s``.  If a comparator
        still matches the instruction being stepped, the core would halt
        before retiring it and the PC would never move.  Returns the entries
        to hand back to :meth:`restore_after_step`.
        """
        suspended = []
        for addr, index in list(self.by_addr.items()):
            if (addr & 0xFFFFFFFE) == (pc & 0xFFFFFFFE):
                self.write32(FPB_COMP0 + 4 * index, 0)
                suspended.append((addr, index))
        return suspended

    def restore_after_step(self, suspended):
        for addr, index in suspended:
            if addr in self.by_addr:
                self.write32(FPB_COMP0 + 4 * index,
                             self._comparator_value(addr))

    def status(self) -> str:
        if not self.available:
            return "FPB unavailable"
        if not self.by_addr:
            return f"FPB revision {self.revision}, {self.count} comparators, none set"
        items = ", ".join(f"0x{addr:08x}->{index}"
                          for addr, index in sorted(self.by_addr.items()))
        return (f"FPB revision {self.revision}, {self.count} comparators: "
                f"{items}")


__all__ = [
    "DFSR",
    "FPB_CTRL",
    "FPB_COMP0",
    "FPB_KEY_ENABLE",
    "FPB_DFSR_BKPT",
    "FPB_DFSR_HALTED",
    "Fpb",
]
