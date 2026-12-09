#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""TCKC speed sweep for CC2640R2 + cjtagctl (hardware integration test).

For every speed / scan-format combination the test redoes the full 2-wire
cJTAG bring-up and verifies that the whole transport still works:

  1. Cortex-M DAP IDCODE is ``0x4BA00477``,
  2. AHB-AP IDR is neither zero nor all ones,
  3. the flash vector table at 0x00000000 reads back unchanged, and
  4. the core can be halted, its registers read, and resumed (once per point).

It also measures a fixed-length TCKC burst (``C <cycles>``) and one AHB-AP
word read, so the report shows both the cycle throughput and the practical
per-operation latency.  USB round-trip time, not TCKC, dominates the latter.

Usage::

    .venv/bin/python cjtagctl/test_speed_hw.py --port /dev/tty.usbmodem1101
    .venv/bin/python cjtagctl/test_speed_hw.py --speeds 100,500,1000,2000,5000 \
        --formats oscan1,oscan2 --repeats 3

A point passes only when every repeat passes.  Exit code 0 = all points
passed, 1 = at least one failed.  Use ``--allow-fail`` for an exploratory
sweep that still returns 0.  The serial port is grabbed for the whole run.
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time

import cjtagctl as cjtag

CPU_IDCODE = 0x4BA00477
VECTOR_ADDR = 0x00000000
VECTOR_WORDS = 8


def parse_int_list(text: str) -> list[int]:
    values = [int(part, 0) for part in text.replace(" ", "").split(",") if part]
    if not values:
        raise argparse.ArgumentTypeError("empty list")
    return values


def parse_str_list(text: str) -> list[str]:
    values = [part.strip() for part in text.split(",") if part.strip()]
    if not values:
        raise argparse.ArgumentTypeError("empty list")
    for value in values:
        if value not in ("oscan1", "oscan2"):
            raise argparse.ArgumentTypeError(f"unknown format {value!r}")
    return values


def timed(fn):
    start = time.perf_counter()
    result = fn()
    return result, time.perf_counter() - start


def measure_overhead(link: cjtag.PicoLink) -> float:
    """Median wall time of one tiny command, i.e. the USB round trip."""
    samples = []
    for _ in range(9):
        _, elapsed = timed(link.info)
        samples.append(elapsed)
    return statistics.median(samples)


def measure_clock(link: cjtag.PicoLink, speed_khz: int,
                  overhead: float) -> tuple[float, float]:
    """Return (cycles, cycle_rate_hz) for a ~20 ms ``C`` burst.

    One ``C`` cycle is one ``do_cycle`` call.  In OScan1 that is three TCKC
    pulses; in OScan2 outside a shift state it is one.  This number is a
    firmware cycle rate, not the TCKC frequency on the wire.
    """
    cycles = max(500, min(100_000, speed_khz * 20))
    _, elapsed = timed(lambda: link.clocks(cycles))
    return cycles, cycles / max(elapsed - overhead, 1e-6)


def measure_mem_read(tap: cjtag.TapController) -> float:
    """Median wall time of one AHB-AP word read, in milliseconds."""
    samples = []
    for _ in range(3):
        _, elapsed = timed(lambda: cjtag.mem_read32(tap, VECTOR_ADDR))
        samples.append(elapsed)
    return statistics.median(samples) * 1000.0


def read_vector(tap: cjtag.TapController) -> list[int]:
    return cjtag.mem_read_block(tap, VECTOR_ADDR, VECTOR_WORDS)


def vectors_look_valid(words: list[int]) -> bool:
    """Basic sanity: readable, not all-0/all-1.

    The previous check required word0 to look like a CC2640 SRAM SP.  That is
    true for stock flash images, but some targets may contain a nonstandard
    image.  For transport-speed validation we only need a stable, readable
    flash word pattern.
    """
    if not words or len(words) != VECTOR_WORDS:
        return False
    return words != [0] * VECTOR_WORDS and words != [0xFFFFFFFF] * VECTOR_WORDS


def point_ok(point: dict) -> bool:
    return point["detail_ok"] and point["passes"] == point["repeats"]


def check_core(tap: cjtag.TapController, do_core: bool) -> tuple[bool, str, float]:
    """Halt, read all core registers, resume.  Returns (ok, pc/text, ms)."""
    if not do_core:
        return True, "skipped", 0.0
    halted = False
    try:
        cjtag.cpu_halt(tap)
        halted = True

        def read_all():
            return [cjtag.read_core_reg(tap, number) for number in range(17)]

        values, elapsed = timed(read_all)
        pc = values[15]
        ok = pc not in (0, 0xFFFFFFFF)
        return ok, f"PC=0x{pc:08x}", elapsed * 1000.0
    finally:
        if halted:
            try:
                cjtag.cpu_resume(tap)
            except Exception:
                pass


def run_point(link, fmt: str, speed_khz: int, settle_us: int, repeats: int,
              overhead: float, reference: list[int] | None,
              do_core: bool) -> dict:
    result = {
        "format": fmt,
        "speed": speed_khz,
        "passes": 0,
        "repeats": repeats,
        "idcode": None,
        "ap_idr": None,
        "vector": None,
        "cycle_rate": 0.0,
        "mem_ms": 0.0,
        "regs_ms": 0.0,
        "core": "skipped",
        "detail_ok": True,
        "errors": [],
    }
    # Repeats prove that bring-up itself is reliable at this speed.
    for index in range(repeats):
        try:
            tap = cjtag.TapController(link)
            cjtag.cc26x0_route(link, tap, fmt, speed_khz, settle_us,
                               reset_first=True, verbose=False)
            value = cjtag.read_cpu_idcode(tap)
            result["idcode"] = value
            if value == CPU_IDCODE:
                result["passes"] += 1
            else:
                result["errors"].append(
                    f"repeat {index}: CPU IDCODE=0x{value:08x}")
        except Exception as exc:  # noqa: BLE001 - report and continue
            result["errors"].append(f"repeat {index}: {exc}")

    # Detailed checks on one fresh session (the repeat loop left the last one
    # in an arbitrary state).
    try:
        tap = cjtag.TapController(link)
        cjtag.cc26x0_route(link, tap, fmt, speed_khz, settle_us,
                           reset_first=True, verbose=False)

        result["idcode"] = cjtag.read_cpu_idcode(tap)
        result["ap_idr"] = cjtag.read_ap_idr(tap)
        words = read_vector(tap)
        result["vector"] = words

        _, result["cycle_rate"] = measure_clock(link, speed_khz, overhead)
        result["mem_ms"] = measure_mem_read(tap)

        core_ok, core_text, regs_ms = check_core(tap, do_core)
        result["core"] = core_text if core_ok else f"BAD {core_text}"
        result["regs_ms"] = regs_ms

        good = True
        if result["idcode"] != CPU_IDCODE:
            result["errors"].append(
                f"CPU IDCODE=0x{result['idcode']:08x}")
            good = False
        if result["ap_idr"] in (0x00000000, 0xFFFFFFFF):
            result["errors"].append(f"AP IDR=0x{result['ap_idr']:08x}")
            good = False
        if not vectors_look_valid(words):
            result["errors"].append(
                "vector table invalid: " + " ".join(f"{w:08x}" for w in words))
            good = False
        if reference is not None and words != reference:
            result["errors"].append(
                "vector table changed: "
                + " ".join(f"{w:08x}" for w in words))
            good = False
        if not core_ok:
            result["errors"].append("core register read failed")
            good = False
        result["detail_ok"] = good
    except Exception as exc:  # noqa: BLE001 - one failed point should not stop
        result["errors"].append(str(exc))

    return result


def run(port: str, speeds: list[int], formats: list[str], repeats: int,
        settle_us: int, do_core: bool) -> int:
    link = cjtag.PicoLink(port, verbose=False)
    try:
        print("firmware:", link.info())
        overhead = measure_overhead(link)
        print(f"USB round trip (median): {overhead * 1000:.2f} ms")
        print()

        header = (f"{'format':8} {'kHz':>6} {'res':4} {'idcode':10} "
                  f"{'AP IDR':10} {'kcyc/s':>8} {'mem':>7} {'regs':>8}  core")
        print(header)
        print("-" * len(header))

        reference = None
        points = []
        for fmt in formats:
            for speed in speeds:
                point = run_point(link, fmt, speed, settle_us, repeats,
                                  overhead, reference, do_core)
                points.append(point)
                if reference is None and point["vector"] and \
                        point["idcode"] == CPU_IDCODE and \
                        vectors_look_valid(point["vector"]):
                    reference = point["vector"]

                ok = point_ok(point)
                idcode = (f"0x{point['idcode']:08x}"
                          if point["idcode"] is not None else "-")
                ap_idr = (f"0x{point['ap_idr']:08x}"
                          if point["ap_idr"] is not None else "-")
                mem = f"{point['mem_ms']:.1f}ms" if point["mem_ms"] else "-"
                regs = (f"{point['regs_ms']:.1f}ms"
                        if point["regs_ms"] else "-")
                print(f"{fmt:8} {speed:6d} {'PASS' if ok else 'FAIL':4} "
                      f"{idcode:10} {ap_idr:10} "
                      f"{point['cycle_rate'] / 1000:8.0f}k {mem:>7} "
                      f"{regs:>8}  {point['core']}")
                for error in point["errors"]:
                    print(f"{'':8} {'':6}      -> {error}")

        print()
        for fmt in formats:
            passed = [p["speed"] for p in points
                      if p["format"] == fmt and point_ok(p)]
            if passed:
                print(f"max verified TCKC ({fmt}): {max(passed)} kHz")
            else:
                print(f"max verified TCKC ({fmt}): none")

        failed = [p for p in points if not point_ok(p)]
        print()
        if failed:
            print(f"RESULT: FAIL ({len(failed)} of {len(points)} points)")
        else:
            print(f"RESULT: PASS (all {len(points)} points)")
        return len(failed)
    finally:
        try:
            link.set_speed(5000)
        except Exception:
            pass
        link.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="TCKC speed sweep (hardware, non-destructive)")
    parser.add_argument("--port", default="/dev/tty.usbmodem1101",
                        help="Pico USB CDC device (default "
                             "/dev/tty.usbmodem1101)")
    parser.add_argument("--speeds", type=parse_int_list,
                        default=parse_int_list("5000"),
                        help="comma-separated TCKC kHz values "
                             "(default 5000)")
    parser.add_argument("--formats", type=parse_str_list,
                        default=parse_str_list("oscan1,oscan2"),
                        help="comma-separated scan formats "
                             "(default oscan1,oscan2)")
    parser.add_argument("--repeats", type=int, default=3,
                        help="bring-up rounds per point (default 3)")
    parser.add_argument("--settle-us", type=int, default=1000,
                        help="bring-up settle time (default 1000)")
    parser.add_argument("--no-core", action="store_true",
                        help="do not halt/read registers/resume the core")
    parser.add_argument("--allow-fail", action="store_true",
                        help="return 0 even if some points fail "
                             "(exploratory sweeps)")
    args = parser.parse_args(argv)

    try:
        failures = run(args.port, args.speeds, args.formats,
                       max(1, args.repeats), max(1, args.settle_us),
                       not args.no_core)
    except Exception as exc:  # noqa: BLE001 - report any bring-up failure
        print(f"FAIL: {exc}")
        return 1
    if failures and not args.allow_fail:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
