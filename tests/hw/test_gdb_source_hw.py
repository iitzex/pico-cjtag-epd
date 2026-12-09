#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Source-level GDB acceptance test for CC2640R2 + cjtagctl.

This hardware integration test builds (or reuses) a freestanding CC2640R2L
program that lives in GPRAM and drives every bonded DIO at ~1 Hz, loads it
through a *real* ``arm-none-eabi-gdb`` and checks the source-level debugger
experience that the offline RSP tests cannot reach:

  1. ``load`` writes the ELF into GPRAM (0x11000000) and sets the entry PC,
  2. ``break main`` stops at the symbolic source line,
  3. ``info symbol`` / ``info line`` resolve the current PC,
  4. ``next`` advances to the next source line,
  5. a breakpoint on ``toggle_all_dio`` hits in the source, and
  6. ``toggle_count`` / DOUT / DIN show every bonded DIO toggling,
  7. the detached program really toggles at ~1 Hz (measured with
     ``monitor resume`` / ``monitor halt``, not breakpoint-to-breakpoint
     timing: GDB's breakpoint step-over costs seconds per stop here),
  8. ``detach`` resumes the core and the server exits without a traceback.

The target program only writes GPRAM, SRAM and GPIO/IOC/PRCM registers; it
does not erase or program flash.  After the test the target keeps running the
1 Hz program, so power-cycle it (or press reset) to stop the waveform.

Usage::

    .venv/bin/python tests/hw/test_gdb_source_hw.py --port /dev/tty.usbmodem1101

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

HW_DIR = Path(__file__).resolve().parent
REPO_DIR = HW_DIR.parent.parent
FIXTURE_DIR = HW_DIR / "fixtures" / "gpram_dio_1hz"
DEFAULT_ELF = FIXTURE_DIR / "build" / "gpram_dio_1hz.elf"
GPRAM_ENTRY = 0x11000000

# The nominal half period is 0.5 s (1 Hz square wave).  Allow enough slack
# for RCOSC_HF tolerance, halt/resume latency and count quantisation.
MIN_HALF_PERIOD_S = 0.35
MAX_HALF_PERIOD_S = 0.70
RATE_WINDOW_S = 6.0


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Source-level GDB acceptance test (hardware)")
    parser.add_argument("--port", default="/dev/tty.usbmodem1101",
                        help="Pico USB CDC device (default "
                             "/dev/tty.usbmodem1101)")
    parser.add_argument("--host", default="127.0.0.1",
                        help="GDB server listen address (default 127.0.0.1)")
    parser.add_argument("--gdb-port", type=int, default=3333,
                        help="GDB server TCP port (default 3333)")
    parser.add_argument("--gdb", default="arm-none-eabi-gdb",
                        help="GDB executable (default arm-none-eabi-gdb)")
    parser.add_argument("--elf", type=Path, default=DEFAULT_ELF,
                        help="target ELF (default tests/hw/fixtures/gpram_dio_1hz/build/gpram_dio_1hz.elf)")
    parser.add_argument("--no-build", action="store_true",
                        help="do not run 'make -C tests/hw/fixtures/gpram_dio_1hz' before the test")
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


def gdb_script(elf: Path, host: str, port: int) -> str:
    return f"""\
set pagination off
set confirm off
set width 0
set remotetimeout 30
file {elf}
target remote {host}:{port}
printf "MARK BEFORE_PC=0x%08x\\n", $pc
load
printf "MARK LOADED_PC=0x%08x\\n", $pc
set $pc = reset_handler
printf "MARK ENTRY_PC=0x%08x\\n", $pc
break main
continue
printf "MARK MAIN_PC=0x%08x\\n", $pc
python
import gdb
sl = gdb.find_pc_line(int(gdb.parse_and_eval("$pc")))
print("MARK MAIN_LINE=%d" % sl.line)
print("MARK MAIN_FILE=%s" % (sl.symtab.filename if sl.symtab else ""))
end
info symbol $pc
info line *$pc
next
printf "MARK NEXT_PC=0x%08x\\n", $pc
python
import gdb
sl = gdb.find_pc_line(int(gdb.parse_and_eval("$pc")))
print("MARK NEXT_LINE=%d" % sl.line)
end
delete
break toggle_all_dio
continue
printf "MARK C1=%u\\n", toggle_count
printf "MARK DOUT1=0x%08x\\n", dout_last
printf "MARK DIN1=0x%08x\\n", din_last
python
import gdb
sl = gdb.find_pc_line(int(gdb.parse_and_eval("$pc")))
print("MARK TOGGLE_LINE=%d" % (sl.line if sl.symtab else 0))
end
continue
printf "MARK C2=%u\\n", toggle_count
printf "MARK DOUT2=0x%08x\\n", dout_last
printf "MARK DIN2=0x%08x\\n", din_last
continue
printf "MARK C3=%u\\n", toggle_count
printf "MARK DOUT3=0x%08x\\n", dout_last
printf "MARK DIN3=0x%08x\\n", din_last
delete
python
import time
gdb.execute("monitor resume")
c0 = int(gdb.parse_and_eval("toggle_count"))
t0 = time.monotonic()
time.sleep({RATE_WINDOW_S})
gdb.execute("monitor halt")
t1 = time.monotonic()
c1 = int(gdb.parse_and_eval("toggle_count"))
print("MARK RATE_C0=%d" % c0)
print("MARK RATE_C1=%d" % c1)
print("MARK RATE_DELTA=%d" % (c1 - c0))
print("MARK RATE_DT_US=%d" % int((t1 - t0) * 1e6))
end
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


def hex_marker(text: str, name: str) -> int | None:
    match = re.search(rf"MARK {re.escape(name)}=0x([0-9a-fA-F]+)", text)
    return int(match.group(1), 16) if match else None


def int_marker(text: str, name: str) -> int | None:
    match = re.search(rf"MARK {re.escape(name)}=(\d+)", text)
    return int(match.group(1)) if match else None


def text_marker(text: str, name: str) -> str | None:
    match = re.search(rf"MARK {re.escape(name)}=([^\r\n]*)", text)
    return match.group(1).strip() if match else None


def run(args: argparse.Namespace) -> int:
    gdb = shutil.which(args.gdb)
    if gdb is None:
        print(f"FAIL: GDB executable not found: {args.gdb}")
        return 1
    if not port_is_free(args.host, args.gdb_port):
        print(f"FAIL: {args.host}:{args.gdb_port} is already in use")
        return 1

    if not args.no_build:
        build = subprocess.run(["make", "-C", str(FIXTURE_DIR)],
                               capture_output=True, text=True)
        if build.returncode != 0:
            print("FAIL: 'make -C tests/hw/fixtures/gpram_dio_1hz' failed")
            print(build.stdout + build.stderr)
            return 1
    if not args.elf.is_file():
        print(f"FAIL: target ELF not found: {args.elf}")
        print("      run 'make -C tests/hw/fixtures/gpram_dio_1hz' first")
        return 1

    workdir = Path(tempfile.mkdtemp(prefix="cjtagctl-gdb-src-"))
    log_path = workdir / "server.log"
    script_path = workdir / "session.gdb"
    script_path.write_text(gdb_script(args.elf, args.host, args.gdb_port))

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

    print(f"elf:    {args.elf}")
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
            capture_output=True, text=True, timeout=240)
        gdb_returncode = result.returncode
        gdb_output = result.stdout + result.stderr

        loaded_pc = hex_marker(gdb_output, "LOADED_PC")
        entry_pc = hex_marker(gdb_output, "ENTRY_PC")
        main_line = int_marker(gdb_output, "MAIN_LINE")
        main_file = text_marker(gdb_output, "MAIN_FILE")
        next_line = int_marker(gdb_output, "NEXT_LINE")
        toggle_line = int_marker(gdb_output, "TOGGLE_LINE")
        c1 = int_marker(gdb_output, "C1")
        c2 = int_marker(gdb_output, "C2")
        c3 = int_marker(gdb_output, "C3")
        dout1 = hex_marker(gdb_output, "DOUT1")
        dout2 = hex_marker(gdb_output, "DOUT2")
        dout3 = hex_marker(gdb_output, "DOUT3")
        din1 = hex_marker(gdb_output, "DIN1")
        din2 = hex_marker(gdb_output, "DIN2")
        din3 = hex_marker(gdb_output, "DIN3")
        rate_delta = int_marker(gdb_output, "RATE_DELTA")
        rate_dt_us = int_marker(gdb_output, "RATE_DT_US")

        half_period = None
        rate_hz = None
        if rate_dt_us and rate_delta:
            half_period = (rate_dt_us / 1e6) / rate_delta
            rate_hz = 1.0 / (2.0 * half_period)

        checks.append(("gdb exit code 0", gdb_returncode == 0,
                       f"returncode={gdb_returncode}"))
        checks.append(("load put the image in GPRAM",
                       loaded_pc == GPRAM_ENTRY,
                       f"LOADED_PC="
                       f"{loaded_pc if loaded_pc is None else hex(loaded_pc)} "
                       f"expected={hex(GPRAM_ENTRY)}"))
        checks.append(("ELF entry points at reset_handler",
                       entry_pc == GPRAM_ENTRY,
                       f"ENTRY_PC="
                       f"{entry_pc if entry_pc is None else hex(entry_pc)}"))
        checks.append(("break main stops in the source file",
                       main_file is not None
                       and main_file.endswith("gpram_dio_1hz.c")
                       and main_line is not None and main_line > 0,
                       f"MAIN_FILE={main_file} MAIN_LINE={main_line}"))
        checks.append(("info symbol resolves main",
                       re.search(r"(?m)^main(?: \+ \d+)? in section \.text",
                                 gdb_output) is not None,
                       "looked for 'main ... in section .text'"))
        checks.append(("info line resolves the source file",
                       re.search(r'(?m)^Line \d+ of "gpram_dio_1hz\.c" '
                                 r"starts at address", gdb_output) is not None,
                       'looked for Line ... of "gpram_dio_1hz.c"'))
        checks.append(("next advances to the next source line",
                       main_line is not None and next_line is not None
                       and next_line > main_line,
                       f"MAIN_LINE={main_line} NEXT_LINE={next_line}"))
        checks.append(("toggle_all_dio breakpoint hits in source",
                       toggle_line is not None and toggle_line > 0,
                       f"TOGGLE_LINE={toggle_line}"))
        checks.append(("first hit: count=0, DOUT low",
                       c1 == 0 and dout1 == 0 and din1 == 0,
                       f"C1={c1} DOUT1={_hex(dout1)} DIN1={_hex(din1)}"))
        checks.append(("second hit: count=1, every bonded DIO high",
                       c2 == 1 and dout2 == 0xFFFFFFFF
                       and din2 is not None and din2 != 0,
                       f"C2={c2} DOUT2={_hex(dout2)} "
                       f"DIN2={_hex(din2)} (bonded-pin mask)"))
        checks.append(("third hit: count=2, DOUT low again",
                       c3 == 2 and dout3 == 0 and din3 == 0,
                       f"C3={c3} DOUT3={_hex(dout3)} DIN3={_hex(din3)}"))
        checks.append(("detached toggle half-period is ~0.5 s",
                       half_period is not None
                       and MIN_HALF_PERIOD_S <= half_period
                       <= MAX_HALF_PERIOD_S,
                       f"half={half_period if half_period is None else f'{half_period:.3f} s'} "
                       f"wave={rate_hz if rate_hz is None else f'{rate_hz:.3f} Hz'} "
                       f"delta={rate_delta} dt={rate_dt_us} us"))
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
    print(f"main={main_file}:{main_line} "
          f"next_line={next_line} toggle_line={toggle_line} "
          f"dout=0x{dout2:08x} din=0x{din2:08x} "
          f"half_period={half_period:.3f}s ({rate_hz:.3f} Hz)")
    if args.keep_log:
        print("\n--- server log ---")
        print(text.rstrip())
    return 0


def _hex(value: int | None) -> str:
    return "None" if value is None else f"0x{value:08x}"


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        return run(args)
    except Exception as exc:  # noqa: BLE001 - report any setup failure
        print(f"FAIL: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
