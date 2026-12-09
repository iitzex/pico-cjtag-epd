# SPDX-License-Identifier: MIT
"""Shared helpers for example SRAM regression tests.

Builds one of the CC2640 target examples under ``examples/`` with the Arm GNU
toolchain, loads it into SRAM through cjtagctl, and samples GPIO output pins
while the example runs.  Used by ``test_example_led_hw.py`` and
``test_example_epd_hw.py``.

These helpers do not restore target state: the loaded example keeps running
until the test halts the core at the end.  Power-cycle the target afterwards.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_DIR))

import cjtagctl as cjtag  # noqa: E402  (needs REPO_DIR on sys.path)

EXAMPLES_DIR = REPO_DIR / "examples"
BUILD_DIR = REPO_DIR / "build" / "examples"
SRAM_LINKER_SCRIPT = EXAMPLES_DIR / "common" / "sram.ld"

LED_RED = 1 << 3
LED_BLUE = 1 << 4
LEDS = LED_RED | LED_BLUE

CC = "arm-none-eabi-gcc"
OBJCOPY = "arm-none-eabi-objcopy"
SRAM_START = cjtag.SRAM_DEFAULT_BASE
SRAM_END = 0x20005000


def build_example(name: str, source: Path) -> tuple[Path, Path]:
    """Compile *source* into ``build/examples/<name>/<name>.{elf,bin}``."""
    out_dir = BUILD_DIR / name
    out_dir.mkdir(parents=True, exist_ok=True)
    elf = out_dir / f"{name}.elf"
    binary = out_dir / f"{name}.bin"
    commands = [
        [CC, "-mcpu=cortex-m3", "-mthumb", "-Os", "-ffreestanding",
         "-nostdlib", "-Wall", "-Wextra", "-T", str(SRAM_LINKER_SCRIPT),
         "-o", str(elf), str(source)],
        [OBJCOPY, "-O", "binary", str(elf), str(binary)],
    ]
    for command in commands:
        result = subprocess.run(command, cwd=str(REPO_DIR),
                                capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(
                f"command failed ({result.returncode}): "
                f"{' '.join(command)}\n{result.stdout}{result.stderr}")
    return elf, binary


def open_target(port: str, speed: int, fmt: str):
    """Bring up cJTAG and return ``(link, tap)`` ready for SRAM loads."""
    link = cjtag.PicoLink(port, verbose=False)
    tap = cjtag.TapController(link)
    print("firmware:", link.info())
    cjtag.cc26x0_route(link, tap, fmt, speed, 1000,
                       reset_first=False, verbose=False)
    cjtag.dap_power_up(tap)
    return link, tap


def load_sram(tap, binary: Path) -> dict:
    """Load *binary* into SRAM, start it, and verify the load read-back."""
    data = binary.read_bytes()
    outcome = cjtag.run_sram_bin(tap, data)
    padded = data + b"\x00" * (-len(data) % 4)
    words = [int.from_bytes(padded[i:i + 4], "little")
             for i in range(0, min(len(padded), 256), 4)]
    readback = cjtag.mem_read_block(tap, SRAM_START, len(words))
    outcome["load_readback_match"] = readback == words
    outcome["load_readback_words"] = len(words)
    return outcome


def read_pins(tap) -> int:
    """Read the GPIO output latch (stable while the core runs)."""
    return cjtag.mem_read32(tap, cjtag.GPIO_DOUT)


def trace_pins(tap, mask: int, duration_s: float, interval_s: float = 0.005,
               stop=None) -> list[tuple[float, int]]:
    """Sample ``DOUT & mask`` until *duration_s* elapses or ``stop()`` is true."""
    samples: list[tuple[float, int]] = []
    deadline = time.monotonic() + duration_s
    while True:
        started = time.monotonic()
        if started >= deadline:
            break
        samples.append((started, read_pins(tap) & mask))
        if stop is not None and stop(samples):
            break
        remaining = interval_s - (time.monotonic() - started)
        if remaining > 0:
            time.sleep(remaining)
    return samples


def runs(samples: list[tuple[float, int]], mask: int) -> list[tuple[bool, float, float]]:
    """Group samples into ``(level, start, end)`` runs for *mask*."""
    result: list[tuple[bool, float, float]] = []
    for when, value in samples:
        level = bool(value & mask)
        if result and result[-1][0] == level:
            result[-1] = (level, result[-1][1], when)
        else:
            result.append((level, when, when))
    return result


def complete_widths(samples: list[tuple[float, int]], mask: int,
                    level: bool) -> list[float]:
    """Widths of *level* runs that start and end inside the trace."""
    grouped = runs(samples, mask)
    return [end - start
            for index, (value, start, end) in enumerate(grouped)
            if value is level and 0 < index < len(grouped) - 1]


def transitions(samples: list[tuple[float, int]], mask: int) -> int:
    return max(0, len(runs(samples, mask)) - 1)


def duty_windows(samples: list[tuple[float, int]], mask: int,
                 window_s: float) -> list[float]:
    """Fraction of high samples per fixed window (used to see PWM change)."""
    if not samples:
        return []
    start = samples[0][0]
    buckets: dict[int, list[bool]] = {}
    for when, value in samples:
        index = int((when - start) / window_s)
        buckets.setdefault(index, []).append(bool(value & mask))
    return [sum(bucket) / len(bucket) for _, bucket in sorted(buckets.items())
            if len(bucket) >= 5]


def halt_and_check(tap) -> dict:
    """Halt the core and report where it was executing."""
    state = cjtag.cpu_halt(tap)
    pc = cjtag.read_core_reg(tap, cjtag.CORE_REG_PC)
    sp = cjtag.read_core_reg(tap, cjtag.CORE_REG_SP)
    return {
        "dhcsr": state,
        "halted": bool(state & cjtag.S_HALT),
        "pc": pc,
        "sp": sp,
        "pc_in_sram": SRAM_START <= pc < SRAM_END,
        "sp_in_sram": SRAM_START <= sp <= SRAM_END,
    }


__all__ = [
    "REPO_DIR",
    "EXAMPLES_DIR",
    "BUILD_DIR",
    "LED_RED",
    "LED_BLUE",
    "LEDS",
    "SRAM_START",
    "SRAM_END",
    "build_example",
    "open_target",
    "load_sram",
    "read_pins",
    "trace_pins",
    "runs",
    "complete_widths",
    "transitions",
    "duty_windows",
    "halt_and_check",
]
