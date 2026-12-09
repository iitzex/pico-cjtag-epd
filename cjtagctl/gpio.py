# SPDX-License-Identifier: MIT
"""CC26x0 PRCM / GPIO helpers used to prove the debug path reaches silicon."""

from __future__ import annotations

import time

from .mem import mem_read32, mem_write32
from .route import dap_clear_sticky
from .tap import TapController

GPIO_BASE = 0x40022000
IOC_BASE = 0x40081000
GPIO_DOUT = GPIO_BASE + 0x80
GPIO_DOUTSET = GPIO_BASE + 0x90
GPIO_DOUTCLR = GPIO_BASE + 0xA0
GPIO_DOUTTGL = GPIO_BASE + 0xB0
GPIO_DIN = GPIO_BASE + 0xC0
GPIO_DOE = GPIO_BASE + 0xD0
# IOCFG for a GPIO output with input enabled and no pull.  IE lets DIN read
# the pad back, which is useful for a self-check on an LED or jumper.
IOCFG_GPIO_INPUT = 0x20006000

# CC26x0 PRCM (not the CC26x2 AON_PMCTL layout).
PRCM_BASE = 0x40082000
PRCM_CLKLOADCTL = PRCM_BASE + 0x28
PRCM_GPIOCLKGR = PRCM_BASE + 0x48
PRCM_PDCTL0 = PRCM_BASE + 0x12C
PRCM_PDCTL1 = PRCM_BASE + 0x17C
PRCM_PDCTL0_PERIPH_ON = 1 << 2
PRCM_PDCTL1_CPU_ON = 1 << 1
PRCM_CLKLOAD = 1


def target_prepare(tap: TapController) -> int:
    """Make the MCU power domains and GPIO clock usable by the debugger.

    On CC26x0 the MCU can enter standby with the CPU/PERIPH domains off and
    the GPIO clock gated.  Debug accesses then raise a bus error instead of
    returning register contents.  PRCM lives in the AON domain, so it is
    reachable before the MCU domains are powered.
    """
    dap_clear_sticky(tap)
    pdctl1 = mem_read32(tap, PRCM_PDCTL1)
    mem_write32(tap, PRCM_PDCTL1, pdctl1 | PRCM_PDCTL1_CPU_ON)
    pdctl0 = mem_read32(tap, PRCM_PDCTL0)
    mem_write32(tap, PRCM_PDCTL0, pdctl0 | PRCM_PDCTL0_PERIPH_ON)
    mem_write32(tap, PRCM_GPIOCLKGR, 1)
    mem_write32(tap, PRCM_CLKLOADCTL, PRCM_CLKLOAD)
    time.sleep(0.001)
    return dap_clear_sticky(tap)


def gpio_pulse(tap: TapController, dio: int, count: int = 5,
               period_s: float = 0.2) -> tuple[int, int, int]:
    """Toggle DIO as a GPIO output.  The caller must halt the CPU first.

    Returns (DOUT, DIN_high, DIN_low) after the last falling edge.  DIN is
    sampled with the pin driven high and low; the original IOCFG and DOE
    values are restored before returning.
    """
    if not 0 <= dio <= 31:
        raise ValueError("DIO must be 0..31")

    target_prepare(tap)
    iocfg_addr = IOC_BASE + 4 * dio
    mask = 1 << dio
    old_iocfg = mem_read32(tap, iocfg_addr)
    old_doe = mem_read32(tap, GPIO_DOE)
    din_high = din_low = 0
    try:
        mem_write32(tap, iocfg_addr, IOCFG_GPIO_INPUT)
        mem_write32(tap, GPIO_DOE, old_doe | mask)
        for _ in range(count):
            mem_write32(tap, GPIO_DOUTSET, mask)
            time.sleep(period_s / 2)
            din_high = mem_read32(tap, GPIO_DIN)
            mem_write32(tap, GPIO_DOUTCLR, mask)
            time.sleep(period_s / 2)
            din_low = mem_read32(tap, GPIO_DIN)
        mem_write32(tap, GPIO_DOUTCLR, mask)
        return mem_read32(tap, GPIO_DOUT), din_high, din_low
    finally:
        mem_write32(tap, GPIO_DOE, old_doe)
        mem_write32(tap, iocfg_addr, old_iocfg)


__all__ = [
    "GPIO_BASE",
    "IOC_BASE",
    "GPIO_DOUT",
    "GPIO_DOUTSET",
    "GPIO_DOUTCLR",
    "GPIO_DOUTTGL",
    "GPIO_DIN",
    "GPIO_DOE",
    "IOCFG_GPIO_INPUT",
    "PRCM_BASE",
    "PRCM_CLKLOADCTL",
    "PRCM_GPIOCLKGR",
    "PRCM_PDCTL0",
    "PRCM_PDCTL1",
    "PRCM_PDCTL0_PERIPH_ON",
    "PRCM_PDCTL1_CPU_ON",
    "PRCM_CLKLOAD",
    "target_prepare",
    "gpio_pulse",
]
