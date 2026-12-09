# SPDX-License-Identifier: MIT
"""USB CDC link to the cjtagctl firmware.

The firmware is a thin cJTAG timing engine; this module only speaks its
line-oriented command protocol.
"""

from __future__ import annotations

import re
import time

try:
    import serial
except ImportError:  # pragma: no cover
    serial = None

from .bits import bits_to_bytes, bits_to_hex, bytes_to_bits, hex_to_bits


class PicoLink:
    def __init__(self, port: str, baud: int = 115200, timeout: float = 2.0,
                 verbose: bool = False, allow_binary: bool = True):
        if serial is None:
            raise SystemExit("pyserial is required: python3 -m pip install pyserial")
        self.ser = serial.Serial(port, baud, timeout=0.2)
        self.timeout = timeout
        self.verbose = verbose
        self.allow_binary = allow_binary
        # Enabled only when the firmware banner advertises bin=1 (protocol
        # version skew: an older firmware keeps the text path).
        self.binary = False
        self.fmt = "jscan0"
        self.state = "RESET"
        self._rxbuf = bytearray()
        # Drop whatever the firmware printed before we opened the port.  A
        # previous host may have been killed mid-command, so drain briefly
        # instead of trusting a fixed delay; the banner round trip below is
        # what actually proves the link is idle and in sync (a reply that
        # arrives after this drain does not match "OK cjtagctl" and is
        # consumed by the banner wait).
        self.ser.timeout = 0.02
        deadline = time.time() + 0.5
        while time.time() < deadline:
            if not self.ser.read(4096):
                break
        self.ser.timeout = 0.2
        # Ask for the banner and wait for it: that proves every earlier command
        # has finished and its reply has been consumed.
        self.ser.write(b"P\n")
        self.ser.flush()
        deadline = time.time() + 5.0
        while time.time() < deadline:
            line = self.ser.readline().decode("ascii", "replace").strip()
            if line.startswith("OK cjtagctl"):
                if allow_binary and "bin=1" in line:
                    self.binary = True
                break
        self.ser.reset_input_buffer()

    def _readline(self) -> bytes:
        """Return one newline-terminated line, or b"" on timeout.

        pyserial's readline()/read_until() does a 1-byte read() per byte, so a
        multi-KB "S"/"B" reply costs thousands of syscalls.  Read whatever the
        OS already buffered in one call instead.
        """
        while True:
            index = self._rxbuf.find(b"\n")
            if index >= 0:
                line = bytes(self._rxbuf[:index + 1])
                del self._rxbuf[:index + 1]
                return line
            waiting = self.ser.in_waiting
            chunk = self.ser.read(waiting if waiting else 1)
            if not chunk:
                return b""
            self._rxbuf += chunk

    def _learn(self, line: str):
        match = re.search(r"state=([A-Z0-9]+)", line)
        if match:
            self.state = match.group(1)
        match = re.search(r"fmt=([a-z0-9]+)", line)
        if match:
            self.fmt = match.group(1)
        # Only banner/P replies carry the token, so a plain command reply
        # without it never clears the flag.
        if "bin=1" in line:
            self.binary = True
        elif "bin=0" in line:
            self.binary = False

    def _resync(self):
        """Drain garbage and restore command/reply alignment with a P."""
        self._rxbuf.clear()
        self.ser.reset_input_buffer()
        self.ser.write(b"P\n")
        self.ser.flush()
        deadline = time.time() + 5.0
        while time.time() < deadline:
            line = self.ser.readline().decode("ascii", "replace").strip()
            if line.startswith("OK cjtagctl"):
                self._learn(line)
                return
        raise TimeoutError("no banner during resync")

    def _read_exact(self, n: int, timeout: float | None = None) -> bytes:
        """Read exactly n bytes of a binary reply block.

        First consumes whatever the line reader already buffered, then reads
        from the serial port.  On timeout the stream position is undefined,
        so resync with a banner round trip before raising.
        """
        deadline = time.time() + (timeout or self.timeout)
        data = bytearray()
        while len(data) < n:
            if self._rxbuf:
                take = min(len(self._rxbuf), n - len(data))
                data += self._rxbuf[:take]
                del self._rxbuf[:take]
                continue
            waiting = self.ser.in_waiting
            chunk = self.ser.read(waiting or 1)
            if not chunk:
                if time.time() >= deadline:
                    self._resync()
                    raise TimeoutError(
                        f"binary reply short: got {len(data)} of {n} bytes")
                continue
            data += chunk
        return bytes(data)

    def cmd(self, line: str) -> str:
        if self.verbose:
            print(f">> {line}")
        self.ser.write((line + "\n").encode("ascii"))
        self.ser.flush()
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            reply = self._readline().decode("ascii", "replace").strip()
            if self.verbose and reply:
                print(f"<< {reply}")
            if not reply:
                continue
            if reply.startswith("OK"):
                self._learn(reply)
                return reply[2:].strip()
            if reply.startswith("ERR"):
                raise RuntimeError(f"firmware error: {reply}")
            # Ignore stray lines (banner, debug output).
        raise TimeoutError(f"no reply to {line!r}; is the port correct?")

    def info(self) -> str:
        return self.cmd("P")

    def set_speed(self, khz: int):
        self.cmd(f"K {khz}")

    def set_format(self, fmt: str):
        self.cmd(f"F {fmt}")
        self.fmt = fmt

    def escape(self, edges: int):
        self.cmd(f"E {edges}")

    def move_bits(self, bits: list[int]):
        if not bits:
            return
        self.cmd(f"M {len(bits)} {bits_to_hex(bits)}")

    def raw_bits(self, bits: list[int], endstate: str | None = None):
        if not bits:
            if endstate:
                self.cmd(f"X 1 0 {endstate}")
            return
        suffix = f" {endstate}" if endstate else ""
        self.cmd(f"X {len(bits)} {bits_to_hex(bits)}{suffix}")

    def slow_bits(self, bits: list[int]):
        """Clock bits as single TCKC pulses regardless of the scan format.

        A cJTAG check packet is counted in raw TCKC clocks by the target: it
        is in check-process-active mode and treats every clock as a
        check-packet bit.  It therefore must not be sent as OScan1/OScan2
        scan packets.  OpenOCD does the same by clocking it through the
        plain JScan0 cycle (`jtag tms_seq`).
        """
        if not bits:
            return
        self.cmd(f"Y {len(bits)} {bits_to_hex(bits)}")

    def scan_bits(self, tdi: list[int]) -> list[int]:
        if not tdi:
            return []
        reply = self.cmd(f"S {len(tdi)} {bits_to_hex(tdi)}")
        text = reply.split()[0]
        return hex_to_bits(text, len(tdi))

    def cmd_binary(self, header: str, payload: bytes) -> str:
        """Send a binary command: ASCII header line, then the raw payload.

        The reply header (or an ASCII-only error) is read line-wise like any
        other command; use _read_exact() afterwards for the binary block.
        """
        if self.verbose:
            preview = payload[:32].hex()
            more = "…" if len(payload) > 32 else ""
            print(f">> {header}")
            print(f">> binary payload len={len(payload)} hex={preview}{more}")
        self.ser.write((header + "\n").encode("ascii") + payload)
        self.ser.flush()
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            reply = self._readline().decode("ascii", "replace").strip()
            if self.verbose and reply:
                print(f"<< {reply}")
            if not reply:
                continue
            if reply.startswith("OK"):
                self._learn(reply)
                return reply[2:].strip()
            if reply.startswith("ERR"):
                # The firmware may have rejected the header BEFORE consuming
                # the payload, so the stream position is undefined (leftover
                # payload bytes are read as garbage commands).  Re-align via
                # a banner round trip before propagating.
                self._resync()
                raise RuntimeError(f"firmware error: {reply}")
        raise TimeoutError(f"no reply to {header!r}; is the port correct?")

    def _log_payload(self, data: bytes):
        if self.verbose:
            preview = data[:32].hex()
            more = "…" if len(data) > 32 else ""
            print(f"<< binary payload len={len(data)} hex={preview}{more}")

    def _scan_bits_batch_binary(
            self, packets: list[list[int]]) -> list[list[int]]:
        """Binary form of scan_bits_batch: header line + raw payload."""
        nbits = len(packets[0])
        payload = b"".join(bits_to_bytes(packet) for packet in packets)
        header = self.cmd_binary(f"b {nbits} {len(packets)} {len(payload)}",
                                 payload)
        out_len = int(header.split()[0])
        data = self._read_exact(out_len)
        self._log_payload(data)
        if out_len != len(payload):
            raise RuntimeError(
                f"binary batch reply has {out_len} bytes, expected {len(payload)}")
        nbytes = (nbits + 7) // 8
        return [bytes_to_bits(data[i * nbytes:(i + 1) * nbytes], nbits)
                for i in range(len(packets))]

    def _drscan_batch_script_binary(
            self, pre: list[int], packets: list[list[int]],
            post: list[int]) -> list[list[int]]:
        """Binary form of drscan_batch_script: header line + raw payload."""
        nbits = len(packets[0])
        payload = b"".join([bits_to_bytes(pre)]
                           + [bits_to_bytes(packet) for packet in packets]
                           + [bits_to_bytes(post)])
        header = self.cmd_binary(
            f"d {nbits} {len(packets)} {len(pre)} {len(post)} {len(payload)}",
            payload)
        out_len = int(header.split()[0])
        data = self._read_exact(out_len)
        self._log_payload(data)
        expected = len(packets) * ((nbits + 7) // 8)
        if out_len != expected:
            raise RuntimeError(
                f"binary batch reply has {out_len} bytes, expected {expected}")
        nbytes = (nbits + 7) // 8
        return [bytes_to_bits(data[i * nbytes:(i + 1) * nbytes], nbits)
                for i in range(len(packets))]

    def scan_bits_batch(self, packets: list[list[int]]) -> list[list[int]]:
        """Run several same-width DR scans in one firmware round trip.

        The firmware keeps the TAP in the shift state between packets and
        performs the DR update, so the caller only pays one USB transaction
        for the whole batch.
        """
        if not packets:
            return []
        nbits = len(packets[0])
        if any(len(packet) != nbits for packet in packets):
            raise ValueError("batch packets must all have the same width")
        if self.binary:
            return self._scan_bits_batch_binary(packets)
        payload = "".join(bits_to_hex(packet) for packet in packets)
        reply = self.cmd(f"B {nbits} {len(packets)} {payload}")
        tokens = [token for token in reply.split()
                  if not token.startswith("state=")]
        if len(tokens) != len(packets):
            raise RuntimeError(
                f"batch reply has {len(tokens)} packets, expected {len(packets)}")
        return [hex_to_bits(token, nbits) for token in tokens]

    def drscan_batch_script(self, pre: list[int], packets: list[list[int]],
                            post: list[int]) -> list[list[int]]:
        """Move + batch DR scans + move in one firmware round trip.

        This is the high-throughput form of: move_bits(pre), scan_bits_batch(),
        move_bits(post).
        """
        if not packets:
            if pre:
                self.move_bits(pre)
            if post:
                self.move_bits(post)
            return []
        nbits = len(packets[0])
        if any(len(packet) != nbits for packet in packets):
            raise ValueError("batch packets must all have the same width")
        if self.binary:
            return self._drscan_batch_script_binary(pre, packets, post)
        pre_hex = bits_to_hex(pre) if pre else "-"
        post_hex = bits_to_hex(post) if post else "-"
        payload = "".join(bits_to_hex(packet) for packet in packets)
        reply = self.cmd(
            f"D {nbits} {len(packets)} {len(pre)} {pre_hex} "
            f"{len(post)} {post_hex} {payload}")
        tokens = [token for token in reply.split()
                  if not token.startswith("state=")]
        if len(tokens) != len(packets):
            raise RuntimeError(
                f"batch reply has {len(tokens)} packets, expected {len(packets)}")
        return [hex_to_bits(token, nbits) for token in tokens]

    def scan_script(self, ops: list[tuple[str, list[int]]]) -> list[list[int]]:
        """Run a mixed move/scan sequence in one firmware round trip.

        ``ops`` is a list of ``("move", bits)`` and ``("scan", bits)`` pairs,
        in execution order.  The firmware returns the concatenated TDO of the
        scan operations, so each scan is split back out by its known width.
        """
        parts = []
        widths = []
        for kind, bits in ops:
            if kind not in ("move", "scan"):
                raise ValueError(f"unknown script op {kind!r}")
            if not bits:
                if kind == "move":
                    continue
                raise ValueError("empty scan op")
            parts.append(f"{'M' if kind == 'move' else 'S'} "
                         f"{len(bits)} {bits_to_hex(bits)}")
            if kind == "scan":
                widths.append(len(bits))
        if not parts:
            return []
        reply = self.cmd("Q " + " ".join(parts))
        tokens = [token for token in reply.split()
                  if not token.startswith("state=")]
        blob = tokens[0] if tokens else ""
        result = []
        position = 0
        for nbits in widths:
            width = 2 * ((nbits + 7) // 8)
            text = blob[position:position + width]
            if len(text) != width:
                raise RuntimeError(
                    f"script reply is short: {len(blob)} hex chars, need {position + width}")
            result.append(hex_to_bits(text, nbits))
            position += width
        if position != len(blob):
            raise RuntimeError(
                f"script reply has {len(blob) - position} extra hex chars")
        return result

    def clocks(self, cycles: int):
        self.cmd(f"C {cycles}")

    def close(self):
        self.ser.close()


__all__ = ["PicoLink"]
