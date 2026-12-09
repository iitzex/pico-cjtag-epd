# SPDX-License-Identifier: MIT
"""GDB remote session: socket loop, RSP framing and packet dispatch."""

from __future__ import annotations

import binascii
import select
import socket
import traceback

import cjtagctl as cjtag

from .gdb_fpb import FPB_DFSR_BKPT
from .gdb_rsp import (
    SIGINT,
    SIGTRAP,
    memory_hex,
    memory_unhex,
    reg_from_hex,
    reg_to_hex,
    rsp_escape,
    rsp_unescape,
    xfer_chunk,
)
from .gdb_target import MEMORY_MAP, TARGET_XML, Target


class RspServer:
    def __init__(self, target: Target, host: str, port: int,
                 once: bool = False, verbose: bool = False):
        self.target = target
        self.host = host
        self.port = port
        self.once = once
        self.verbose = verbose
        self.stop = False
        self.sock: socket.socket | None = None
        self.conn: socket.socket | None = None
        self.pending = b""
        self.last_response: bytes | None = None
        self.detached = False

    def log(self, text: str):
        if self.verbose:
            print(text, flush=True)

    # -- socket loop --------------------------------------------------
    def serve_forever(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((self.host, self.port))
        self.sock.listen(1)
        self.sock.settimeout(0.5)
        print(f"[rsp] listening on {self.host}:{self.port}", flush=True)

        try:
            while not self.stop:
                try:
                    conn, address = self.sock.accept()
                except socket.timeout:
                    continue
                except KeyboardInterrupt:
                    break
                print(f"[rsp] GDB connected from {address[0]}:{address[1]}",
                      flush=True)
                self.handle_client(conn)
                print("[rsp] GDB disconnected", flush=True)
                if self.once:
                    break
        finally:
            if self.sock is not None:
                self.sock.close()

    def handle_client(self, conn: socket.socket):
        self.conn = conn
        self.pending = b""
        self.last_response = None
        self.detached = False
        conn.settimeout(0.5)

        try:
            self.target.halt()
            while not self.stop:
                packet = self.recv_packet()
                if packet is None:
                    continue
                if packet == b"\x03":
                    self.target.halt()
                    self.target.clear_dfsr()
                    self.send_packet(self.stop_reply(SIGINT))
                    continue

                response, close = self.dispatch(packet)
                if response is not None:
                    self.send_packet(response)
                if close:
                    break
        except (ConnectionError, OSError) as exc:
            self.log(f"[rsp] connection error: {exc}")
        except Exception:
            traceback.print_exc()
        finally:
            if not self.detached:
                # GDB disappeared without detach.  Clear breakpoints and let
                # the firmware run instead of leaving the target halted.
                try:
                    if self.target.fpb is not None:
                        self.target.fpb.clear_all()
                    cjtag.cpu_resume(self.target.tap)
                    print("[rsp] unexpected disconnect; target resumed",
                          flush=True)
                except Exception:
                    pass
            try:
                conn.close()
            except OSError:
                pass
            self.conn = None

    # -- RSP framing --------------------------------------------------
    def _read_byte(self, timeout=0.2):
        if self.pending:
            byte = self.pending[:1]
            self.pending = self.pending[1:]
            return byte
        if self.conn is None:
            return None
        readable, _, _ = select.select([self.conn], [], [], timeout)
        if not readable:
            return None
        data = self.conn.recv(1)
        if not data:
            raise ConnectionError("GDB closed the connection")
        return data

    def recv_packet(self):
        assert self.conn is not None
        while not self.stop:
            byte = self._read_byte(0.2)
            if byte is None:
                continue
            if byte == b"+":
                continue
            if byte == b"-":
                if self.last_response is not None:
                    self.conn.sendall(self.last_response)
                continue
            if byte == b"\x03":
                return b"\x03"
            if byte != b"$":
                continue

            raw = bytearray()
            while not self.stop:
                byte = self._read_byte(0.2)
                if byte is None:
                    continue
                if byte == b"#":
                    break
                raw.append(byte[0])
            else:
                return None

            high = self._read_byte(0.5)
            low = self._read_byte(0.5)
            if high is None or low is None:
                continue
            try:
                expected = int(high + low, 16)
            except ValueError:
                self.conn.sendall(b"-")
                continue
            if (sum(raw) & 0xFF) != expected:
                self.conn.sendall(b"-")
                continue

            self.conn.sendall(b"+")
            packet = rsp_unescape(bytes(raw))
            self.log(f"[rsp] <- {packet[:120]!r}")
            return packet
        return None

    def send_packet(self, payload):
        if isinstance(payload, str):
            payload = payload.encode("latin1")
        escaped = rsp_escape(payload)
        checksum = sum(escaped) & 0xFF
        frame = (b"$" + escaped + b"#" +
                 f"{checksum:02x}".encode("ascii"))
        self.last_response = frame
        if self.conn is not None:
            self.conn.sendall(frame)
        self.log(f"[rsp] -> {payload[:120]!r}")

    # -- stop replies -------------------------------------------------
    def stop_reply(self, signal_number: int, extra: str = "") -> str:
        return f"T{signal_number:02x}thread:1;{extra}"

    def _stop_from_halt(self) -> str:
        dfsr = self.target.read_dfsr()
        self.target.clear_dfsr()
        extra = ""
        if dfsr & FPB_DFSR_BKPT:
            pc = self.target.read_reg(15)
            extra = f"hwbreak:{pc:08x};"
        self.log(f"[rsp] stop DFSR=0x{dfsr:08x}")
        return self.stop_reply(SIGTRAP, extra)

    # -- execution ----------------------------------------------------
    def continue_exec(self) -> str:
        self.target.resume()
        try:
            while not self.stop:
                if self.target.is_halted():
                    break
                byte = self._read_byte(0.02)
                if byte is None:
                    continue
                if byte == b"\x03":
                    self.target.halt()
                    self.target.clear_dfsr()
                    return self.stop_reply(SIGINT)
                # GDB should not send packets while the target runs, but do
                # not lose one if it does.
                self.pending += byte
        except (ConnectionError, OSError):
            raise
        except Exception as exc:
            self.log(f"[rsp] continue failed: {exc}")
        return self._stop_from_halt()

    def step_exec(self) -> str:
        self.target.step()
        return self._stop_from_halt()

    # -- monitor commands --------------------------------------------
    def handle_monitor(self, command: str) -> bytes:
        lines = []
        try:
            if command == "reset":
                self.target.reset()
                lines.append("reset done")
            elif command == "halt":
                self.target.halt()
                lines.append("halted")
            elif command == "resume":
                self.target.resume()
                lines.append("resumed")
            elif command in ("info", "status"):
                lines.append(self.target.status())
            elif command == "fpb":
                lines.append(self.target.fpb.status())
            else:
                lines.append(f"unknown monitor command: {command}")
        except Exception as exc:
            self.log(f"[rsp] monitor {command!r} failed: {exc}")
            return b"E01"

        text = "\n".join(lines) + "\n"
        return binascii.hexlify(text.encode("utf-8"))

    # -- dispatch -----------------------------------------------------
    def dispatch(self, packet: bytes):
        if not packet:
            return b"", False

        marker = packet[:1]

        if marker == b"?":
            self.target.halt()
            return self.stop_reply(SIGTRAP), False

        if marker == b"g":
            values = self.target.read_regs()
            return "".join(reg_to_hex(value) for value in values), False

        if marker == b"G":
            try:
                raw = bytes.fromhex(packet[1:].decode("ascii"))
                if len(raw) < 17 * 4:
                    raise ValueError("short register packet")
                values = [int.from_bytes(raw[index:index + 4], "little")
                          for index in range(0, 17 * 4, 4)]
                self.target.write_regs(values)
                return b"OK", False
            except Exception as exc:
                self.log(f"[rsp] G failed: {exc}")
                return b"E01", False

        if marker == b"p":
            try:
                number = int(packet[1:], 16)
                if number < 0 or number > 16:
                    return b"E01", False
                return reg_to_hex(self.target.read_reg(number)), False
            except Exception as exc:
                self.log(f"[rsp] p failed: {exc}")
                return b"E01", False

        if marker == b"P":
            try:
                text = packet[1:].decode("ascii")
                number_text, value_text = text.split("=", 1)
                number = int(number_text, 16)
                if number < 0 or number > 16:
                    return b"E01", False
                self.target.write_reg(number, reg_from_hex(value_text))
                return b"OK", False
            except Exception as exc:
                self.log(f"[rsp] P failed: {exc}")
                return b"E01", False

        if marker == b"m":
            try:
                text = packet[1:].decode("ascii")
                address_text, length_text = text.split(",", 1)
                data = self.target.read_memory(int(address_text, 16),
                                               int(length_text, 16))
                return memory_hex(data), False
            except Exception as exc:
                self.log(f"[rsp] m failed: {exc}")
                return b"E01", False

        if marker == b"M":
            try:
                text = packet[1:].decode("ascii")
                header, data_text = text.split(":", 1)
                address_text, length_text = header.split(",", 1)
                address = int(address_text, 16)
                length = int(length_text, 16)
                data = memory_unhex(data_text)
                if len(data) != length:
                    raise ValueError("M data length mismatch")
                self.target.write_memory(address, data)
                return b"OK", False
            except PermissionError as exc:
                self.log(f"[rsp] write rejected: {exc}")
                return b"E01", False
            except Exception as exc:
                self.log(f"[rsp] M failed: {exc}")
                return b"E01", False

        if marker == b"X":
            try:
                colon = packet.find(b":")
                if colon < 0:
                    raise ValueError("missing binary data")
                header = packet[1:colon].decode("ascii")
                address_text, length_text = header.split(",", 1)
                address = int(address_text, 16)
                length = int(length_text, 16)
                data = packet[colon + 1:]
                if len(data) != length:
                    raise ValueError("X data length mismatch")
                self.target.write_memory(address, data)
                return b"OK", False
            except PermissionError as exc:
                self.log(f"[rsp] write rejected: {exc}")
                return b"E01", False
            except Exception as exc:
                self.log(f"[rsp] X failed: {exc}")
                return b"E01", False

        if marker in (b"c", b"s"):
            rest = packet[1:].strip()
            try:
                if rest:
                    self.target.write_reg(15, int(rest, 16))
                if marker == b"c":
                    return self.continue_exec(), False
                return self.step_exec(), False
            except Exception as exc:
                self.log(f"[rsp] {marker.decode()} failed: {exc}")
                return b"E01", False

        if packet.startswith(b"vCont?"):
            return b"vCont;c;C;s;S", False

        if packet.startswith(b"vCont;"):
            action = packet[6:].split(b";", 1)[0].split(b":", 1)[0]
            try:
                if action[:1] in (b"c", b"C"):
                    return self.continue_exec(), False
                if action[:1] in (b"s", b"S"):
                    return self.step_exec(), False
            except Exception as exc:
                self.log(f"[rsp] vCont failed: {exc}")
                return b"E01", False
            return b"", False

        if marker in (b"Z", b"z"):
            try:
                kind = packet[1:2]
                if kind not in (b"0", b"1"):
                    # Watchpoints are not implemented; GDB can fall back to
                    # software watchpoints (which use single-step).
                    return b"", False
                # Both breakpoint kinds are served by the FPB: flash is
                # read-only, so a software breakpoint cannot patch memory.
                text = packet[3:].decode("ascii")
                fields = text.split(",")
                address = int(fields[0], 16)
                if marker == b"Z":
                    ok, message = self.target.fpb.set(address)
                    self.log(f"[rsp] Z0 0x{address:08x}: {message}")
                    return (b"OK" if ok else b"E01"), False
                self.target.fpb.clear(address)
                return b"OK", False
            except Exception as exc:
                self.log(f"[rsp] Z/z failed: {exc}")
                return b"E01", False

        if packet.startswith(b"qSupported"):
            return (b"PacketSize=4000;"
                    b"qXfer:features:read+;"
                    b"qXfer:memory-map:read+;"
                    b"swbreak+;hwbreak+;"
                    b"vContSupported+"), False

        if packet.startswith(b"qXfer:features:read:target.xml:"):
            try:
                text = packet.decode("ascii")
                # Strip the fixed prefix; the remainder is "offset,length".
                suffix = text[len("qXfer:features:read:target.xml:"):]
                offset_text, length_text = suffix.split(",", 1)
                return xfer_chunk(TARGET_XML, int(offset_text, 16),
                                  int(length_text, 16)), False
            except Exception as exc:
                self.log(f"[rsp] qXfer failed: {exc}")
                return b"E01", False

        if packet.startswith(b"qXfer:memory-map:read:"):
            try:
                text = packet.decode("ascii")
                # Format: qXfer:memory-map:read:<annex>:<offset>,<length>.
                suffix = text[len("qXfer:memory-map:read:"):]
                _annex, range_text = suffix.split(":", 1)
                offset_text, length_text = range_text.split(",", 1)
                return xfer_chunk(MEMORY_MAP, int(offset_text, 16),
                                  int(length_text, 16)), False
            except Exception as exc:
                self.log(f"[rsp] qXfer memory-map failed: {exc}")
                return b"E01", False

        if packet.startswith(b"qXfer:threads:read:"):
            return b"l", False

        if packet == b"qAttached":
            return b"1", False
        if packet == b"qC":
            return b"QC1", False
        if packet == b"qfThreadInfo":
            return b"m1", False
        if packet == b"qsThreadInfo":
            return b"l", False
        if packet.startswith(b"qThreadExtraInfo,"):
            return binascii.hexlify(b"CC2640R2L"), False
        if packet == b"qOffsets":
            return b"Text=0;Data=0;Bss=0", False
        if packet == b"qSymbol::":
            return b"OK", False
        if packet == b"qTStatus":
            return b"", False
        if packet.startswith(b"qRcmd,"):
            try:
                command = bytes.fromhex(packet[6:].decode("ascii")) \
                    .decode("utf-8", "replace")
                return self.handle_monitor(command), False
            except Exception as exc:
                self.log(f"[rsp] qRcmd failed: {exc}")
                return b"E01", False

        if marker == b"D":
            self.target.detach()
            self.detached = True
            return b"OK", True

        if marker == b"k":
            try:
                self.target.detach()
            finally:
                self.detached = True
            return b"OK", True

        if marker in (b"H", b"T", b"!", b"A", b"b", b"B"):
            return b"OK", False

        if marker == b"R":
            try:
                self.target.reset()
                return b"OK", False
            except Exception as exc:
                self.log(f"[rsp] reset failed: {exc}")
                return b"E01", False

        if packet.startswith(b"vKill"):
            try:
                self.target.detach()
            finally:
                self.detached = True
            return b"OK", True

        if packet.startswith(b"vMustReplyEmpty"):
            return b"", False

        # Unknown packets get an empty response, which is the RSP way of
        # saying "not supported".
        self.log(f"[rsp] unsupported packet {packet[:60]!r}")
        return b"", False


__all__ = ["RspServer"]
