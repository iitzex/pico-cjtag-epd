#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""End-to-end GDB RSP acceptance test for CC2640R2 + cjtagctl.

This is a hardware integration test that drives a *real* ``arm-none-eabi-gdb``
against ``python3 -m cjtagctl.gdb_server``.  It verifies the parts that the offline RSP
tests cannot reach:

  1. the server and GDB complete their connection handshake,
  2. ``info registers`` / memory reads return sane target data,
  3. a hardware breakpoint (``hbreak`` -> FPB) stops the core at the request,
  4. ``stepi`` advances the PC in SRAM,
  5. ``monitor status`` reports the core halted,
  6. ``detach`` resumes the core, and
  7. the target memory map is valid XML (GDB prints no parse warning).

No target ELF is required: every operation uses a raw address.  The test is
non-destructive.  It temporarily replaces two bytes of SRAM at ``0x20004000``
to single-step a NOP, then restores them and the original PC.

Usage::

    .venv/bin/python cjtagctl/test_gdb_hw.py --port /dev/tty.usbmodem1101

Exit code 0 = PASS, 1 = FAIL.  The serial port is grabbed for the whole run.
The server is started with ``--once`` and stopped when the session ends.
"""

from __future__ import annotations

import argparse
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
REPO_DIR = TESTS_DIR.parent

STEP_ADDRESS = 0x20004000
THUMB_NOPS = (0xBF00, 0x46C0)  # "nop" and "mov r8, r8"
THUMB_BIT = 1
SRAM_START = 0x20000000
SRAM_END = 0x40000000


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="End-to-end GDB RSP acceptance test (hardware)")
    parser.add_argument("--port", default="/dev/tty.usbmodem1101",
                        help="Pico USB CDC device (default "
                             "/dev/tty.usbmodem1101)")
    parser.add_argument("--host", default="127.0.0.1",
                        help="GDB server listen address (default 127.0.0.1)")
    parser.add_argument("--gdb-port", type=int, default=3333,
                        help="GDB server TCP port (default 3333)")
    parser.add_argument("--gdb", default="arm-none-eabi-gdb",
                        help="GDB executable (default arm-none-eabi-gdb)")
    parser.add_argument("--speed", type=int, default=5000,
                        help="TCKC kHz passed to the server (default 5000)")
    parser.add_argument("--format", choices=["oscan1", "oscan2"],
                        default="oscan1")
    parser.add_argument("--startup-timeout", type=float, default=60.0,
                        help="seconds to wait for the server to listen")
    parser.add_argument("--keep-log", action="store_true",
                        help="print the full server log at the end")
    return parser.parse_args(argv)


def port_is_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def gdb_script(host: str, port: int) -> str:
    return f"""\
set pagination off
set confirm off
set width 0
set remotetimeout 30
target remote {host}:{port}
printf "MARK PC0=0x%08x\\n", $pc
printf "MARK SP0=0x%08x\\n", $sp
set $vec0 = *(unsigned int *)0x00000000
set $vec1 = *(unsigned int *)0x00000004
printf "MARK VEC0=0x%08x\\n", $vec0
printf "MARK VEC1=0x%08x\\n", $vec1
set $orig_pc = $pc
hbreak *$pc
continue
printf "MARK STOP_PC=0x%08x\\n", $pc
delete
set $scratch = *(unsigned short *)0x{STEP_ADDRESS:08x}
if $scratch == 0xbf00
  set $nop = 0x46c0
else
  set $nop = 0xbf00
end
set {{unsigned short}}0x{STEP_ADDRESS:08x} = $nop
printf "MARK SCRATCH_WRITTEN=0x%04x\\n", *(unsigned short *)0x{STEP_ADDRESS:08x}
set $pc = 0x{STEP_ADDRESS:08x}
stepi
printf "MARK STEP_PC=0x%08x\\n", $pc
set {{unsigned short}}0x{STEP_ADDRESS:08x} = $scratch
set $pc = $orig_pc
printf "MARK PC_RESTORED=0x%08x\\n", $pc
printf "MARK SCRATCH_ORIG=0x%04x\\n", $scratch
printf "MARK SCRATCH_NOW=0x%04x\\n", *(unsigned short *)0x{STEP_ADDRESS:08x}
monitor status
detach
quit
"""


def wait_for_listen(process: subprocess.Popen, log_path: Path,
                    timeout: float) -> tuple[bool, str]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if log_path.exists():
            text = log_path.read_text(errors="replace")
            if "listening on" in text:
                return True, text
        if process.poll() is not None:
            text = log_path.read_text(errors="replace") \
                if log_path.exists() else ""
            return False, text
        time.sleep(0.1)
    text = log_path.read_text(errors="replace") if log_path.exists() else ""
    return False, text


def marker(text: str, name: str) -> int | None:
    match = re.search(rf"MARK {re.escape(name)}=0x([0-9a-fA-F]+)", text)
    return int(match.group(1), 16) if match else None


def run(args: argparse.Namespace) -> int:
    gdb = shutil.which(args.gdb)
    if gdb is None:
        print(f"FAIL: GDB executable not found: {args.gdb}")
        return 1
    if not port_is_free(args.host, args.gdb_port):
        print(f"FAIL: {args.host}:{args.gdb_port} is already in use")
        return 1

    workdir = Path(tempfile.mkdtemp(prefix="cjtagctl-gdb-"))
    log_path = workdir / "server.log"
    script_path = workdir / "session.gdb"
    script_path.write_text(gdb_script(args.host, args.gdb_port))

    server_cmd = [
        sys.executable, "-m", "cjtagctl.gdb_server",
        "--port", args.port,
        "--host", args.host,
        "--gdb-port", str(args.gdb_port),
        "--speed", str(args.speed),
        "--format", args.format,
        "--once",
    ]
    server_log = log_path.open("w")
    process = subprocess.Popen(
        server_cmd, cwd=str(REPO_DIR),
        stdout=server_log, stderr=subprocess.STDOUT)

    print(f"server: {' '.join(server_cmd)}")
    print(f"gdb:    {gdb} -batch -x {script_path}")

    gdb_returncode = None
    gdb_output = ""
    checks: list[tuple[str, bool, str]] = []
    try:
        listening, text = wait_for_listen(process, log_path,
                                          args.startup_timeout)
        if not listening:
            print(text)
            print("FAIL: GDB server did not start listening")
            return 1
        print("server listening; starting GDB session")

        result = subprocess.run(
            [gdb, "-batch", "-x", str(script_path)],
            capture_output=True, text=True, timeout=180)
        gdb_returncode = result.returncode
        gdb_output = result.stdout + result.stderr

        pc0 = marker(gdb_output, "PC0")
        sp0 = marker(gdb_output, "SP0")
        vec0 = marker(gdb_output, "VEC0")
        vec1 = marker(gdb_output, "VEC1")
        stop_pc = marker(gdb_output, "STOP_PC")
        step_pc = marker(gdb_output, "STEP_PC")
        pc_restored = marker(gdb_output, "PC_RESTORED")
        scratch_orig = marker(gdb_output, "SCRATCH_ORIG")
        scratch_now = marker(gdb_output, "SCRATCH_NOW")
        scratch_written = marker(gdb_output, "SCRATCH_WRITTEN")

        checks.append(("gdb exit code 0", gdb_returncode == 0,
                       f"returncode={gdb_returncode}"))
        checks.append(("PC read", pc0 is not None,
                       f"PC0={pc0 if pc0 is None else hex(pc0)}"))
        checks.append(("SP in SRAM",
                       sp0 is not None and SRAM_START <= sp0 < SRAM_END,
                       f"SP0={sp0 if sp0 is None else hex(sp0)}"))
        checks.append(("vector[0] looks like SRAM stack pointer",
                       vec0 is not None and SRAM_START <= vec0 < SRAM_END,
                       f"VEC0={vec0 if vec0 is None else hex(vec0)}"))
        checks.append(("vector[1] has the Thumb bit",
                       vec1 is not None and bool(vec1 & THUMB_BIT),
                       f"VEC1={vec1 if vec1 is None else hex(vec1)}"))
        checks.append(("hardware breakpoint stops at PC",
                       pc0 is not None and stop_pc == pc0,
                       f"STOP_PC={stop_pc if stop_pc is None else hex(stop_pc)} "
                       f"PC0={pc0 if pc0 is None else hex(pc0)}"))
        checks.append(("stepi advances one Thumb instruction",
                       step_pc == STEP_ADDRESS + 2,
                       f"STEP_PC={step_pc if step_pc is None else hex(step_pc)} "
                       f"expected={hex(STEP_ADDRESS + 2)}"))
        checks.append(("PC restored before detach",
                       pc0 is not None and pc_restored == pc0,
                       f"PC_RESTORED="
                       f"{pc_restored if pc_restored is None else hex(pc_restored)} "
                       f"PC0={pc0 if pc0 is None else hex(pc0)}"))
        checks.append(("temporary SRAM scratch restored",
                       scratch_orig is not None
                       and scratch_orig == scratch_now,
                       f"SCRATCH_ORIG="
                       f"{scratch_orig if scratch_orig is None else hex(scratch_orig)} "
                       f"SCRATCH_NOW="
                       f"{scratch_now if scratch_now is None else hex(scratch_now)}"))
        checks.append(("GDB SRAM write actually changed memory",
                       scratch_written in THUMB_NOPS
                       and scratch_written != scratch_orig,
                       f"SCRATCH_WRITTEN="
                       f"{scratch_written if scratch_written is None else hex(scratch_written)} "
                       f"SCRATCH_ORIG="
                       f"{scratch_orig if scratch_orig is None else hex(scratch_orig)}"))
        checks.append(("monitor status reports halted",
                       "S_HALT=1" in gdb_output, "looked for S_HALT=1"))
        checks.append(("no memory-map parse warning",
                       "no element found" not in gdb_output,
                       "looked for 'no element found'"))

        # Give the server a moment to finish the --once shutdown.
        try:
            server_returncode = process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            server_returncode = None
        checks.append(("server exit code 0", server_returncode == 0,
                       f"returncode={server_returncode}"))

        text = log_path.read_text(errors="replace")
        checks.append(("server log has no traceback",
                       "Traceback" not in text, "looked for 'Traceback'"))
        checks.append(("detach resumed the core",
                       "[target] detached; resumed" in text
                       and "S_HALT=0" in text,
                       "looked for detached; resumed ... S_HALT=0"))
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        server_log.close()

    text = log_path.read_text(errors="replace")
    print()
    width = max(len(name) for name, _, _ in checks)
    failed = 0
    for name, ok, detail in checks:
        if not ok:
            failed += 1
        print(f"{'PASS' if ok else 'FAIL'}  {name:<{width}}  {detail}")

    if failed:
        print(f"\nRESULT: FAIL ({failed} of {len(checks)} checks)")
        print("\n--- GDB output ---")
        print(gdb_output.rstrip())
        print("\n--- server log ---")
        print(text.rstrip())
        return 1

    print(f"\nRESULT: PASS (all {len(checks)} checks)")
    print(f"PC=0x{marker(gdb_output, 'PC0'):08x} "
          f"SP=0x{marker(gdb_output, 'SP0'):08x} "
          f"VEC0=0x{marker(gdb_output, 'VEC0'):08x} "
          f"VEC1=0x{marker(gdb_output, 'VEC1'):08x}")
    if args.keep_log:
        print("\n--- server log ---")
        print(text.rstrip())
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        return run(args)
    except Exception as exc:  # noqa: BLE001 - report any setup failure
        print(f"FAIL: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
