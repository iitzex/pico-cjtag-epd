#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Hardware flash write/erase/verify test for CC2640R2 + cjtagctl.

This is an integration test that runs on real hardware.  It:

  1. brings up 2-wire cJTAG and routes the Cortex-M TAP,
  2. erases the 0x1E000 sector (deliberately NOT the CCFG sector),
  3. programs a run-unique 64-byte pattern through the CC2640 ROM
     DriverLib API executed from SRAM,
  4. reads the sector back through the AHB-AP and compares it word by word.

It reuses ``cjtag.flash_test()`` and prints a PASS/FAIL summary plus timing.
The CPU is left halted afterwards because the erased sector may have held
code used by the interrupted application.

Usage:
    .venv/bin/python cjtagctl/test_flash_hw.py --port /dev/tty.usbmodem1101

Exit code 0 = PASS, 1 = FAIL.  The serial port is grabbed for the duration
of the run, so make sure no GDB server / other host tool is using it.
"""

from __future__ import annotations

import argparse
import random
import sys
import time

import cjtagctl as cjtag


def make_pattern(seed: int | None) -> list[int]:
    """Return 16 non-uniform words so a stale/erased sector cannot pass."""
    rng = random.Random(seed)
    words = [rng.getrandbits(32) for _ in range(len(cjtag.FLASH_TEST_DATA))]
    # Avoid a pattern that is all 0xFFFFFFFF (identical to erased flash).
    if all(word == 0xFFFFFFFF for word in words):
        words[0] = 0x00000000
    return words


def run(port: str, speed: int, fmt: str, timeout_s: float,
        seed: int | None) -> int:
    pattern = make_pattern(seed)
    print(f"flash test target: 0x{cjtag.FLASH_TEST_ADDRESS:08x} "
          f"(sector 0x{cjtag.FLASH_TEST_SECTOR_SIZE:x}, "
          f"{len(pattern) * 4} bytes, CCFG excluded)")
    print("pattern:", " ".join(f"{word:08x}" for word in pattern))

    link = cjtag.PicoLink(port, verbose=False)
    tap = cjtag.TapController(link)
    try:
        print("firmware:", link.info())
        cjtag.cc26x0_route(link, tap, fmt, speed, 1000,
                           reset_first=False, verbose=False)
        cjtag.dap_power_up(tap)

        print(f"erasing + programming 0x{cjtag.FLASH_TEST_ADDRESS:08x} ...")
        try:
            outcome = cjtag.flash_test(tap, timeout_s=timeout_s, data=pattern)
        except RuntimeError as exc:
            print(f"FAIL: {exc}")
            print("      target may be halted; inspect and power-cycle "
                  "before normal use")
            return 1

        readback = cjtag.mem_read_block(
            tap, cjtag.FLASH_TEST_ADDRESS, len(pattern))

        mismatch = next(
            (i for i, (want, got) in enumerate(zip(pattern, readback))
             if want != got), None)

        ok = (
            outcome["flag"] == cjtag.FLASH_TEST_MAGIC
            and outcome["erase_status"] == 0
            and outcome["program_status"] == 0
            and readback == pattern
        )

        print()
        print(f"erase status   = 0x{outcome['erase_status']:08x}")
        print(f"program status = 0x{outcome['program_status']:08x}")
        print(f"done flag      = 0x{outcome['flag']:08x} "
              f"({'MAGIC' if outcome['flag'] == cjtag.FLASH_TEST_MAGIC else 'BAD'})")
        print(f"elapsed        = {outcome['elapsed'] * 1000:.0f} ms")
        print(f"readback       = "
              f"{'MATCH' if readback == pattern else 'MISMATCH'} "
              f"({len(readback)} words)")
        if mismatch is not None:
            print(f"first mismatch word[{mismatch}]: "
                  f"wrote 0x{pattern[mismatch]:08x} "
                  f"read 0x{readback[mismatch]:08x}")

        print()
        print("RESULT:", "PASS" if ok else "FAIL")
        if ok:
            print("        flash erase/program/read-back verified; CPU left "
                  "halted")
            print("        power-cycle the target before normal use")
        return 0 if ok else 1
    finally:
        link.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Hardware flash write/verify test (erases 0x1E000)")
    parser.add_argument("--port", default="/dev/tty.usbmodem1101",
                        help="Pico USB CDC device (default "
                             "/dev/tty.usbmodem1101)")
    parser.add_argument("--speed", type=int, default=5000,
                        help="TCKC kHz (default 5000)")
    parser.add_argument("--format", choices=["oscan1", "oscan2"],
                        default="oscan1")
    parser.add_argument("--timeout", type=float, default=10.0,
                        help="seconds to wait for the flash stub (default 10)")
    parser.add_argument("--seed", type=int, default=None,
                        help="pattern seed (default: time-based, run-unique)")
    args = parser.parse_args(argv)

    seed = args.seed if args.seed is not None else int(time.time() * 1000)
    try:
        return run(args.port, args.speed, args.format,
                   max(0.1, args.timeout), seed)
    except Exception as exc:  # noqa: BLE001 - report any bring-up failure
        print(f"FAIL: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
