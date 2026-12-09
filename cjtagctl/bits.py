# SPDX-License-Identifier: MIT
"""IEEE 1149.1 TAP state model and little-endian bit packing helpers.

These are pure functions with no hardware dependency; they are shared by the
USB link and the TAP controller.
"""

from __future__ import annotations

from collections import deque

TAP_NEXT = {
    "RESET": ("IDLE", "RESET"),
    "IDLE": ("IDLE", "DRSELECT"),
    "DRSELECT": ("DRCAPTURE", "IRSELECT"),
    "DRCAPTURE": ("DRSHIFT", "DREXIT1"),
    "DRSHIFT": ("DRSHIFT", "DREXIT1"),
    "DREXIT1": ("DRPAUSE", "DRUPDATE"),
    "DRPAUSE": ("DRPAUSE", "DREXIT2"),
    "DREXIT2": ("DRSHIFT", "DRUPDATE"),
    "DRUPDATE": ("IDLE", "DRSELECT"),
    "IRSELECT": ("IRCAPTURE", "RESET"),
    "IRCAPTURE": ("IRSHIFT", "IREXIT1"),
    "IRSHIFT": ("IRSHIFT", "IREXIT1"),
    "IREXIT1": ("IRPAUSE", "IRUPDATE"),
    "IRPAUSE": ("IRPAUSE", "IREXIT2"),
    "IREXIT2": ("IRSHIFT", "IRUPDATE"),
    "IRUPDATE": ("IDLE", "DRSELECT"),
}

STABLE_STATES = {"RESET", "IDLE", "DRPAUSE", "IRPAUSE"}


def tms_path(src: str, dst: str) -> list[str]:
    """Shortest TAP path from src to dst, inclusive of both endpoints."""
    if src == dst:
        return [src]
    prev: dict[str, tuple[str, int]] = {src: (src, -1)}
    queue = deque([src])
    while queue:
        state = queue.popleft()
        for tms in (0, 1):
            nxt = TAP_NEXT[state][tms]
            if nxt in prev:
                continue
            prev[nxt] = (state, tms)
            if nxt == dst:
                path = [dst]
                cur = dst
                while cur != src:
                    cur = prev[cur][0]
                    path.append(cur)
                path.reverse()
                return path
            queue.append(nxt)
    raise ValueError(f"no TAP path {src} -> {dst}")


def bits_to_hex(bits: list[int]) -> str:
    value = 0
    for index, bit in enumerate(bits):
        if bit & 1:
            value |= 1 << index
    nbytes = (len(bits) + 7) // 8
    return value.to_bytes(nbytes, "little").hex() if nbytes else "0"


def hex_to_bits(text: str, nbits: int) -> list[int]:
    nbytes = (nbits + 7) // 8
    raw = bytes.fromhex(text)
    if len(raw) < nbytes:
        raise ValueError(f"short TDO: {len(raw)} < {nbytes} bytes")
    return [(raw[i >> 3] >> (i & 7)) & 1 for i in range(nbits)]


def bits_to_bytes(bits: list[int]) -> bytes:
    """Pack bits little-endian within bytes (same layout as bits_to_hex)."""
    value = 0
    for index, bit in enumerate(bits):
        if bit & 1:
            value |= 1 << index
    nbytes = (len(bits) + 7) // 8
    return value.to_bytes(nbytes, "little")


def bytes_to_bits(data: bytes, nbits: int) -> list[int]:
    """Unpack little-endian bit order (same layout as hex_to_bits)."""
    return [(data[i >> 3] >> (i & 7)) & 1 for i in range(nbits)]


def int_to_bits(value: int, nbits: int) -> list[int]:
    return [(value >> i) & 1 for i in range(nbits)]


def bits_to_int(bits: list[int]) -> int:
    value = 0
    for index, bit in enumerate(bits):
        if bit & 1:
            value |= 1 << index
    return value


__all__ = [
    "TAP_NEXT",
    "STABLE_STATES",
    "tms_path",
    "bits_to_hex",
    "hex_to_bits",
    "bits_to_bytes",
    "bytes_to_bits",
    "int_to_bits",
    "bits_to_int",
]
