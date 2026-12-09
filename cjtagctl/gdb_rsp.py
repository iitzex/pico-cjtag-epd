# SPDX-License-Identifier: MIT
"""GDB Remote Serial Protocol framing and hexadecimal helpers."""

from __future__ import annotations

import binascii
import struct

SIGINT = 2
SIGTRAP = 5


def rsp_escape(data: bytes) -> bytes:
    """Escape RSP special characters with the 0x7d xor 0x20 convention."""
    out = bytearray()
    for byte in data:
        if byte in (ord("$"), ord("#"), ord("}"), ord("*")):
            out.append(ord("}"))
            out.append(byte ^ 0x20)
        else:
            out.append(byte)
    return bytes(out)


def rsp_unescape(data: bytes) -> bytes:
    out = bytearray()
    index = 0
    while index < len(data):
        byte = data[index]
        if byte == ord("}") and index + 1 < len(data):
            out.append(data[index + 1] ^ 0x20)
            index += 2
        else:
            out.append(byte)
            index += 1
    return bytes(out)


def xfer_chunk(data: bytes, offset: int, length: int) -> bytes:
    """Return one qXfer chunk: 'l' for the last chunk, 'm' if more follows."""
    if offset >= len(data):
        return b"l"
    chunk = data[offset:offset + length]
    if offset + len(chunk) >= len(data):
        return b"l" + chunk
    return b"m" + chunk


def reg_to_hex(value: int) -> str:
    """Encode a 32-bit register in target (little-endian) byte order."""
    return struct.pack("<I", value & 0xFFFFFFFF).hex()


def reg_from_hex(text: str) -> int:
    raw = bytes.fromhex(text)
    if len(raw) != 4:
        raise ValueError("register value must be four bytes")
    return int.from_bytes(raw, "little")


def memory_hex(data: bytes) -> str:
    return binascii.hexlify(data).decode("ascii")


def memory_unhex(text: str) -> bytes:
    return bytes.fromhex(text)


__all__ = [
    "SIGINT",
    "SIGTRAP",
    "rsp_escape",
    "rsp_unescape",
    "xfer_chunk",
    "reg_to_hex",
    "reg_from_hex",
    "memory_hex",
    "memory_unhex",
]
