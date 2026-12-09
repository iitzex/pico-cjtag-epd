#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""GDB Remote Serial Protocol server for the cjtagctl probe.

Usage::

    python3 -m cjtagctl.gdb_server --port /dev/tty.usbmodem1101
    arm-none-eabi-gdb -ex "target remote :3333" build/firmware.elf

The server owns the Pico USB CDC link, brings up two-wire cJTAG, routes the
Cortex-M TAP through ICEPick-C, halts the core and serves GDB RSP on TCP.
"""
from __future__ import annotations

import sys

# Re-exported name: tests may patch gdb_server.cjtag.
import cjtagctl as cjtag  # noqa: F401

from .gdb_cli import main  # noqa: F401
from .gdb_fpb import *  # noqa: F401,F403
from .gdb_memory import *  # noqa: F401,F403
from .gdb_rsp import *  # noqa: F401,F403
from .gdb_session import *  # noqa: F401,F403
from .gdb_target import *  # noqa: F401,F403

__all__ = [name for name in globals() if not name.startswith("_")]


if __name__ == "__main__":
    sys.exit(main())
