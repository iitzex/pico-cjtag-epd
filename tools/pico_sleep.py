#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Arm Pico cjtagctl firmware low-power mode (USB-suspend driven).

This is for the USB-only Mac setup (no GPIO wake line). It does NOT put the
RP2040 into dormant. Instead it arms firmware to enter __wfi() while TinyUSB
reports USB suspend, and wake on USB resume (e.g. host reopens the port).

Caveats:
- macOS may not suspend an idle USB CDC device reliably.
- Power saving is limited (board regulator/flash remain powered).
- For guaranteed 0 mA, unplug USB.

Requires firmware with the `U` command (this repo's updated firmware).
"""

from __future__ import annotations

import argparse
import sys
import time


def _import_serial():
    try:
        import serial  # type: ignore
    except ImportError:  # pragma: no cover
        print("pyserial is required: python3 -m pip install pyserial", file=sys.stderr)
        raise SystemExit(2)
    return serial


def send_cmd(port: str, baud: int, cmd: str, timeout: float = 2.0) -> list[str]:
    serial = _import_serial()
    lines: list[str] = []
    with serial.Serial(port, baud, timeout=0.2) as ser:
        # drain stale banner/bytes
        ser.reset_input_buffer()
        ser.write((cmd + "\n").encode("ascii"))
        ser.flush()
        deadline = time.time() + timeout
        while time.time() < deadline:
            raw = ser.readline()
            if not raw:
                continue
            line = raw.decode("ascii", "replace").strip()
            if not line:
                continue
            lines.append(line)
            if line.startswith("OK") or line.startswith("ERR"):
                break
    return lines


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Pico USB-suspend low-power control")
    p.add_argument("--port", required=True, help="USB CDC device, e.g. /dev/tty.usbmodem1101")
    p.add_argument("--baud", type=int, default=115200)
    p.add_argument("action", choices=["status", "arm", "force", "off"],
                   help="status|arm(=U sleep)|force(=U force, test only)|off")
    args = p.parse_args(argv)

    cmd = {"status": "U", "arm": "U sleep", "force": "U force", "off": "U off"}[args.action]
    try:
        lines = send_cmd(args.port, args.baud, cmd)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not lines:
        print("error: no reply (is port correct / firmware updated?)", file=sys.stderr)
        return 1
    for line in lines:
        print(line)
    ok = any(line.startswith("OK") for line in lines)
    if ok and args.action == "arm":
        print("NOTE: armed. Pico will only enter WFI when macOS USB-suspends the device.")
        print("      Wake by reopening serial port; if macOS never suspends, no big saving.")
        print("      Guaranteed 0 mA: unplug USB.")
    if ok and args.action == "force":
        print("NOTE: force-sleep test mode (does NOT require macOS USB suspend).")
        print("      LED should turn off now (GP25).")
        print("      Wake by reopening serial port / replug USB.")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
