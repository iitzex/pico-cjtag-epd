# SPDX-License-Identifier: MIT
"""Target session: lifecycle, memory/register access and execution control."""

from __future__ import annotations

import time
from typing import cast

import cjtagctl as cjtag

from .gdb_fpb import DFSR, FPB_DFSR_BKPT, FPB_DFSR_HALTED, Fpb
from .gdb_memory import read_memory, write_memory

# CTRL/STAT sticky error bits: WDATAERR, STICKYERR, STICKYCMP, STICKYORUN.
# While any of them is set the AHB-AP answers every access with zero.
STICKY_BITS = (1 << 7) | (1 << 5) | (1 << 4) | (1 << 1)
# DHCSR sticky status bits.  Both clear on a read of DHCSR.
DHCSR_S_RETIRE_ST = 1 << 24
DHCSR_S_RESET_ST = 1 << 25

TARGET_XML = b"""<?xml version="1.0"?>
<!DOCTYPE target SYSTEM "gdb-target.dtd">
<target version="1.0">
  <architecture>arm</architecture>
  <feature name="org.gnu.gdb.arm.m-profile">
    <reg name="r0" bitsize="32" type="uint32"/>
    <reg name="r1" bitsize="32" type="uint32"/>
    <reg name="r2" bitsize="32" type="uint32"/>
    <reg name="r3" bitsize="32" type="uint32"/>
    <reg name="r4" bitsize="32" type="uint32"/>
    <reg name="r5" bitsize="32" type="uint32"/>
    <reg name="r6" bitsize="32" type="uint32"/>
    <reg name="r7" bitsize="32" type="uint32"/>
    <reg name="r8" bitsize="32" type="uint32"/>
    <reg name="r9" bitsize="32" type="uint32"/>
    <reg name="r10" bitsize="32" type="uint32"/>
    <reg name="r11" bitsize="32" type="uint32"/>
    <reg name="r12" bitsize="32" type="uint32"/>
    <reg name="sp" bitsize="32" type="data_ptr"/>
    <reg name="lr" bitsize="32" type="uint32"/>
    <reg name="pc" bitsize="32" type="code_ptr"/>
    <reg name="xpsr" bitsize="32" type="uint32"/>
  </feature>
</target>
"""

# A valid (non-empty) memory map keeps GDB from warning "while parsing target
# memory map: no element found".  Every region GDB should read must be listed:
# with ``mem inaccessible-by-default`` on (the GDB default) anything omitted
# becomes unreadable.  Flash and ROM are tagged ``rom`` because the server
# cannot program them; SRAM and the peripheral windows are writable.
MEMORY_MAP = b"""<?xml version="1.0"?>
<!DOCTYPE memory-map PUBLIC "+//IDN gnu.org//DTD GDB Memory Map V1.0//EN" "http://sourceware.org/gdb/gdb-memory-map.dtd">
<memory-map>
  <memory type="rom" start="0x00000000" length="0x20000"/>
  <memory type="rom" start="0x10000000" length="0x20000"/>
  <memory type="ram" start="0x11000000" length="0x2000"/>
  <memory type="ram" start="0x20000000" length="0x5000"/>
  <memory type="ram" start="0x40000000" length="0x40000000"/>
  <memory type="ram" start="0xe0000000" length="0x1000000"/>
</memory-map>
"""


class Target:
    def __init__(self, args):
        self.args = args
        # Assigned by open().  They are annotated as non-optional so the
        # accessors can use them without a guard; cast(None) keeps the
        # pre-open value at runtime so callers can still test for None.
        self.link = cast("cjtag.PicoLink", None)
        self.tap = cast("cjtag.TapController", None)
        self.fpb = cast("Fpb", None)
        self.verify_writes = not args.no_verify_writes

    # -- lifecycle ----------------------------------------------------
    def open(self):
        self.link = cjtag.PicoLink(self.args.port, self.args.baud,
                                   verbose=self.args.verbose,
                                   allow_binary=getattr(
                                       self.args, "protocol", "auto") != "text")
        self.tap = cjtag.TapController(self.link)
        print("firmware:", self.link.info(), flush=True)
        self.route(reset_first=self.args.reset_first)

        cjtag.dap_power_up(self.tap)
        try:
            cjtag.cpu_halt(self.tap)
        except Exception as exc:
            print(f"[target] halt failed ({exc}); powering MCU domains",
                  flush=True)
            cjtag.target_prepare(self.tap)
            cjtag.cpu_halt(self.tap)

        self.fpb = Fpb(self.read32, self.write32)
        self.fpb.init()
        self.clear_dfsr()
        state = self.read32(cjtag.DHCSR)
        pc = cjtag.read_core_reg(self.tap, 15)
        print(f"[target] halted DHCSR=0x{state:08x} PC=0x{pc:08x}",
              flush=True)

    def close(self):
        if self.link is not None:
            self.link.close()

    def route(self, reset_first: bool):
        cjtag.cc26x0_route(
            self.link, self.tap, self.args.format, self.args.speed,
            self.args.settle_us, reset_first=reset_first,
            port=self.args.tap_port, verbose=self.args.verbose)

    # -- primitive access --------------------------------------------
    def _ctrl_stat(self) -> int:
        return cjtag.dp_read(self.tap, cjtag.DP_CTRL_STAT)

    def clear_errors(self):
        """Clear a sticky AP error left by an earlier failed access.

        Not used on the normal access path (we check after each access), but
        kept as an explicit recovery hook.
        """
        ctrl = self._ctrl_stat()
        if ctrl & STICKY_BITS:
            print(f"[target] clearing sticky AP error "
                  f"(CTRL/STAT=0x{ctrl:08x})", flush=True)
            cjtag.dap_clear_sticky(self.tap)

    def check_errors(self):
        """Turn a sticky AP error into a GDB error instead of zeros."""
        ctrl = self._ctrl_stat()
        if ctrl & STICKY_BITS:
            cjtag.dap_clear_sticky(self.tap)
            raise RuntimeError(f"AP bus error (CTRL/STAT=0x{ctrl:08x})")

    def read32(self, address: int) -> int:
        return cjtag.mem_read32(self.tap, address)

    def write32(self, address: int, value: int):
        cjtag.mem_write32(self.tap, address, value)

    def _checked(self, fn, *args):
        value = fn(*args)
        self.check_errors()
        return value

    def read_memory(self, address: int, length: int) -> bytes:
        return self._checked(read_memory, self.tap, address, length)

    def write_memory(self, address: int, data: bytes):
        write_memory(self.tap, address, data, verify=self.verify_writes)
        self.check_errors()

    def read_reg(self, number: int) -> int:
        return self._checked(cjtag.read_core_reg, self.tap, number)

    def write_reg(self, number: int, value: int):
        cjtag.write_core_reg(self.tap, number, value)
        self.check_errors()

    def read_regs(self) -> list[int]:
        values = [cjtag.read_core_reg(self.tap, number) for number in range(17)]
        self.check_errors()
        return values

    def write_regs(self, values: list[int]):
        # xPSR is written last so the Thumb bit agrees with the new PC.
        for number in range(16):
            cjtag.write_core_reg(self.tap, number, values[number])
        cjtag.write_core_reg(self.tap, 16, values[16])
        self.check_errors()

    # -- execution control -------------------------------------------
    def is_halted(self) -> bool:
        return bool(cjtag.mem_read32(self.tap, cjtag.DHCSR) & cjtag.S_HALT)

    def wait_halt(self, timeout_s: float = 2.0) -> bool:
        deadline = time.monotonic() + timeout_s
        interval = 0.0002
        while True:
            if self.is_halted():
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(interval)
            interval = min(interval * 1.5, 0.005)

    def halt(self):
        if not self.is_halted():
            cjtag.cpu_halt(self.tap)

    def resume(self):
        # Reading DHCSR clears the sticky retire/reset flags, so the next read
        # describes what happened after this resume and not an earlier halt.
        cjtag.mem_read32(self.tap, cjtag.DHCSR)
        cjtag.cpu_resume(self.tap)
        # The DHCSR write is posted through the AHB-AP.  A breakpoint at or
        # just after the resume PC fires quickly, so S_HALT may already be set
        # again on the first poll.  Treat a retired instruction, a debug event,
        # or a reset as proof that the core really did run.
        deadline = time.monotonic() + 1.0
        interval = 0.0002
        while True:
            state = cjtag.mem_read32(self.tap, cjtag.DHCSR)
            if not (state & cjtag.S_HALT):
                return
            if state & (DHCSR_S_RETIRE_ST | DHCSR_S_RESET_ST):
                return
            if self.read_dfsr() & (FPB_DFSR_BKPT | FPB_DFSR_HALTED):
                return
            if time.monotonic() >= deadline:
                raise RuntimeError("core did not resume (S_HALT stayed set)")
            time.sleep(interval)
            interval = min(interval * 1.5, 0.005)

    def step(self):
        before = cjtag.read_core_reg(self.tap, 15)
        # Step over a comparator matching the current PC, then put it back.
        suspended = self.fpb.suspend_for_step(before) if self.fpb else []
        try:
            cjtag.cpu_step(self.tap)
            # C_STEP leaves S_HALT set, so wait for PC change / retire evidence.
            deadline = time.monotonic() + 2.0
            interval = 0.0005
            while True:
                after = cjtag.read_core_reg(self.tap, 15)
                if after != before:
                    return
                state = cjtag.mem_read32(self.tap, cjtag.DHCSR)
                if state & cjtag.S_HALT and time.monotonic() >= deadline:
                    # A self-branch can retire without changing PC; accept only
                    # after timeout window when core is still halted.
                    return
                if time.monotonic() >= deadline:
                    raise RuntimeError("core did not halt after single-step")
                time.sleep(interval)
                interval = min(interval * 1.5, 0.01)
        finally:
            if self.fpb:
                self.fpb.restore_after_step(suspended)

    def read_dfsr(self) -> int:
        try:
            return cjtag.mem_read32(self.tap, DFSR)
        except Exception:
            return 0

    def clear_dfsr(self):
        try:
            cjtag.mem_write32(self.tap, DFSR,
                              FPB_DFSR_HALTED | FPB_DFSR_BKPT | (1 << 2) |
                              (1 << 3) | (1 << 4))
        except Exception:
            pass

    # -- reset / detach ----------------------------------------------
    def reset(self):
        print("[target] reset via cJTAG escape", flush=True)
        self.link.escape(10)
        self.tap.state = "RESET"
        self.route(reset_first=False)
        cjtag.dap_power_up(self.tap)
        cjtag.cpu_halt(self.tap)
        self.fpb.init()
        print("[target] reset complete", flush=True)

    def detach(self):
        try:
            if self.fpb is not None:
                self.fpb.clear_all()
            cjtag.mem_read32(self.tap, cjtag.DHCSR)
            cjtag.cpu_resume(self.tap)
            time.sleep(0.05)
            state = cjtag.mem_read32(self.tap, cjtag.DHCSR)
            if state == 0xFFFFFFFF:
                # A stale sticky error, or the target reset right after the
                # resume, can poison the next AP read.  Clear it and retry
                # once so a successful detach is not reported as a failure.
                cjtag.dap_clear_sticky(self.tap)
                state = cjtag.mem_read32(self.tap, cjtag.DHCSR)
            halted = (state >> 17) & 1
            print(f"[target] detached; resumed DHCSR=0x{state:08x} "
                  f"S_HALT={halted}", flush=True)
        except Exception as exc:
            print(f"[target] detach failed: {exc}", flush=True)

    # -- monitor ------------------------------------------------------
    def status(self) -> str:
        dhcsr = self.read32(cjtag.DHCSR)
        dfsr = self.read_dfsr()
        pc = self.read_reg(15)
        sp = self.read_reg(13)
        fpb = self.fpb.status() if self.fpb else "FPB not initialised"
        return (f"DHCSR=0x{dhcsr:08x} S_HALT={(dhcsr >> 17) & 1} "
                f"DFSR=0x{dfsr:08x} PC=0x{pc:08x} SP=0x{sp:08x}; {fpb}")


__all__ = [
    "STICKY_BITS",
    "DHCSR_S_RETIRE_ST",
    "DHCSR_S_RESET_ST",
    "TARGET_XML",
    "MEMORY_MAP",
    "Target",
]
