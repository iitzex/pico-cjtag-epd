# SPDX-License-Identifier: MIT
"""Firmware image parsing and CC26x0 flash layout helpers.

This module is deliberately hardware-free: it turns a raw binary or an Intel
HEX file into address/data segments, and answers the questions the flash
writer needs (which sectors to erase, how to split a segment into word-aligned
programming chunks).  Keeping it pure Python means the policy is testable
without a Pico or a target.

Raw ``.bin`` files carry no address, so the caller must supply a base address.
ELF is not parsed here; convert it first::

    arm-none-eabi-objcopy -O ihex firmware.elf firmware.hex
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

FLASH_BASE = 0x00000000
FLASH_SIZE = 0x00020000          # CC2640R2L: 128 KiB, 32 x 4 KiB sectors
SECTOR_SIZE = 0x1000
CCFG_SECTOR_ADDRESS = 0x0001F000  # last sector; CCFG itself sits at 0x1F800

_HEX_RE = re.compile(r"^[0-9A-Fa-f]+$")


class ImageError(ValueError):
    """Raised when an image is malformed or targets an invalid address."""


@dataclass(frozen=True)
class Segment:
    """A contiguous byte range that belongs at ``address`` in flash."""

    address: int
    data: bytes

    def __post_init__(self):
        if self.address < 0:
            raise ImageError("segment address must be non-negative")
        if not isinstance(self.data, (bytes, bytearray)):
            raise ImageError("segment data must be bytes")
        if not self.data:
            raise ImageError("segment data must not be empty")
        if self.address + len(self.data) > 0x100000000:
            raise ImageError("segment wraps the 32-bit address space")

    @property
    def end(self) -> int:
        return self.address + len(self.data)

    @property
    def length(self) -> int:
        return len(self.data)


def merge_segments(segments) -> list[Segment]:
    """Sort segments and merge touching/overlapping ones.

    Overlapping bytes must agree; a conflicting overlap is rejected because it
    almost always means the file mixes two different builds.
    """
    ordered = sorted(segments, key=lambda segment: segment.address)
    merged: list[Segment] = []
    for segment in ordered:
        if not merged or segment.address > merged[-1].end:
            merged.append(segment)
            continue

        previous = merged[-1]
        overlap = previous.end - segment.address
        if overlap > 0:
            expected = previous.data[segment.address - previous.address:]
            actual = segment.data[:overlap]
            if expected != actual:
                raise ImageError(
                    f"conflicting data at 0x{segment.address:08x}: "
                    f"segments overlap but disagree")
        if segment.end > previous.end:
            tail = segment.data[overlap:]
            merged[-1] = Segment(previous.address, previous.data + tail)
    return merged


def parse_bin(data: bytes, base: int = FLASH_BASE) -> list[Segment]:
    """Turn a raw binary into one segment at ``base``."""
    if not isinstance(data, (bytes, bytearray)):
        raise ImageError("binary image must be bytes")
    if not data:
        raise ImageError("binary image is empty")
    if base < 0 or base + len(data) > 0x100000000:
        raise ImageError(f"base address 0x{base:08x} is out of range")
    return [Segment(base, bytes(data))]


def _hex_line(line: str, number: int) -> bytes:
    text = line.strip()
    if not text.startswith(":"):
        raise ImageError(f"line {number}: Intel HEX record must start with ':'")
    payload = text[1:]
    if not payload or len(payload) % 2 or not _HEX_RE.match(payload):
        raise ImageError(f"line {number}: invalid Intel HEX payload")
    record = bytes.fromhex(payload)
    if len(record) < 5:
        raise ImageError(f"line {number}: Intel HEX record is too short")
    if sum(record) & 0xFF:
        raise ImageError(f"line {number}: Intel HEX checksum mismatch")
    if record[0] != len(record) - 5:
        raise ImageError(
            f"line {number}: record length byte {record[0]} does not match "
            f"{len(record) - 5} data bytes")
    return record


def parse_ihex(text: str) -> list[Segment]:
    """Parse Intel HEX text into merged segments.

    Supported records: 00 (data), 01 (EOF), 02 (extended segment address),
    04 (extended linear address).  Start-address records 03/05 are ignored;
    they carry an entry point that this writer does not use.
    """
    segments: list[Segment] = []
    upper = 0
    eof = False
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        if eof:
            raise ImageError(f"line {number}: data after the EOF record")
        record = _hex_line(line, number)
        length = record[0]
        offset = (record[1] << 8) | record[2]
        kind = record[3]
        payload = record[4:4 + length]

        if kind == 0x00:
            if not payload:
                continue
            segments.append(Segment(upper + offset, bytes(payload)))
        elif kind == 0x01:
            eof = True
        elif kind == 0x02:
            if length != 2:
                raise ImageError(f"line {number}: bad extended segment record")
            upper = ((payload[0] << 8) | payload[1]) << 4
        elif kind == 0x04:
            if length != 2:
                raise ImageError(f"line {number}: bad extended linear record")
            upper = ((payload[0] << 8) | payload[1]) << 16
        elif kind in (0x03, 0x05):
            continue
        else:
            raise ImageError(f"line {number}: unsupported record type "
                             f"0x{kind:02x}")

    if not eof:
        raise ImageError("Intel HEX image has no EOF record (truncated?)")
    if not segments:
        raise ImageError("Intel HEX image contains no data records")
    return merge_segments(segments)


def load_image(path: str, base: int = FLASH_BASE,
               fmt: str | None = None) -> list[Segment]:
    """Load ``path`` as a raw binary or Intel HEX image.

    ``fmt`` is ``"bin"``, ``"hex"`` or ``None`` (guess from the extension,
    then from the first non-blank character).  ELF is rejected with a hint.
    """
    with open(path, "rb") as handle:
        raw = handle.read()
    name = os.path.basename(path)
    extension = os.path.splitext(name)[1].lower()

    if fmt is None:
        if extension in (".hex", ".ihex", ".ihx"):
            fmt = "hex"
        elif extension in (".elf", ".axf"):
            raise ImageError(
                f"{name}: ELF is not parsed here; convert it first with "
                "arm-none-eabi-objcopy -O ihex")
        elif extension == ".bin":
            fmt = "bin"
        else:
            fmt = "hex" if raw.lstrip().startswith(b":") else "bin"

    if fmt == "hex":
        return parse_ihex(raw.decode("ascii", "replace"))
    if fmt == "bin":
        return parse_bin(raw, base)
    raise ImageError(f"unknown image format {fmt!r}")


def validate_image(segments, allow_ccfg: bool = False) -> int:
    """Check that every segment fits in flash; return the total byte count.

    The last 4 KiB sector is rejected by default because erasing it would also
    destroy the CCFG at 0x1F800.  ``allow_ccfg`` opts in explicitly.
    """
    segments = list(segments)
    if not segments:
        raise ImageError("image contains no data")
    total = 0
    for segment in segments:
        if segment.address < FLASH_BASE:
            raise ImageError(
                f"segment at 0x{segment.address:08x} is below flash")
        if segment.end > FLASH_BASE + FLASH_SIZE:
            raise ImageError(
                f"segment 0x{segment.address:08x}-0x{segment.end - 1:08x} "
                f"is past the end of flash")
        if not allow_ccfg and segment.end > CCFG_SECTOR_ADDRESS:
            raise ImageError(
                f"segment 0x{segment.address:08x}-0x{segment.end - 1:08x} "
                f"touches the CCFG sector 0x{CCFG_SECTOR_ADDRESS:08x}; "
                f"refusing (use allow_ccfg=True / --flash-allow-ccfg)")
        total += segment.length
    return total


def erase_sectors(segments) -> list[int]:
    """Return the sorted sector start addresses that must be erased."""
    sectors = set()
    for segment in segments:
        first = segment.address // SECTOR_SIZE
        last = (segment.end - 1) // SECTOR_SIZE
        for number in range(first, last + 1):
            sectors.add(number * SECTOR_SIZE)
    return sorted(sectors)


def iter_write_chunks(segments, chunk_size: int = 0x400):
    """Yield ``(address, data)`` word-aligned, sector-bounded write chunks.

    Segment edges are padded with ``0xFF`` so every chunk starts on a 32-bit
    boundary and has a length that is a multiple of four, which is what the
    CC26x0 ROM ``FlashProgram`` expects.  Since the caller always erases each
    touched sector first, the ``0xFF`` padding cannot damage other data.
    """
    if chunk_size <= 0 or chunk_size % 4:
        raise ValueError("chunk_size must be a positive multiple of 4")
    for segment in segments:
        aligned = segment.address & ~0x3
        data = b"\xff" * (segment.address - aligned) + segment.data
        if len(data) % 4:
            data += b"\xff" * (4 - len(data) % 4)

        offset = 0
        while offset < len(data):
            address = aligned + offset
            sector_end = ((address // SECTOR_SIZE) + 1) * SECTOR_SIZE
            size = min(len(data) - offset, chunk_size, sector_end - address)
            yield address, data[offset:offset + size]
            offset += size


__all__ = [
    "FLASH_BASE",
    "FLASH_SIZE",
    "SECTOR_SIZE",
    "CCFG_SECTOR_ADDRESS",
    "ImageError",
    "Segment",
    "merge_segments",
    "parse_bin",
    "parse_ihex",
    "load_image",
    "validate_image",
    "erase_sectors",
    "iter_write_chunks",
]
