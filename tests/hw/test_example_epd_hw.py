#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""SRAM regression test for the e-paper examples.

Builds ``examples/epaper/epd29_white.c`` (or the ``--example`` source), loads it
into target SRAM through cjtagctl, and checks the parts that can be verified
without a camera:

  1. the SRAM image is really in place (read-back of the first words),
  2. DIO5-DIO10 are configured for the SSD1675 panel interface
     (MOSI/SCLK/CS/DC/RST outputs, BUSY input),
  3. the example walks through init/fill/update/sleep and reaches its final
     heartbeat loop (DIO3+DIO4 on for ~300 ms / off for ~700 ms), and
  4. the core ends up halted in SRAM when the test stops it.

The BUSY wait has internal timeouts, so this test also completes when no
panel is attached (the heartbeat then starts after the timeout paths).  It
cannot tell whether the panel actually shows a white image; that still needs
a visual check.  SRAM loads are not restored, so power-cycle the target when
the test is done.

Usage::

    .venv/bin/python tests/hw/test_example_epd_hw.py --port /dev/tty.usbmodem1101

Exit code 0 = PASS, 1 = FAIL.
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import example_hw as hw

import cjtagctl as cjtag

EPD_OUTPUT_PINS = (5, 6, 7, 8, 9)   # MOSI, SCLK, CS, DC, RST
EPD_BUSY_PIN = 10

IOCFG_GPIO_OUT = 0x00006000          # IOMODE=GPIO (input buffer off)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="E-paper white example SRAM regression test (hardware)")
    parser.add_argument("--port", default="/dev/tty.usbmodem1101",
                        help="Pico USB CDC device (default "
                             "/dev/tty.usbmodem1101)")
    parser.add_argument("--example", default="epd29_white",
                        help="example stem under examples/epaper (default "
                             "epd29_white)")
    parser.add_argument("--speed", type=int, default=5000,
                        help="TCKC kHz (default 5000)")
    parser.add_argument("--format", choices=["oscan1", "oscan2"],
                        default="oscan1")
    parser.add_argument("--wait", type=float, default=60.0,
                        help="seconds to wait for the final heartbeat loop "
                             "(default 60; no-panel BUSY timeouts take ~30 s)")
    parser.add_argument("--sample-ms", type=float, default=10.0,
                        help="sampling interval while waiting in ms "
                             "(default 10)")
    parser.add_argument("--duration", type=float, default=4.5,
                        help="seconds to measure the heartbeat (default 4.5; "
                             "one on+off cycle is ~1.9 s here)")
    return parser.parse_args(argv)


def final_loop_seen(samples: list[tuple[float, int]]) -> bool:
    """True once the tail shows repeated all-LED-on / all-LED-off runs.

    ``epd29_white.c`` ends with ``led_set(true, true); ...; led_set(false,
    false);`` so both DIO3 and DIO4 switch together.  Earlier phases drive the
    LEDs alternately (alive blink) or one at a time (init/fill), which this
    predicate rejects.
    """
    if not samples or samples[-1][0] - samples[0][0] < 4.2:
        return False
    cutoff = samples[-1][0] - 4.0
    tail = [(when, value) for when, value in samples if when >= cutoff]
    if any((value & hw.LEDS) not in (0, hw.LEDS) for _, value in tail):
        return False
    led_runs = hw.runs(tail, hw.LEDS)
    complete_on = [run for index, run in enumerate(led_runs)
                   if run[0] and 0 < index < len(led_runs) - 1]
    return len(complete_on) >= 2


def epd_pins_configured(tap) -> tuple[bool, str]:
    iocfg = {pin: cjtag.mem_read32(tap, cjtag.IOC_BASE + 4 * pin)
             for pin in EPD_OUTPUT_PINS + (EPD_BUSY_PIN,)}
    doe = cjtag.mem_read32(tap, cjtag.GPIO_DOE)
    # IO_MODE=GPIO is 0x6000; readback may also carry drive-strength bits.
    outputs_ok = all((iocfg[pin] & 0x7000) == IOCFG_GPIO_OUT
                     for pin in EPD_OUTPUT_PINS)
    busy_ok = (iocfg[EPD_BUSY_PIN] & 0x7000) == IOCFG_GPIO_OUT \
        and bool(iocfg[EPD_BUSY_PIN] & (1 << 29))
    mask_out = sum(1 << pin for pin in EPD_OUTPUT_PINS)
    doe_ok = (doe & mask_out) == mask_out and not (doe & (1 << EPD_BUSY_PIN))
    detail = (f"MOSI-SCLK-CS-DC-RST="
              f"{'/'.join(f'0x{iocfg[pin]:08x}' for pin in EPD_OUTPUT_PINS)}, "
              f"BUSY=0x{iocfg[EPD_BUSY_PIN]:08x}, DOE=0x{doe:08x}")
    return outputs_ok and busy_ok and doe_ok, detail


def run(args: argparse.Namespace) -> int:
    stem = args.example
    source = hw.EXAMPLES_DIR / "epaper" / f"{stem}.c"
    elf, binary = hw.build_example(stem, source)
    print(f"built:  {elf.relative_to(hw.REPO_DIR)}")
    print(f"binary: {binary.relative_to(hw.REPO_DIR)} "
          f"({binary.stat().st_size} bytes)")

    checks: list[tuple[str, bool, str]] = []
    link, tap = hw.open_target(args.port, args.speed, args.format)
    try:
        outcome = hw.load_sram(tap, binary)
        checks.append((
            "SRAM image read-back matches",
            bool(outcome["load_readback_match"]),
            f"{outcome['load_readback_words']} words @ "
            f"0x{outcome['base']:08x}"))

        pins_ok, pins_detail = epd_pins_configured(tap)
        # The SRAM image starts running as soon as it is resumed, so the first
        # read can land before the example has finished epd_pins_init().
        # Poll briefly instead of asserting on that one-shot sample.
        if not pins_ok:
            deadline = time.monotonic() + 3.0
            while not pins_ok and time.monotonic() < deadline:
                time.sleep(0.05)
                pins_ok, pins_detail = epd_pins_configured(tap)
        checks.append(("SSD1675 panel pins configured", pins_ok, pins_detail))

        print(f"waiting up to {args.wait:.0f} s for the heartbeat loop "
              f"(no-panel BUSY timeouts are expected) ...")
        waiting = hw.trace_pins(
            tap, hw.LEDS, args.wait,
            interval_s=args.sample_ms / 1000.0, stop=final_loop_seen)
        reached = final_loop_seen(waiting)
        checks.append((
            "reached the final heartbeat loop",
            reached,
            f"{waiting[-1][0] - waiting[0][0]:.1f} s of samples"
            if waiting else "no samples"))

        heartbeat = hw.trace_pins(
            tap, hw.LEDS, args.duration,
            interval_s=args.sample_ms / 1000.0) if reached else []
        together = bool(heartbeat) and all(
            bool(value & hw.LED_RED) == bool(value & hw.LED_BLUE)
            for _, value in heartbeat)
        both_on = any((value & hw.LEDS) == hw.LEDS
                      for _, value in heartbeat)
        high = hw.complete_widths(heartbeat, hw.LED_RED, True)
        low = hw.complete_widths(heartbeat, hw.LED_RED, False)
        high_median = statistics.median(high) if high else 0.0
        low_median = statistics.median(low) if low else 0.0
        ratio = low_median / high_median if high_median else 0.0
        checks.append((
            "DIO3/DIO4 heartbeat together",
            reached and together and both_on,
            "both LEDs share the same on/off level"
            if together and both_on else
            f"together={together} both_on={both_on}"))
        checks.append((
            "heartbeat on-time matches delay_ms(300)",
            len(high) >= 1 and 0.20 <= high_median <= 1.20,
            f"median={high_median:.3f} s "
            f"widths={[round(width, 3) for width in high]}"))
        checks.append((
            "heartbeat off-time matches delay_ms(700)",
            len(low) >= 1 and 0.60 <= low_median <= 3.00,
            f"median={low_median:.3f} s "
            f"widths={[round(width, 3) for width in low]}"))
        checks.append((
            "heartbeat off/on ratio is ~700/300",
            1.5 <= ratio <= 4.0,
            f"ratio={ratio:.2f}"))

        halted = hw.halt_and_check(tap)
        checks.append((
            "core halted inside the SRAM image",
            halted["halted"] and halted["pc_in_sram"]
            and halted["sp_in_sram"],
            f"DHCSR=0x{halted['dhcsr']:08x} PC=0x{halted['pc']:08x} "
            f"SP=0x{halted['sp']:08x}"))
    finally:
        link.close()

    print()
    width = max(len(name) for name, _, _ in checks)
    failed = 0
    for name, ok, detail in checks:
        failed += 0 if ok else 1
        print(f"{'PASS' if ok else 'FAIL'}  {name:<{width}}  {detail}")
    print()
    print(f"RESULT: {'PASS' if not failed else f'FAIL ({failed} of {len(checks)})'}")
    if not failed:
        print("        CPU left halted; power-cycle the target before normal use")
        print("        panel output still needs a visual white-screen check")
    return 0 if not failed else 1


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        return run(args)
    except Exception as exc:  # noqa: BLE001 - report any bring-up failure
        print(f"FAIL: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
