# SPDX-License-Identifier: MIT
"""Cortex-M core debug: halt/resume/step and core register access."""

from __future__ import annotations

import time

from .mem import mem_read32, mem_write32
from .tap import TapController

DHCSR = 0xE000EDF0
DCRSR = 0xE000EDF4
DCRDR = 0xE000EDF8
DEMCR = 0xE000EDFC

DBGKEY = 0xA05F0000
C_DEBUGEN = 1 << 0
C_HALT = 1 << 1
C_STEP = 1 << 2
S_REGRDY = 1 << 16
S_HALT = 1 << 17
S_SLEEP = 1 << 18
S_LOCKUP = 1 << 19

DCRSR_REGWNR = 1 << 16
DCRSR_REGSEL_MASK = 0x1F
CORE_REG_SP = 13
CORE_REG_PC = 15

CORE_REGS_ALL = list(range(17))  # r0-r15, xPSR


def cpu_halt(tap: TapController, timeout_s: float = 1.0) -> int:
    """Halt the Cortex-M core and wait for S_HALT."""
    mem_write32(tap, DHCSR, DBGKEY | C_DEBUGEN | C_HALT)
    deadline = time.monotonic() + timeout_s
    interval = 0.0002
    while True:
        value = mem_read32(tap, DHCSR)
        if value & S_HALT:
            return value
        if time.monotonic() >= deadline:
            raise RuntimeError("CPU did not reach the halted state")
        time.sleep(interval)
        interval = min(interval * 1.5, 0.002)


def cpu_resume(tap: TapController):
    """Resume the Cortex-M core."""
    mem_write32(tap, DHCSR, DBGKEY | C_DEBUGEN)


def cpu_reset(tap: TapController):
    """System reset request via AIRCR (VECTKEY + SYSRESETREQ)."""
    mem_write32(tap, 0xE000ED0C, 0x05FA0004)
    # The reset also clears the AHB-AP configuration; force CSW/SELECT to be
    # reprogrammed before the next memory access.
    tap.invalidate_dap()


def cpu_step(tap: TapController) -> int:
    """Single-step the Cortex-M core (it halts again afterwards).

    C_HALT must be clear: while it is set the core stays halted and ignores
    C_STEP.  Writing C_STEP alone lets one instruction retire, after which
    the core sets S_HALT again.
    """
    mem_write32(tap, DHCSR, DBGKEY | C_DEBUGEN | C_STEP)
    return mem_read32(tap, DHCSR)


def _wait_core_reg(tap: TapController, timeout_s: float = 1.0):
    deadline = time.monotonic() + timeout_s
    interval = 0.0002
    while True:
        if mem_read32(tap, DHCSR) & S_REGRDY:
            return
        if time.monotonic() >= deadline:
            raise RuntimeError("core register transfer did not complete")
        time.sleep(interval)
        interval = min(interval * 1.5, 0.002)


def read_core_reg(tap: TapController, reg: int) -> int:
    """Read a Cortex-M core register via DCRSR/DCRDR (0-15, 16=xPSR, ...)."""
    mem_write32(tap, DCRSR, reg & DCRSR_REGSEL_MASK)
    _wait_core_reg(tap)
    return mem_read32(tap, DCRDR)


def write_core_reg(tap: TapController, reg: int, value: int):
    """Write a Cortex-M core register via DCRDR/DCRSR."""
    mem_write32(tap, DCRDR, value & 0xFFFFFFFF)
    mem_write32(tap, DCRSR, DCRSR_REGWNR | (reg & DCRSR_REGSEL_MASK))
    _wait_core_reg(tap)


__all__ = [
    "DHCSR",
    "DCRSR",
    "DCRDR",
    "DEMCR",
    "DBGKEY",
    "C_DEBUGEN",
    "C_HALT",
    "C_STEP",
    "S_REGRDY",
    "S_HALT",
    "S_SLEEP",
    "S_LOCKUP",
    "DCRSR_REGWNR",
    "DCRSR_REGSEL_MASK",
    "CORE_REG_SP",
    "CORE_REG_PC",
    "CORE_REGS_ALL",
    "cpu_halt",
    "cpu_resume",
    "cpu_reset",
    "cpu_step",
    "read_core_reg",
    "write_core_reg",
]
