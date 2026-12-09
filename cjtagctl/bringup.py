# SPDX-License-Identifier: MIT
"""TI CC13x0 / CC26x0 two-wire cJTAG bring-up (OpenOCD patch 10276)."""

from __future__ import annotations

from .link import PicoLink
from .tap import CCE, STC1, STFMT, STMC, TapController

FORMAT_OPERAND = {"jscan0": 0, "oscan1": 9, "oscan2": 10}


def cc26x0_bringup(link: PicoLink, tap: TapController, fmt: str = "oscan1",
                   speed_khz: int = 1000, settle_us: int = 1000,
                   reset_first: bool = False, explicit_check: int = 0,
                   verbose: bool = True):
    if fmt not in ("oscan1", "oscan2"):
        raise ValueError("format must be oscan1 or oscan2")

    def note(text: str):
        if verbose:
            print(f"[bringup] {text}")

    link.set_speed(speed_khz)
    note(f"TCKC {speed_khz} kHz")

    if reset_first:
        # Format independent, and puts the target back in JScan0 / TLR.
        note("reset escape (10 edges)")
        link.escape(10)
        tap.state = link.state = "RESET"

    # The target powers up in two-pin JScan0.
    link.set_format("jscan0")
    tap.state = "RESET"
    tap.link.state = "RESET"

    # Settle: hold TMS high for settle_us.  Use whole clocks; the reference
    # sequence makes this time based, not clock based.  One command carries
    # at most CJTAG_MAX_BITS clocks; the 4096-clock cap still gives ~0.8 ms
    # at 5 MHz, far above the 80-100 us floor measured upstream.
    settle_clocks = max(1, settle_us * speed_khz // 1000)
    settle_clocks = min(settle_clocks, 4096)
    note(f"settle {settle_us} us ({settle_clocks} clocks, TMSC=1)")
    link.raw_bits([1] * settle_clocks, endstate="RESET")
    tap.state = "RESET"

    note("TAP.7 control level 2")
    tap.tap7_control_level(2)

    note("STC1 = 1")
    tap.tap7_command(STC1, 1)

    note(f"STFMT = {FORMAT_OPERAND[fmt]}")
    tap.tap7_command(STFMT, FORMAT_OPERAND[fmt])
    if explicit_check:
        tap.check_packet(explicit_check)

    note(f"switch probe to {fmt}")
    link.set_format(fmt)

    note("CCE = 0 (enter command level, write enabled)")
    tap.tap7_command(CCE, 0)
    if explicit_check:
        tap.check_packet(explicit_check)

    note("STMC = 1 (exit command level)")
    tap.tap7_command(STMC, 1)
    if explicit_check:
        tap.check_packet(explicit_check)

    note("done")


__all__ = ["FORMAT_OPERAND", "cc26x0_bringup"]
