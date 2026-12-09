#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline tests for image parsing and the flash write policy.

No Pico, no target and no Arm toolchain are required.  These tests cover the
Intel HEX parser, the CCFG/flash bounds checks, sector selection and the
word-aligned chunking used by the ROM FlashProgram() call.
"""

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from cjtagctl import flash as cjtag_flash
from cjtagctl.image import (
    CCFG_SECTOR_ADDRESS,
    FLASH_SIZE,
    SECTOR_SIZE,
    ImageError,
    Segment,
    erase_sectors,
    iter_write_chunks,
    load_image,
    merge_segments,
    parse_bin,
    parse_ihex,
    validate_image,
)


def hex_record(kind, address, payload=b""):
    """Build one Intel HEX record with a valid checksum."""
    raw = bytes([len(payload), (address >> 8) & 0xFF, address & 0xFF, kind])
    raw += payload
    checksum = (-sum(raw)) & 0xFF
    return ":" + (raw + bytes([checksum])).hex().upper()


EOF = hex_record(0x01, 0)


class SegmentTests(unittest.TestCase):
    def test_bin_becomes_one_segment_at_base(self):
        segments = parse_bin(b"\x01\x02\x03", 0x1000)
        self.assertEqual(segments, [Segment(0x1000, b"\x01\x02\x03")])

    def test_empty_bin_is_rejected(self):
        with self.assertRaises(ImageError):
            parse_bin(b"")

    def test_empty_segment_is_rejected(self):
        with self.assertRaises(ImageError):
            Segment(0, b"")

    def test_merge_adjacent_segments(self):
        merged = merge_segments([Segment(2, b"CD"), Segment(0, b"AB")])
        self.assertEqual(merged, [Segment(0, b"ABCD")])

    def test_merge_identical_overlap(self):
        merged = merge_segments([Segment(0, b"ABCD"), Segment(2, b"CDEF")])
        self.assertEqual(merged, [Segment(0, b"ABCDEF")])

    def test_merge_conflicting_overlap_is_rejected(self):
        with self.assertRaises(ImageError):
            merge_segments([Segment(0, b"ABCD"), Segment(2, b"XXEF")])

    def test_gap_keeps_segments_separate(self):
        merged = merge_segments([Segment(0, b"AB"), Segment(8, b"CD")])
        self.assertEqual(len(merged), 2)


class IntelHexTests(unittest.TestCase):
    def test_adjacent_records_merge(self):
        text = "\n".join([
            hex_record(0x00, 0x1000, b"\x01\x02\x03\x04"),
            hex_record(0x00, 0x1004, b"\x05\x06"),
            EOF,
        ])
        self.assertEqual(parse_ihex(text),
                         [Segment(0x1000, b"\x01\x02\x03\x04\x05\x06")])

    def test_gap_produces_two_segments(self):
        text = "\n".join([
            hex_record(0x00, 0x1000, b"\x01"),
            hex_record(0x00, 0x1010, b"\x02"),
            EOF,
        ])
        self.assertEqual(parse_ihex(text),
                         [Segment(0x1000, b"\x01"),
                          Segment(0x1010, b"\x02")])

    def test_extended_linear_address(self):
        text = "\n".join([
            hex_record(0x04, 0, b"\x00\x01"),       # upper = 0x00010000
            hex_record(0x00, 0x0020, b"\xAA"),
            EOF,
        ])
        self.assertEqual(parse_ihex(text), [Segment(0x10020, b"\xAA")])

    def test_extended_segment_address(self):
        text = "\n".join([
            hex_record(0x02, 0, b"\x10\x00"),       # upper = 0x10000
            hex_record(0x00, 0x0020, b"\xBB"),
            EOF,
        ])
        self.assertEqual(parse_ihex(text), [Segment(0x10020, b"\xBB")])

    def test_start_address_records_are_ignored(self):
        text = "\n".join([
            hex_record(0x00, 0x0000, b"\x01"),
            hex_record(0x05, 0, b"\x00\x00\x00\x00"),
            EOF,
        ])
        self.assertEqual(parse_ihex(text), [Segment(0, b"\x01")])

    def test_bad_checksum_is_rejected(self):
        good = hex_record(0x00, 0, b"\x01")
        bad = good[:-2] + "00"
        with self.assertRaises(ImageError):
            parse_ihex("\n".join([bad, EOF]))

    def test_missing_eof_is_rejected(self):
        with self.assertRaises(ImageError):
            parse_ihex(hex_record(0x00, 0, b"\x01"))

    def test_data_after_eof_is_rejected(self):
        with self.assertRaises(ImageError):
            parse_ihex("\n".join([
                EOF, hex_record(0x00, 0, b"\x01")]))

    def test_unsupported_record_type_is_rejected(self):
        with self.assertRaises(ImageError):
            parse_ihex("\n".join([hex_record(0x06, 0, b"\x01"), EOF]))

    def test_wrong_length_byte_is_rejected(self):
        good = hex_record(0x00, 0, b"\x01\x02")
        raw = bytearray.fromhex(good[1:])
        raw[0] = 1
        raw[-1] = (-sum(raw[:-1])) & 0xFF
        with self.assertRaises(ImageError):
            parse_ihex(":" + raw.hex() + "\n" + EOF)

    def test_non_hex_payload_is_rejected(self):
        with self.assertRaises(ImageError):
            parse_ihex(":XX\n" + EOF)


class LoadTests(unittest.TestCase):
    def test_load_bin_uses_base_address(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "image.bin")
            with open(path, "wb") as handle:
                handle.write(b"\xAA\xBB")
            self.assertEqual(load_image(path, base=0x2000),
                             [Segment(0x2000, b"\xAA\xBB")])

    def test_load_sniffs_hex_without_extension(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "image.data")
            with open(path, "w", encoding="ascii") as handle:
                handle.write(hex_record(0x00, 0x40, b"\x11") + "\n" + EOF)
            self.assertEqual(load_image(path), [Segment(0x40, b"\x11")])

    def test_load_rejects_elf_with_a_hint(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "firmware.elf")
            with open(path, "wb") as handle:
                handle.write(b"\x7fELF")
            with self.assertRaisesRegex(ImageError, "objcopy"):
                load_image(path)


class LayoutTests(unittest.TestCase):
    def test_ccfg_sector_is_refused_by_default(self):
        with self.assertRaisesRegex(ImageError, "CCFG"):
            validate_image([Segment(CCFG_SECTOR_ADDRESS, b"\x00")])
        with self.assertRaisesRegex(ImageError, "CCFG"):
            validate_image([Segment(CCFG_SECTOR_ADDRESS - 1, b"\x00\x01")])

    def test_segment_ending_at_ccfg_boundary_is_allowed(self):
        self.assertEqual(
            validate_image([Segment(CCFG_SECTOR_ADDRESS - 4, b"ABCD")]), 4)

    def test_ccfg_can_be_allowed_explicitly(self):
        self.assertEqual(
            validate_image([Segment(CCFG_SECTOR_ADDRESS, b"\x00")],
                           allow_ccfg=True), 1)

    def test_segment_past_flash_is_rejected(self):
        with self.assertRaises(ImageError):
            validate_image([Segment(FLASH_SIZE - 1, b"\x00\x01")])

    def test_negative_address_is_rejected(self):
        with self.assertRaises(ImageError):
            Segment(-1, b"\x00")

    def test_erase_sectors_covers_crossing_segment(self):
        self.assertEqual(
            erase_sectors([Segment(SECTOR_SIZE - 4, b"\x00" * 16)]),
            [0x0, SECTOR_SIZE])

    def test_erase_sectors_are_sorted_and_unique(self):
        self.assertEqual(
            erase_sectors([Segment(0x2100, b"\x00"),
                           Segment(0x1000, b"\x00")]),
            [0x1000, 0x2000])

    def _reassemble(self, chunks):
        return b"".join(data for _, data in chunks)

    def test_chunks_are_word_aligned_with_ff_padding(self):
        segment = Segment(0x1003, bytes(range(1, 62)))
        chunks = list(iter_write_chunks([segment], chunk_size=64))
        self.assertEqual(chunks[0][0], 0x1000)
        for address, data in chunks:
            self.assertEqual(address % 4, 0)
            self.assertEqual(len(data) % 4, 0)
            self.assertLessEqual(len(data), 64)
        payload = self._reassemble(chunks)
        # 3 head bytes + 61 data bytes -> 64, already word-aligned.
        self.assertEqual(payload[:3], b"\xFF\xFF\xFF")
        self.assertEqual(payload[3:3 + 61], segment.data)

    def test_tail_is_padded_to_a_word(self):
        chunks = list(iter_write_chunks([Segment(0x1001, b"\xAA\xBB")]))
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0], (0x1000, b"\xFF\xAA\xBB\xFF"))

    def test_chunks_do_not_cross_a_sector_boundary(self):
        chunks = list(iter_write_chunks(
            [Segment(SECTOR_SIZE - 8, b"\x11" * 24)]))
        self.assertEqual([address for address, _ in chunks],
                         [SECTOR_SIZE - 8, SECTOR_SIZE])
        self.assertEqual([len(data) for _, data in chunks], [8, 16])

    def test_chunk_size_is_respected(self):
        chunks = list(iter_write_chunks([Segment(0, b"\x00" * 20)],
                                        chunk_size=8))
        self.assertEqual([len(data) for _, data in chunks], [8, 8, 4])

    def test_invalid_chunk_size_is_rejected(self):
        for size in (0, -4, 6):
            with self.assertRaises(ValueError):
                list(iter_write_chunks([Segment(0, b"\x00")], chunk_size=size))


class StubTests(unittest.TestCase):
    def test_stub_is_twenty_words(self):
        self.assertEqual(len(cjtag_flash.FLASH_PROG_WORDS), 20)
        self.assertEqual(cjtag_flash.FLASH_PROG_WORDS[0], 0x6808490C)
        self.assertEqual(cjtag_flash.FLASH_PROG_WORDS[-2],
                         cjtag_flash.FLASH_PROG_MAGIC)
        self.assertEqual(cjtag_flash.FLASH_PROG_WORDS[-1],
                         cjtag_flash.FLASH_PROG_ERROR)

    def test_scratch_layout_does_not_overlap(self):
        self.assertLess(
            cjtag_flash.FLASH_PROG_PARAMS + 16,
            cjtag_flash.FLASH_PROG_BUFFER)
        self.assertLess(
            cjtag_flash.FLASH_PROG_BUFFER + cjtag_flash.FLASH_PROG_CHUNK,
            cjtag_flash.SRAM_TOP)
        self.assertEqual(cjtag_flash.FLASH_PROG_CHUNK % 4, 0)
        self.assertGreaterEqual(
            cjtag_flash.FLASH_PROG_SCRATCH_WORDS,
            (cjtag_flash.FLASH_PROG_PARAMS -
             cjtag_flash.SRAM_BASE + 16) // 4)

    def test_write_rejects_bad_chunk_size_before_hardware(self):
        class _Boom(Exception):
            pass

        class _RaisingTap:
            def __getattr__(self, _name):
                raise _Boom()

        with self.assertRaises(ValueError):
            cjtag_flash.flash_write(_RaisingTap(), [Segment(0, b"\x00")],
                                    chunk_size=6)

    def test_write_rejects_bad_image_before_hardware(self):
        class _Boom(Exception):
            pass

        class _RaisingTap:
            def __getattr__(self, _name):
                raise _Boom()

        with self.assertRaises(ImageError):
            cjtag_flash.flash_write(_RaisingTap(),
                                    [Segment(CCFG_SECTOR_ADDRESS, b"\x00")])


if __name__ == "__main__":
    unittest.main(verbosity=2)
