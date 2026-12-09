# SPDX-License-Identifier: MIT
"""AHB-AP (MEM-AP) 32-bit memory access for CC26x0."""

from __future__ import annotations

from .route import (
    _ap_read_request,
    _ap_write_request,
    ap_scan_batch,
    ap_scan_script,
    commit_ap_csw,
    prepare_ap_csw,
    select_ap,
)
from .tap import TapController

MEM_AP_CSW = 0x00
MEM_AP_TAR = 0x04
MEM_AP_DRW = 0x0C
# The APACC packet only carries A[3:2], so convert the byte offsets.
MEM_AP_CSW_A = MEM_AP_CSW >> 2
MEM_AP_TAR_A = MEM_AP_TAR >> 2
MEM_AP_DRW_A = MEM_AP_DRW >> 2

# OpenOCD CSW_AHB_DEFAULT | CSW_32BIT | CSW_ADDRINC_SINGLE:
# HPROT1 | MasterType(debug) | DbgSwEnable, 32-bit, single increment.
MEM_AP_CSW_32BIT = 0xA2000012

# The firmware "B" command accepts at most 256 packets per USB round trip
# (firmware/cli.c CJTAG_MAX_BATCH).  Each chunk also spends one packet on the
# TAR write and one on the discard/flush read (plus a cold-cache CSW write on
# the first chunk), so the payload capacity depends on the framing; see the
# reserve computation in the block functions below.  Chunks also never cross
# a 1 KiB boundary (ARM MEM-AP rule).
BATCH_MAX_PACKETS = 256


def mem_write32(tap: TapController, address: int, value: int):
    """Write one 32-bit word through the AHB-AP.

    CSW (when needed), TAR write, DRW write and flush read go out as one Q
    script, so a cold-cache write costs one USB round trip.
    """
    select_ap(tap)
    pending = prepare_ap_csw(tap, MEM_AP_CSW_32BIT)
    packets = [pending[2]] if pending else []
    packets.extend([
        _ap_write_request(MEM_AP_TAR_A, address & 0xFFFFFFFF),
        _ap_write_request(MEM_AP_DRW_A, value & 0xFFFFFFFF),
        # Flush the posted write (and surface bus errors on the next AP access).
        _ap_read_request(MEM_AP_DRW_A),
    ])
    ap_scan_script(tap, packets)
    if pending is not None:
        commit_ap_csw(tap, pending[0], pending[1])


def mem_read32(tap: TapController, address: int) -> int:
    """Read one 32-bit word through the AHB-AP.

    AP reads are posted: the first DRW read returns the previous result and
    starts the new transfer; the second returns the word at TAR.  CSW (when
    needed), TAR write, discard read and data read are one Q script.
    """
    select_ap(tap)
    pending = prepare_ap_csw(tap, MEM_AP_CSW_32BIT)
    packets = [pending[2]] if pending else []
    packets.extend([
        _ap_write_request(MEM_AP_TAR_A, address & 0xFFFFFFFF),
        _ap_read_request(MEM_AP_DRW_A),   # discard stale result
        _ap_read_request(MEM_AP_DRW_A),   # data for TAR
    ])
    tdo = ap_scan_script(tap, packets)
    if pending is not None:
        commit_ap_csw(tap, pending[0], pending[1])
    return (tdo[-1] >> 3) & 0xFFFFFFFF


def mem_write_block(tap: TapController, address: int, values):
    """Write consecutive 32-bit words.

    CSW uses single increment so each DRW write advances TAR by 4 bytes.
    Every chunk is one batch of APACC packets: optional CSW, TAR write, DRW
    writes, and a closing DRW read that flushes posted writes.
    """
    values = list(values)
    if not values:
        return
    select_ap(tap)
    pending = prepare_ap_csw(tap, MEM_AP_CSW_32BIT)
    i = 0
    n = len(values)
    while i < n:
        cur = (address + i * 4) & 0xFFFFFFFF
        bytes_to_boundary = 0x400 - (cur & 0x3FF)
        reserve = 3 if pending is not None else 2  # [CSW?], TAR, flush read
        chunk = min(n - i, bytes_to_boundary // 4, BATCH_MAX_PACKETS - reserve)
        packets = []
        if pending is not None:
            packets.append(pending[2])
        packets.append(_ap_write_request(MEM_AP_TAR_A, cur))
        packets.extend(
            _ap_write_request(MEM_AP_DRW_A, value & 0xFFFFFFFF)
            for value in values[i:i + chunk])
        # Flush posted writes before next TAR programming / return.
        packets.append(_ap_read_request(MEM_AP_DRW_A))
        ap_scan_batch(tap, packets)
        if pending is not None:
            commit_ap_csw(tap, pending[0], pending[1])
            pending = None
        i += chunk


def mem_read_block(tap: TapController, address: int, count: int) -> list[int]:
    """Read consecutive 32-bit words.

    Every chunk is one batch of APACC packets: optional CSW, TAR write, one
    discard read (starts first transfer), and data reads.  AP reads are
    posted, so the data for packet N arrives in packet N+1.
    """
    if count <= 0:
        return []
    select_ap(tap)
    pending = prepare_ap_csw(tap, MEM_AP_CSW_32BIT)
    values: list[int] = []
    i = 0
    n = count
    while i < n:
        cur = (address + i * 4) & 0xFFFFFFFF
        bytes_to_boundary = 0x400 - (cur & 0x3FF)
        reserve = 3 if pending is not None else 2  # [CSW?], TAR, discard read
        chunk = min(n - i, bytes_to_boundary // 4, BATCH_MAX_PACKETS - reserve)
        packets = []
        if pending is not None:
            packets.append(pending[2])
        packets.extend([
            _ap_write_request(MEM_AP_TAR_A, cur),
            _ap_read_request(MEM_AP_DRW_A),  # discard stale, start first read
        ])
        packets.extend([_ap_read_request(MEM_AP_DRW_A)] * chunk)
        tdo = ap_scan_batch(tap, packets)
        for raw in tdo[-chunk:]:
            values.append((raw >> 3) & 0xFFFFFFFF)
        if pending is not None:
            commit_ap_csw(tap, pending[0], pending[1])
            pending = None
        i += chunk
    return values


__all__ = [
    "MEM_AP_CSW",
    "MEM_AP_TAR",
    "MEM_AP_DRW",
    "MEM_AP_CSW_A",
    "MEM_AP_TAR_A",
    "MEM_AP_DRW_A",
    "MEM_AP_CSW_32BIT",
    "BATCH_MAX_PACKETS",
    "mem_write32",
    "mem_read32",
    "mem_write_block",
    "mem_read_block",
]
