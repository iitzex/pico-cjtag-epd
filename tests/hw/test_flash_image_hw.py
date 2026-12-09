#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Hardware image write test: multi-sector erase, program, verify.

This exercises ``cjtag.flash_write()`` on a real CC2640R2L:

  1. brings up 2-wire cJTAG and routes the Cortex-M TAP,
  2. builds a two-segment image in the two sectors below the CCFG sector
     (0x1D000 and 0x1E000), with an unaligned segment start,
  3. erases both sectors, programs the image through the ROM DriverLib API,
  4. reads the image back through the AHB-AP and compares every byte,
  5. checks that an untouched sector (0x1C000) was not erased, and that the
     rest of the erased sector reads as 0xFF.

The two touched sectors are erased in full, so this is destructive to whatever
was stored at 0x1D000-0x1EFFF.  The CPU is left halted afterwards; power-cycle
the target before normal use.

Usage:
    .venv/bin/python cjtagctl/test_flash_image_hw.py --port /dev/tty.usbmodem1101

Exit code 0 = PASS, 1 = FAIL.
"""

from __future__ import annotations

import argparse
import random
import sys

import cjtagctl as cjtag
from cjtagctl.image import Segment

SEGMENT_A = 0x0001D003        # deliberately not word-aligned
SEGMENT_A_BYTES = 61
SEGMENT_B = 0x0001E000
SEGMENT_B_BYTES = 64
UNTOUCHED_SECTOR = 0x0001C000


def make_bytes(seed: int, count: int) -> bytes:
    rng = random.Random(seed)
    data = bytes(rng.getrandbits(8) for _ in range(count))
    return data or b"\x00"


def read_bytes(tap, address: int, length: int) -> bytes:
    """Read an arbitrary byte range through the AHB-AP."""
    aligned = address & ~0x3
    head = address - aligned
    words = (head + length + 3) // 4
    values = cjtag.mem_read_block(tap, aligned, words)
    raw = b"".join(value.to_bytes(4, "little") for value in values)
    return raw[head:head + length]


def run(port: str, speed: int, fmt: str, timeout_s: float,
        seed: int | None) -> int:
    seed = seed if seed is not None else 0x5EED
    segments = [
        Segment(SEGMENT_A, make_bytes(seed, SEGMENT_A_BYTES)),
        Segment(SEGMENT_B, make_bytes(seed + 1, SEGMENT_B_BYTES)),
    ]
    print(f"image: {sum(segment.length for segment in segments)} bytes in "
          f"{len(segments)} segments (CCFG excluded)")
    for segment in segments:
        print(f"  0x{segment.address:08x}-0x{segment.end - 1:08x} "
              f"{segment.length} bytes  "
              f"{segment.data[:8].hex()}...")

    checks = []

    def check(ok: bool, name: str, detail: str = ""):
        checks.append(ok)
        print(f"{'PASS' if ok else 'FAIL'}  {name:<42} {detail}")

    link = cjtag.PicoLink(port, verbose=False)
    tap = cjtag.TapController(link)
    try:
        print("firmware:", link.info())
        cjtag.cc26x0_route(link, tap, fmt, speed, 1000,
                           reset_first=False, verbose=False)
        cjtag.dap_power_up(tap)

        untouched_before = cjtag.mem_read_block(tap, UNTOUCHED_SECTOR, 4)

        print("erasing/programming sectors 0x1d000 and 0x1e000 ...")
        try:
            outcome = cjtag.flash_write(tap, segments, timeout_s=timeout_s)
        except RuntimeError as exc:
            print(f"FAIL: {exc}")
            print("      target may be halted; inspect and power-cycle "
                  "before normal use")
            return 1

        check(outcome["sectors"] == [0x0001D000, 0x0001E000],
              "only touched sectors were erased",
              " ".join(f"0x{sector:05x}" for sector in outcome["sectors"]))
        check(all(status == 0 for status in outcome["erase_status"].values()),
              "every erase returned success",
              " ".join(f"0x{status:08x}"
                       for status in outcome["erase_status"].values()))
        check(all(status == 0 for status in outcome["program_status"]),
              "every program returned success",
              " ".join(f"0x{status:08x}"
                       for status in outcome["program_status"]))
        check(outcome["program_runs"] >= 2,
              "multi-chunk programming ran",
              f"{outcome['program_runs']} runs")
        check(outcome["verify_match"], "internal read-back matched",
              f"{outcome['bytes']} bytes")

        for segment in segments:
            got = read_bytes(tap, segment.address, segment.length)
            check(got == segment.data,
                  f"independent read-back "
                  f"0x{segment.address:08x}",
                  f"{segment.length} bytes")

        check(cjtag.mem_read_block(tap, UNTOUCHED_SECTOR, 4) ==
              untouched_before,
              "untouched sector 0x1c000 was preserved")
        after_a = SEGMENT_A + SEGMENT_A_BYTES
        check(cjtag.mem_read32(tap, after_a) == 0xFFFFFFFF,
              "rest of erased sector reads 0xff",
              f"0x{after_a:08x}=0x{cjtag.mem_read32(tap, after_a):08x}")

        print()
        print(f"stub time = {outcome['stub_elapsed'] * 1000:.0f} ms "
              f"(erase/program only)")
        print(f"total     = {outcome['elapsed']:.1f} s "
              f"(includes AHB-AP transfers and read-back)")
        print("RESULT:", "PASS" if all(checks) else "FAIL")
        if all(checks):
            print("        CPU left halted; power-cycle the target before "
                  "normal use")
        return 0 if all(checks) else 1
    finally:
        link.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Hardware multi-sector image write/verify test "
                    "(erases 0x1D000 and 0x1E000)")
    parser.add_argument("--port", default="/dev/tty.usbmodem1101",
                        help="Pico USB CDC device (default "
                             "/dev/tty.usbmodem1101)")
    parser.add_argument("--speed", type=int, default=5000,
                        help="TCKC kHz (default 5000)")
    parser.add_argument("--format", choices=["oscan1", "oscan2"],
                        default="oscan1")
    parser.add_argument("--timeout", type=float, default=10.0,
                        help="seconds to wait for each flash stub run "
                             "(default 10)")
    parser.add_argument("--seed", type=int, default=None,
                        help="pattern seed (default 0x5EED)")
    args = parser.parse_args(argv)

    try:
        return run(args.port, args.speed, args.format,
                   max(0.1, args.timeout), args.seed)
    except Exception as exc:  # noqa: BLE001 - report any bring-up failure
        print(f"FAIL: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
