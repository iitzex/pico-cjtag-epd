# SPDX-License-Identifier: MIT
"""Command-line interface for the cjtagctl host."""

from __future__ import annotations

import argparse

from .bringup import cc26x0_bringup
from .core import cpu_halt, cpu_resume
from .flash import (
    FLASH_TEST_ADDRESS,
    FLASH_TEST_MAGIC,
    FLASH_TEST_SECTOR_SIZE,
    flash_test,
    flash_write,
)
from .gpio import gpio_pulse, target_prepare
from .image import (
    ImageError,
    erase_sectors,
    load_image,
    merge_segments,
    validate_image,
)
from .link import PicoLink
from .mem import mem_read32
from .route import (
    cc26x0_route,
    dap_power_up,
    read_ap_idr,
    read_cpu_idcode,
)
from .sram import sram_run
from .sram_bin import run_sram_bin
from .tap import TapController


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="cjtagctl host")
    parser.add_argument("--port", required=True, help="USB CDC device, e.g. /dev/tty.usbmodem1101")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--speed", type=int, default=5000, help="TCKC kHz (default 5000)")
    parser.add_argument("--format", choices=["oscan1", "oscan2"], default="oscan1")
    parser.add_argument("--settle-us", type=int, default=1000)
    parser.add_argument("--idcode", action="store_true", help="bring up and read the JRC IDCODE")
    parser.add_argument("--expect-id", type=lambda x: int(x, 0),
                        help="fail unless the IDCODE matches (version nibble ignored)")
    parser.add_argument("--repeat", type=int, default=1, help="number of bring-up/IDCODE rounds")
    parser.add_argument("--no-bringup", action="store_true", help="skip the TAP.7 bring-up")
    parser.add_argument("--reset-first", action="store_true",
                        help="send a reset escape before the bring-up")
    parser.add_argument("--explicit-check", type=int, default=0, metavar="SIZE",
                        help="send an extra check packet of SIZE bits after each "
                             "command (diagnostic only; breaks OScan1 on silicon)")
    parser.add_argument("--escape", type=int, metavar="EDGES", help="send an escape sequence and exit")
    parser.add_argument("--raw-dr", type=int, metavar="BITS", help="read a DR scan after bring-up")
    parser.add_argument("--ir", type=lambda x: int(x, 0), help="IR value to load before --raw-dr")
    parser.add_argument("--ir-bits", type=int, default=6)
    parser.add_argument("--route", action="store_true",
                        help="bring up, then connect ICEPick-C and route the CPU TAP")
    parser.add_argument("--tap-port", type=int, default=0,
                        help="ICEPick TAP port for --route/--cpu-id (0..31, default 0)")
    parser.add_argument("--cpu-id", action="store_true",
                        help="route and read the Cortex-M DAP IDCODE")
    parser.add_argument("--dp-status", action="store_true",
                        help="route, request DP power and print CTRL/STAT")
    parser.add_argument("--ap-id", action="store_true",
                        help="route, power up and read the AP IDR")
    parser.add_argument("--peek", type=lambda x: int(x, 0), metavar="ADDR",
                        help="route, power up and read a 32-bit word via the AHB-AP")
    parser.add_argument("--sram-run", action="store_true",
                        help="load a Thumb test program into SRAM, run it, "
                             "verify the result and restore the target")
    parser.add_argument("--sram-timeout", type=float, default=5.0,
                        help="seconds to wait for the SRAM program (default 5)")
    parser.add_argument("--sram-bin", metavar="BIN",
                        help="load a raw .bin into SRAM and start CPU (no restore)")
    parser.add_argument("--sram-base", type=lambda x: int(x, 0),
                        default=0x20000000,
                        help="SRAM load/base address for --sram-bin (default 0x20000000)")
    parser.add_argument("--sram-stack-top", type=lambda x: int(x, 0),
                        default=0x20005000,
                        help="initial SP for --sram-bin (default 0x20005000)")
    parser.add_argument("--flash-test", action="store_true",
                        help="erase one non-CCFG flash sector, program a test pattern, "
                             "verify it, and leave the CPU halted")
    parser.add_argument("--flash-write", metavar="IMAGE",
                        help="erase the sectors touched by a .bin/.hex image, "
                             "program it, read it back and leave the CPU halted")
    parser.add_argument("--flash-base", type=lambda x: int(x, 0), default=0,
                        help="load address for a raw .bin image (default 0)")
    parser.add_argument("--flash-allow-ccfg", action="store_true",
                        help="allow writing the last sector (contains CCFG); "
                             "dangerous, off by default")
    parser.add_argument("--flash-timeout", type=float, default=10.0,
                        help="seconds to wait for each flash stub run (default 10)")
    parser.add_argument("--reset", action="store_true",
                        help="issue CPU SYSRESETREQ (useful after --flash-write)")
    parser.add_argument("--gpio-pulse", type=int, metavar="DIO",
                        help="route, halt CPU, pulse DIO as GPIO output, then resume")
    parser.add_argument("--pulse-count", type=int, default=5,
                        help="number of GPIO pulses for --gpio-pulse (default 5)")
    parser.add_argument("--pulse-period-ms", type=float, default=200.0,
                        help="GPIO pulse period in ms (default 200)")
    parser.add_argument("--monitor", action="store_true", help="print firmware info and exit")
    parser.add_argument("--protocol", choices=["auto", "text"], default="auto",
                        help="bulk transfer encoding (default auto: binary when "
                             "the firmware advertises bin=1)")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    image = None
    image_bytes = 0
    if args.flash_write is not None:
        try:
            image = merge_segments(
                load_image(args.flash_write, base=args.flash_base))
            # Validate the CCFG policy and flash bounds before touching hardware.
            image_bytes = validate_image(
                image, allow_ccfg=args.flash_allow_ccfg)
        except (ImageError, OSError) as exc:
            print(f"image error: {exc}")
            return 1

    link = PicoLink(args.port, args.baud, verbose=args.verbose,
                    allow_binary=args.protocol != "text")
    tap = TapController(link)

    try:
        print("firmware:", link.info())

        if args.monitor:
            return 0

        if args.escape is not None:
            link.escape(args.escape)
            print(f"escape {args.escape} edges sent; state={link.state}")
            return 0

        route_actions = (args.route or args.cpu_id or args.dp_status or
                         args.ap_id or args.peek is not None or
                         args.gpio_pulse is not None or args.sram_run or
                         args.sram_bin is not None or
                         args.flash_test or args.flash_write is not None or
                         args.reset)

        if not args.no_bringup:
            if route_actions:
                cc26x0_route(link, tap, args.format, args.speed, args.settle_us,
                             reset_first=args.reset_first, port=args.tap_port,
                             verbose=args.verbose)
            else:
                cc26x0_bringup(link, tap, args.format, args.speed, args.settle_us,
                               reset_first=args.reset_first,
                               explicit_check=args.explicit_check)
        else:
            link.set_speed(args.speed)

        if args.route and not (args.cpu_id or args.dp_status or args.ap_id or
                               args.peek is not None or
                               args.gpio_pulse is not None or args.sram_run):
            print("route: CPU TAP is in the scan chain")
            return 0

        if args.peek is not None:
            dap_power_up(tap)
            value = mem_read32(tap, args.peek)
            print(f"MEM[0x{args.peek:08x}] = 0x{value:08x}")
            return 0

        if args.gpio_pulse is not None:
            dap_power_up(tap)
            target_prepare(tap)
            state = cpu_halt(tap)
            print(f"CPU halted (DHCSR=0x{state:08x})")
            try:
                dout, din_high, din_low = gpio_pulse(
                    tap, args.gpio_pulse,
                    count=max(1, args.pulse_count),
                    period_s=max(0.0, args.pulse_period_ms) / 1000.0)
            finally:
                cpu_resume(tap)
            mask = 1 << args.gpio_pulse
            print(f"DIO{args.gpio_pulse} pulsed {max(1, args.pulse_count)}x; "
                  f"DOUT=0x{dout:08x} DIN(high)=0x{din_high:08x} "
                  f"DIN(low)=0x{din_low:08x}")
            if din_high & mask and not (din_low & mask):
                print(f"             DIO{args.gpio_pulse} pad follows the output")
            return 0

        if args.sram_run:
            outcome = sram_run(tap, timeout_s=max(0.1, args.sram_timeout))
            if not outcome["ran"]:
                print(f"SRAM program did not finish within "
                      f"{args.sram_timeout:g}s (FLAG=0x{outcome['flag']:08x})")
                print("             target state was restored")
                return 1
            ok = outcome["result"] == outcome["expected"]
            print(f"SRAM program ran in {outcome['elapsed'] * 1000:.0f} ms "
                  f"(FLAG=0x{outcome['flag']:08x})")
            print(f"             RESULT=0x{outcome['result']:08x} "
                  f"(expected 0x{outcome['expected']:08x}) "
                  f"{'OK' if ok else 'MISMATCH'}")
            print("             DIO6 toggled 10x from the loaded program")
            print("             target state restored (SRAM / GPIO / core regs)")
            return 0 if ok else 1

        if args.sram_bin is not None:
            try:
                data = open(args.sram_bin, "rb").read()
            except OSError as exc:
                print(f"sram-bin read error: {exc}")
                return 1
            try:
                outcome = run_sram_bin(tap, data, base=args.sram_base,
                                       stack_top=args.sram_stack_top)
            except (RuntimeError, ValueError) as exc:
                print(f"SRAM bin load failed: {exc}")
                print("             inspect target; it may be halted")
                return 1
            print(f"SRAM bin loaded: {args.sram_bin}")
            print(f"             base=0x{outcome['base']:08x} "
                  f"bytes={outcome['bytes']} words={outcome['words']}")
            print(f"             SP=0x{outcome['stack_top']:08x} "
                  f"PC=0x{outcome['pc']:08x} (Thumb)")
            print("             CPU running (not restored); power-cycle to recover")
            return 0

        if args.flash_test:
            print(f"WARNING: erasing flash sector at "
                  f"0x{FLASH_TEST_ADDRESS:08x} "
                  f"(size 0x{FLASH_TEST_SECTOR_SIZE:x}); CCFG sector is excluded")
            try:
                outcome = flash_test(
                    tap, timeout_s=max(0.1, args.flash_timeout))
            except RuntimeError as exc:
                print(f"Flash test failed: {exc}")
                print("             inspect target; it may be halted")
                return 1
            ok = (
                outcome["flag"] == FLASH_TEST_MAGIC
                and outcome["erase_status"] == 0
                and outcome["program_status"] == 0
                and outcome["flash_match"]
            )
            print(f"Flash test at 0x{outcome['address']:08x} "
                  f"finished in {outcome['elapsed'] * 1000:.0f} ms")
            print(f"             erase status=0x{outcome['erase_status']:08x} "
                  f"program status=0x{outcome['program_status']:08x}")
            print(f"             readback={'MATCH' if outcome['flash_match'] else 'MISMATCH'}")
            timings = outcome.get("timings")
            if timings:
                print("             time split (s): "
                      f"cpu_state={timings['cpu_state']:.3f} "
                      f"staging={timings['staging']:.3f} "
                      f"program_stub={timings['program_stub']:.3f} "
                      f"verify={timings['verify']:.3f} "
                      f"total={timings['total']:.3f}")
            print("             CPU left halted; power-cycle target before normal use")
            return 0 if ok else 1

        if args.flash_write is not None:
            assert image is not None
            print(f"image: {args.flash_write} "
                  f"({image_bytes} bytes, {len(image)} segment(s))")
            for segment in image:
                print(f"       0x{segment.address:08x}-"
                      f"0x{segment.end - 1:08x} "
                      f"({segment.length} bytes)")
            sectors = erase_sectors(image)
            print("erase sectors: " +
                  " ".join(f"0x{sector:05x}" for sector in sectors))
            if args.flash_allow_ccfg:
                print("WARNING: --flash-allow-ccfg is set; the last sector "
                      "contains the CCFG")
            print("WARNING: each touched sector is erased in full and the CPU "
                  "is left halted")
            try:
                outcome = flash_write(
                    tap, image, allow_ccfg=args.flash_allow_ccfg,
                    timeout_s=max(0.1, args.flash_timeout))
            except RuntimeError as exc:
                print(f"Flash write failed: {exc}")
                print("             inspect target; it may be halted")
                return 1

            statuses = outcome["erase_status"]
            ok = (
                outcome["verify_match"]
                and all(status == 0 for status in statuses.values())
                and all(status == 0 for status in outcome["program_status"])
            )
            print(f"wrote {outcome['bytes']} bytes in "
                  f"{outcome['program_runs']} program run(s)")
            print("             erase status: " +
                  " ".join(f"0x{sector:05x}=0x{status:08x}"
                           for sector, status in statuses.items()))
            print("             program status: " +
                  (" ".join(f"0x{status:08x}"
                            for status in outcome["program_status"])
                   or "none"))
            print(f"             stub time={outcome['stub_elapsed'] * 1000:.0f} ms "
                  f"total={outcome['elapsed']:.1f} s")
            timings = outcome.get("timings")
            if timings:
                print("             time split (s): "
                      f"erase={timings['erase']:.3f} "
                      f"staging={timings['staging']:.3f} "
                      f"program_stub={timings['program_stub']:.3f} "
                      f"verify={timings['verify']:.3f} "
                      f"cpu_state={timings['cpu_state']:.3f} "
                      f"total={timings['total']:.3f}")
            print(f"             readback="
                  f"{'MATCH' if outcome['verify_match'] else 'MISMATCH'}")
            for address, want, got in outcome["mismatches"]:
                print(f"             first mismatch 0x{address:08x}: "
                      f"wrote 0x{want:02x} read 0x{got:02x}")
            if args.reset:
                from .core import cpu_reset
                cpu_reset(tap)
                print("             SYSRESETREQ issued (target resetting)")
            else:
                print("             CPU left halted; power-cycle target before normal use")
            return 0 if ok else 1

        if args.reset and args.flash_write is None and not args.flash_test:
            from .core import cpu_reset
            cpu_reset(tap)
            print("SYSRESETREQ issued (target resetting)")
            return 0

        if args.cpu_id:
            value = read_cpu_idcode(tap)
            print(f"CPU IDCODE = 0x{value:08x}")
            if value == 0x4BA00477:
                print("             Cortex-M DAP (expected)")
            elif value in (0x00000000, 0xFFFFFFFF):
                print("             no CPU TAP response")
                return 1
            return 0

        if args.dp_status:
            ctrl = dap_power_up(tap)
            print(f"DP CTRL/STAT = 0x{ctrl:08x}")
            print(f"             CSYSPWRUPACK={(ctrl >> 31) & 1} "
                  f"CDBGPWRUPACK={(ctrl >> 29) & 1}")
            return 0 if (ctrl & (1 << 31)) and (ctrl & (1 << 29)) else 1

        if args.ap_id:
            idr = read_ap_idr(tap)
            print(f"AP IDR = 0x{idr:08x}")
            return 0 if idr not in (0x00000000, 0xFFFFFFFF) else 1

        if args.ir is not None:
            tap.irscan(args.ir, args.ir_bits)

        if args.raw_dr:
            value = tap.drscan(0, args.raw_dr)
            print(f"DR[{args.raw_dr}] = 0x{value:0{(args.raw_dr + 3) // 4}x}")
            return 0

        if args.idcode:
            status = 0
            for round_index in range(max(1, args.repeat)):
                if round_index:
                    cc26x0_bringup(link, tap, args.format, args.speed,
                                   args.settle_us, reset_first=True,
                                   explicit_check=args.explicit_check,
                                   verbose=False)
                # After a TAP reset the IR defaults to IDCODE, so a plain DR
                # scan is enough.  Read it twice to see whether it is stable.
                for attempt in range(2):
                    value = tap.drscan(0, 32)
                    print(f"IDCODE[{round_index}.{attempt}] = 0x{value:08x}")
                    if value in (0x00000000, 0xFFFFFFFF):
                        print("           no response (all zeros/ones)")
                        status = 1
                        continue
                    part = (value >> 12) & 0xFFFF
                    mfg = (value >> 1) & 0x7FF
                    version = value >> 28
                    print(f"           version=0x{version:x} part=0x{part:04x} "
                          f"mfg=0x{mfg:03x}")
                    if args.expect_id is not None:
                        want = args.expect_id & 0x0FFFFFFF
                        got = value & 0x0FFFFFFF
                        if want != got:
                            print(f"           MISMATCH: expected 0x{args.expect_id:08x}")
                            status = 1
            return status

        print("ready; state =", link.state)
        return 0
    finally:
        link.close()


__all__ = ["main"]
