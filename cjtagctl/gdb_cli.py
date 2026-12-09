# SPDX-License-Identifier: MIT
"""Command-line interface for the GDB RSP server."""

from __future__ import annotations

import argparse
import signal

from .gdb_session import RspServer
from .gdb_target import Target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="GDB RSP server for cjtagctl / CC2640R2L")
    parser.add_argument("--port", required=True,
                        help="Pico USB CDC device, e.g. /dev/tty.usbmodem1101")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--speed", type=int, default=5000,
                        help="TCKC kHz (default 5000)")
    parser.add_argument("--format", choices=["oscan1", "oscan2"],
                        default="oscan1")
    parser.add_argument("--settle-us", type=int, default=1000)
    parser.add_argument("--tap-port", type=int, default=0,
                        help="ICEPick TAP port for the Cortex-M debug TAP")
    parser.add_argument("--reset-first", action="store_true",
                        help="reset the target before the initial bring-up")
    parser.add_argument("--host", default="127.0.0.1",
                        help="GDB server listen address (default 127.0.0.1)")
    parser.add_argument("--gdb-port", type=int, default=3333)
    parser.add_argument("--once", action="store_true",
                        help="exit after the first GDB session disconnects")
    parser.add_argument("--no-verify-writes", action="store_true",
                        help="skip the SRAM write readback check")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    target = Target(args)
    server = None

    def stop_handler(_signum, _frame):
        if server is not None:
            server.stop = True

    signal.signal(signal.SIGINT, stop_handler)
    signal.signal(signal.SIGTERM, stop_handler)

    try:
        target.open()
        server = RspServer(target, args.host, args.gdb_port,
                           once=args.once, verbose=args.verbose)
        print("Connect with:", flush=True)
        print(f"  arm-none-eabi-gdb -ex 'target remote "
              f"{args.host}:{args.gdb_port}' your_firmware.elf", flush=True)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if target.link is not None:
            try:
                target.detach()
            except Exception:
                pass
        target.close()

    return 0


__all__ = ["main"]
