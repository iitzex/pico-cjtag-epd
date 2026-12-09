# SPDX-License-Identifier: MIT
"""Load and run an arbitrary raw binary in target SRAM (no restore)."""

from __future__ import annotations

from .core import CORE_REG_PC, CORE_REG_SP, cpu_halt, cpu_resume, write_core_reg
from .gpio import target_prepare
from .mem import mem_write32
from .route import dap_power_up
from .sram import quiesce_system
from .tap import TapController

SRAM_DEFAULT_BASE = 0x20000000
SRAM_DEFAULT_TOP = 0x20005000


def run_sram_bin(tap: TapController, data: bytes, base: int = SRAM_DEFAULT_BASE,
                 *, stack_top: int = SRAM_DEFAULT_TOP) -> dict:
    """Load raw bytes into SRAM, set SP/PC, and start the CPU.

    Mode is intentionally non-restoring: CPU/SRAM/peripheral state is NOT
    restored after launch. Use for examples that should keep running.
    Power-cycle or re-run a restoring command to recover target state.
    """
    if not data:
        raise ValueError("binary is empty")
    if base < 0 or base & 3:
        raise ValueError("base must be a word-aligned 32-bit address")
    if stack_top & 3:
        raise ValueError("stack_top must be word-aligned")

    image = bytes(data)
    if len(image) % 4:
        image += b"\x00" * (4 - (len(image) % 4))
    words = [int.from_bytes(image[i:i + 4], "little")
             for i in range(0, len(image), 4)]

    dap_power_up(tap)
    target_prepare(tap)
    cpu_halt(tap)

    # Quiesce system for deterministic bare-metal start.
    quiesce_system(tap)

    # Write word-by-word for robustness across MEM-AP auto-increment quirks.
    for i, w in enumerate(words):
        mem_write32(tap, base + i * 4, w)
    write_core_reg(tap, CORE_REG_SP, stack_top)
    write_core_reg(tap, CORE_REG_PC, base | 1)  # Thumb entry
    write_core_reg(tap, 16, 0x01000000)          # xPSR.T
    cpu_resume(tap)

    return {
        "base": base,
        "bytes": len(data),
        "words": len(words),
        "stack_top": stack_top,
        "pc": base | 1,
        "restored": False,
    }


__all__ = ["SRAM_DEFAULT_BASE", "SRAM_DEFAULT_TOP", "run_sram_bin"]
