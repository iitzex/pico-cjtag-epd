#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Put a CC2640R2L into standby (Cortex-M SLEEPDEEP + WFI) via cJTAG.

This is a minimal host-side tool for the "upload new Spotify album image, then
sleep" workflow. It preserves Flash firmware, but it TAKES OVER the running CPU
and overwrites a small SRAM stub at --stub-addr (default 0x20000000).

Flow:
  route -> dap_power_up -> target_prepare -> halt CPU -> write SRAM stub ->
  set SP/PC -> resume -> stub executes SLEEPDEEP+WFI loop.

After the stub runs the debug session may disconnect; reconnect with cjtagctl
(e.g. --sram-bin) when you want to upload the next image.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cjtagctl as cjtag  # noqa: E402

SCR_ADDR = 0xE000ED10  # System Control Register
SCR_SLEEPDEEP = 1 << 2
SRAM_DEFAULT_BASE = 0x20000000
SRAM_DEFAULT_TOP = 0x20005000


def _build_stub_words(scr_addr: int = SCR_ADDR) -> list[int]:
    """Thumb stub words (little-endian memory image).

    Assembly (base + offset):
      00: 4804        ldr r0, [pc, #16]   ; =scr_addr
      02: 2104        movs r1, #4          ; SLEEPDEEP
      04: 6001        str r1, [r0, #0]
      06: f3bf 8f4f   dsb sy
      0a: f3bf 8f6f   isb sy
      0e: b672        cpsid i
      10: bf30        wfi
      12: e7fd        b.n 0x10
      14: <scr_addr literal>
    """
    # Each value is the 32-bit word as written by mem_write32 (LE memory).
    return [
        0x21044804,  # 00/02
        0xF3BF6001,  # 04/06
        0xF3BF8F4F,  # 08/0a
        0xB6728F6F,  # 0c/0e
        0xE7FDBF30,  # 10/12
        scr_addr & 0xFFFFFFFF,
    ]


def _stub_bytes(words: list[int]) -> bytes:
    return b"".join(w.to_bytes(4, "little") for w in words)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="CC2640R2L: enter standby via cJTAG SRAM stub (preserves flash)")
    parser.add_argument("--port", required=True,
                        help="USB CDC device, e.g. /dev/tty.usbmodem1101")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--speed", type=int, default=5000,
                        help="TCKC kHz (default 5000)")
    parser.add_argument("--format", choices=["oscan1", "oscan2"], default="oscan1")
    parser.add_argument("--settle-us", type=int, default=1000)
    parser.add_argument("--reset-first", action="store_true",
                        help="send reset escape before bring-up")
    parser.add_argument("--stub-addr", type=lambda x: int(x, 0),
                        default=SRAM_DEFAULT_BASE,
                        help="SRAM address for standby stub (default 0x20000000)")
    parser.add_argument("--stack-top", type=lambda x: int(x, 0),
                        default=SRAM_DEFAULT_TOP,
                        help="initial SP for stub (default 0x20005000)")
    parser.add_argument("--no-resume", action="store_true",
                        help="load stub but do not resume CPU (debug)")
    parser.add_argument("-v", "--verbose", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.stub_addr & 3:
        print("error: --stub-addr must be word-aligned", file=sys.stderr)
        return 2
    if args.stack_top & 3:
        print("error: --stack-top must be word-aligned", file=sys.stderr)
        return 2

    stub_words = _build_stub_words(SCR_ADDR)
    stub_bytes = _stub_bytes(stub_words)

    link = cjtag.PicoLink(args.port, args.baud, verbose=args.verbose)
    tap = cjtag.TapController(link)
    try:
        print("firmware:", link.info())
        cjtag.cc26x0_route(link, tap, args.format, args.speed, args.settle_us,
                           reset_first=args.reset_first, verbose=args.verbose)
        print("route: CPU TAP is in the scan chain")

        cjtag.dap_power_up(tap)
        # Clear sticky AP errors from a previous failed access, but do NOT
        # force PRCM power domains on (target_prepare does that) because that
        # can prevent CC26xx standby entry.
        cjtag.dap_clear_sticky(tap)
        state = cjtag.cpu_halt(tap)
        print(f"CPU halted (DHCSR=0x{state:08x})")

        for i, word in enumerate(stub_words):
            cjtag.mem_write32(tap, args.stub_addr + i * 4, word)
        # Read back to confirm write path.
        rb = [cjtag.mem_read32(tap, args.stub_addr + i * 4) for i in range(len(stub_words))]
        if rb != stub_words:
            for i, (want, got) in enumerate(zip(stub_words, rb)):
                if want != got:
                    print(f"verify mismatch at 0x{args.stub_addr + i * 4:08x}: "
                          f"wrote 0x{want:08x} read 0x{got:08x}", file=sys.stderr)
            return 1

        pc = (args.stub_addr | 1) & 0xFFFFFFFF  # Thumb bit
        cjtag.write_core_reg(tap, cjtag.CORE_REG_SP, args.stack_top & 0xFFFFFFFF)
        cjtag.write_core_reg(tap, cjtag.CORE_REG_PC, pc)
        cjtag.write_core_reg(tap, 16, 0x01000000)  # xPSR.T
        print(f"stub loaded: addr=0x{args.stub_addr:08x} bytes={len(stub_bytes)}")
        print(f"             SP=0x{args.stack_top:08x} PC=0x{pc:08x} (Thumb)")
        print("             action=SCR.SLEEPDEEP|=1 ; DSB ; ISB ; CPSID I ; WFI loop")

        if args.no_resume:
            print("CPU left halted (--no-resume); stub not executed")
            return 0

        cjtag.cpu_resume(tap)
        print("CPU resumed: standby stub running")
        print("NOTE: Flash firmware preserved. SRAM overwritten at stub address only.")
        print("      Debug session may drop after standby; reconnect with cJTAG to upload next image.")
        return 0
    finally:
        link.close()


if __name__ == "__main__":
    raise SystemExit(main())
