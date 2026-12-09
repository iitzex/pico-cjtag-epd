# SPDX-License-Identifier: MIT
"""SRAM-resident Thumb test program: load, run, verify, restore."""

from __future__ import annotations

import time

from .core import (
    CORE_REG_PC,
    CORE_REG_SP,
    CORE_REGS_ALL,
    cpu_halt,
    cpu_resume,
    read_core_reg,
    write_core_reg,
)
from .gpio import GPIO_DOE, IOC_BASE, target_prepare
from .mem import mem_read32, mem_read_block, mem_write32, mem_write_block
from .route import dap_power_up
from .tap import TapController

# Cortex-M system control space (SCS) registers touched by sram_run.
SYST_CSR = 0xE000E010
NVIC_ISER = 0xE000E100
NVIC_ICER = 0xE000E180
MPU_CTRL = 0xE000ED94

# SRAM test program, assembled from cjtagctl/sram_prog.S (25 words / 100 bytes).
# It computes 1..100, stores the sum at SRAM_RESULT, toggles DIO6, then writes
# SRAM_DONE_MAGIC at SRAM_FLAG and loops forever.
SRAM_BASE = 0x20000000
SRAM_RESULT = 0x20000200
SRAM_FLAG = 0x20000204
SRAM_TOP = 0x20005000          # 20 KB SRAM
SRAM_EXPECTED_SUM = 5050
SRAM_DONE_MAGIC = 0xC0DEF00D
SRAM_PROG_WORDS = [
    0x21012000, 0x18402264, 0x42913101, 0x4B0CD9FB,
    0x4B0C6018, 0x601C4C0C, 0x24404B0C, 0x4D0C601C,
    0x270A4E0C, 0x480C602C, 0xD1FD3801, 0x480A6034,
    0xD1FD3801, 0xD1F53F01, 0x4C094B08, 0xE7FE601C,
    0x20000200, 0x40081018, 0x20006000, 0x400220D0,
    0x40022090, 0x400220A0, 0x00061A80, 0x20000204,
    0xC0DEF00D,
]
# SRAM span saved/restored around the run: program + RESULT + FLAG.
SRAM_TEST_START = SRAM_BASE
SRAM_TEST_WORDS = (max(SRAM_RESULT, SRAM_FLAG) - SRAM_TEST_START) // 4 + 2


def quiesce_system(tap: TapController):
    """Stop SysTick, MPU and all NVIC interrupts for deterministic SRAM runs."""
    mem_write32(tap, SYST_CSR, 0)
    mem_write32(tap, MPU_CTRL, 0)
    mem_write_block(tap, NVIC_ICER, [0xFFFFFFFF] * 8)


def sram_run(tap: TapController, timeout_s: float = 5.0) -> dict:
    """Load the Thumb test program into SRAM, run it, verify, then restore.

    The core is halted, all CPU state that the program can disturb is saved,
    interrupts / SysTick / the MPU are disabled for the run, and everything is
    restored afterwards so the firmware we interrupted can continue.

    Returns a dict with the observed result, flag, whether the program
    signalled completion, the elapsed time and whether the restore happened.
    """
    dap_power_up(tap)
    target_prepare(tap)
    cpu_halt(tap)

    core_regs = {reg: read_core_reg(tap, reg) for reg in CORE_REGS_ALL}
    syst_csr = mem_read32(tap, SYST_CSR)
    mpu_ctrl = mem_read32(tap, MPU_CTRL)
    nvic_iser = mem_read_block(tap, NVIC_ISER, 8)
    sram_backup = mem_read_block(tap, SRAM_TEST_START, SRAM_TEST_WORDS)
    iocfg6 = mem_read32(tap, IOC_BASE + 4 * 6)
    gpio_doe = mem_read32(tap, GPIO_DOE)

    ran = False
    flag = 0
    result = 0
    started = time.time()
    try:
        quiesce_system(tap)
        time.sleep(0.001)

        mem_write32(tap, SRAM_FLAG, 0)
        mem_write32(tap, SRAM_RESULT, 0)
        mem_write_block(tap, SRAM_BASE, SRAM_PROG_WORDS)

        write_core_reg(tap, CORE_REG_SP, SRAM_TOP)
        write_core_reg(tap, CORE_REG_PC, SRAM_BASE | 1)  # Thumb state
        write_core_reg(tap, 16, 0x01000000)              # xPSR.T

        cpu_resume(tap)
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            flag = mem_read32(tap, SRAM_FLAG)
            if flag == SRAM_DONE_MAGIC:
                ran = True
                break
            time.sleep(0.005)
        elapsed = time.time() - started
        cpu_halt(tap)
        result = mem_read32(tap, SRAM_RESULT)
    finally:
        mem_write_block(tap, SRAM_TEST_START, sram_backup)
        mem_write32(tap, IOC_BASE + 4 * 6, iocfg6)
        mem_write32(tap, GPIO_DOE, gpio_doe)
        mem_write32(tap, SYST_CSR, syst_csr)
        mem_write32(tap, MPU_CTRL, mpu_ctrl)
        time.sleep(0.001)
        mem_write_block(tap, NVIC_ISER, nvic_iser)
        for reg in CORE_REGS_ALL:
            write_core_reg(tap, reg, core_regs[reg])
        cpu_resume(tap)

    return {
        "result": result,
        "flag": flag,
        "ran": ran,
        "elapsed": elapsed,
        "restored": True,
        "expected": SRAM_EXPECTED_SUM,
    }


__all__ = [
    "SYST_CSR",
    "NVIC_ISER",
    "NVIC_ICER",
    "MPU_CTRL",
    "SRAM_BASE",
    "SRAM_RESULT",
    "SRAM_FLAG",
    "SRAM_TOP",
    "SRAM_EXPECTED_SUM",
    "SRAM_DONE_MAGIC",
    "SRAM_PROG_WORDS",
    "SRAM_TEST_START",
    "SRAM_TEST_WORDS",
    "quiesce_system",
    "sram_run",
]
