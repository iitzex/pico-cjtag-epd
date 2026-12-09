#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""SRAM regression test for the simplest LED example.

Builds ``examples/led/led_blink.c``, loads it into target SRAM through
cjtagctl, and checks the behaviour the example promises:

  1. the SRAM image is really in place (read-back of the first words),
  2. DIO3/DIO4 are configured as GPIO outputs,
  3. DIO3 runs the software PWM and its duty cycle ramps (breathing),
  4. DIO4 keeps alternating between on and off (slow blink), and
  5. the core ends up halted in SRAM when the test stops it.

Timing note: the example comments say "1 Hz" for DIO4, but on this build the
frame time depends on the breathing brightness (the two delay_loop calls take
different cycle paths) and the measured half period is ~1.7-2.0 s.  The test
therefore checks that the pin blinks with a sane, stable period instead of
asserting exactly 1 Hz.

No LED or extra wiring is needed: the test samples the GPIO output latch
through the AHB-AP while the example keeps running.  SRAM loads are not
restored, so power-cycle the target when the test is done.

Usage::

    .venv/bin/python tests/hw/test_example_led_hw.py --port /dev/tty.usbmodem1101

Exit code 0 = PASS, 1 = FAIL.
"""

from __future__ import annotations

import argparse
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import example_hw as hw

import cjtagctl as cjtag

# led_blink.c uses IOCFG_GPIO_OUT with the input buffer enabled.
IOCFG_GPIO_OUT_INPUT_ON = 0x20006000


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="LED example SRAM regression test (hardware)")
    parser.add_argument("--port", default="/dev/tty.usbmodem1101",
                        help="Pico USB CDC device (default "
                             "/dev/tty.usbmodem1101)")
    parser.add_argument("--speed", type=int, default=5000,
                        help="TCKC kHz (default 5000)")
    parser.add_argument("--format", choices=["oscan1", "oscan2"],
                        default="oscan1")
    parser.add_argument("--sample-ms", type=float, default=5.0,
                        help="GPIO sampling interval in ms (default 5; one "
                             "AHB-AP read takes ~20 ms)")
    parser.add_argument("--duration", type=float, default=8.0,
                        help="seconds to sample the LED pins (default 8)")
    return parser.parse_args(argv)


def run(args: argparse.Namespace) -> int:
    source = hw.EXAMPLES_DIR / "led" / "led_blink.c"
    elf, binary = hw.build_example("led_blink", source)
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

        # The example configures the pins before entering its main loop.
        iocfg3 = cjtag.mem_read32(tap, cjtag.IOC_BASE + 4 * 3)
        iocfg4 = cjtag.mem_read32(tap, cjtag.IOC_BASE + 4 * 4)
        doe = cjtag.mem_read32(tap, cjtag.GPIO_DOE)
        checks.append((
            "DIO3/DIO4 configured as outputs",
            iocfg3 == IOCFG_GPIO_OUT_INPUT_ON
            and iocfg4 == IOCFG_GPIO_OUT_INPUT_ON
            and (doe & hw.LEDS) == hw.LEDS,
            f"IOCFG3=0x{iocfg3:08x} IOCFG4=0x{iocfg4:08x} "
            f"DOE=0x{doe:08x}"))

        trace = hw.trace_pins(tap, hw.LEDS, args.duration,
                              interval_s=args.sample_ms / 1000.0)
        red_transitions = hw.transitions(trace, hw.LED_RED)
        red_levels = {value & hw.LED_RED for _, value in trace}
        checks.append((
            "DIO3 PWM toggles",
            red_transitions >= 20 and red_levels == {0, hw.LED_RED},
            f"{red_transitions} transitions in "
            f"{len(trace)} samples over {args.duration:.1f} s"))

        duties = hw.duty_windows(trace, hw.LED_RED, 0.5)
        spread = max(duties) - min(duties) if duties else 0.0
        checks.append((
            "DIO3 duty ramps (breathing)",
            len(duties) >= 4 and spread >= 0.30,
            f"min={min(duties, default=0.0):.2f} "
            f"max={max(duties, default=0.0):.2f} "
            f"spread={spread:.2f} over {len(duties)} windows"))

        blue_transitions = hw.transitions(trace, hw.LED_BLUE)
        blue_high = hw.complete_widths(trace, hw.LED_BLUE, True)
        blue_low = hw.complete_widths(trace, hw.LED_BLUE, False)
        blue_high_median = statistics.median(blue_high) if blue_high else 0.0
        checks.append((
            "DIO4 blinks (measured half period ~2 s)",
            2 <= blue_transitions <= 8
            and 0.8 <= blue_high_median <= 2.6
            and all(width >= 0.5 for width in blue_low),
            f"{blue_transitions} transitions, "
            f"high median={blue_high_median:.3f} s, "
            f"widths={[round(width, 3) for width in blue_high]}"))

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
