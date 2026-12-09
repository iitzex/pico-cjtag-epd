# SPDX-License-Identifier: MIT
"""Byte-oriented memory access helpers built on the AHB-AP."""

from __future__ import annotations

import cjtagctl as cjtag

GPRAM_START = 0x11000000
GPRAM_END = 0x11002000
SRAM_START = 0x20000000
SRAM_END = 0x40000000


def _writable_range(address: int, length: int) -> bool:
    """True for GPRAM, SRAM and the peripheral/PPB windows.

    Flash (0x00000000) and ROM (0x10000000) stay read-only: cjtagctl has no
    CC26xx flash algorithm.  GPRAM at 0x11000000 is real RAM despite living
    below the usual 0x20000000 SRAM boundary, and GDB uses it for ``load``.
    """
    if address >= SRAM_START:
        return True
    return GPRAM_START <= address and address + length <= GPRAM_END


def read_memory(tap: cjtag.TapController, address: int, length: int) -> bytes:
    """Read arbitrary bytes through the AHB-AP, word-aligned internally."""
    if length <= 0:
        return b""
    if address < 0 or address + length > 0x100000000:
        raise ValueError("memory range outside the 32-bit address space")

    start = address & ~3
    words = ((address + length - start) + 3) // 4
    values = cjtag.mem_read_block(tap, start, words)
    raw = b"".join(value.to_bytes(4, "little") for value in values)
    offset = address - start
    return raw[offset:offset + length]


def write_memory(tap: cjtag.TapController, address: int, data: bytes,
                 verify: bool = True):
    """Write bytes through the AHB-AP.

    Flash/ROM writes are rejected: cjtagctl has no CC26xx flash algorithm.
    GPRAM and SRAM writes are read back so a silent bus failure is reported to
    GDB.
    """
    if not data:
        return
    if not _writable_range(address, len(data)):
        raise PermissionError(
            "flash/ROM writes are not supported by the GDB server")
    if address + len(data) > 0x100000000:
        raise ValueError("memory range outside the 32-bit address space")

    start = address & ~3
    words = ((address + len(data) - start) + 3) // 4

    if (address & 3) == 0 and (len(data) & 3) == 0:
        values = [int.from_bytes(data[index:index + 4], "little")
                  for index in range(0, len(data), 4)]
    else:
        values = cjtag.mem_read_block(tap, start, words)
        buf = bytearray(b"".join(v.to_bytes(4, "little") for v in values))
        offset = address - start
        buf[offset:offset + len(data)] = data
        values = [int.from_bytes(buf[index:index + 4], "little")
                  for index in range(0, 4 * words, 4)]

    cjtag.mem_write_block(tap, start, values)

    if verify and (GPRAM_START <= address < GPRAM_END
                   or SRAM_START <= address < SRAM_END):
        readback = read_memory(tap, address, len(data))
        if readback != data:
            raise RuntimeError("SRAM write did not stick")


__all__ = ["read_memory", "write_memory"]
