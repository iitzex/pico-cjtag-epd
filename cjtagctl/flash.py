# SPDX-License-Identifier: MIT
"""Flash erase/program/verify through the CC26x0 ROM DriverLib API.

The operation runs from SRAM because the CPU cannot fetch from flash while
the flash controller is erasing or programming it.

Two entry points share the same SRAM stub and state save/restore:

``flash_test()``
    Erase one fixed non-CCFG sector and program a 64-byte pattern.

``flash_write()``
    Erase every sector touched by an image, program it in word-aligned chunks,
    then read it back and compare.
"""

from __future__ import annotations

import time

from .core import (
    CORE_REG_PC,
    CORE_REG_SP,
    CORE_REGS_ALL,
    DHCSR,
    S_HALT,
    cpu_halt,
    cpu_resume,
    read_core_reg,
    write_core_reg,
)
from .gpio import target_prepare
from .image import (
    erase_sectors,
    iter_write_chunks,
    merge_segments,
    validate_image,
)
from .mem import mem_read32, mem_read_block, mem_write32, mem_write_block
from .route import dap_power_up
from .sram import (
    MPU_CTRL,
    NVIC_ISER,
    SRAM_BASE,
    SRAM_TEST_START,
    SRAM_TOP,
    SYST_CSR,
    quiesce_system,
)
from .tap import TapController

# VIMS flash/cache control (CC26x0). Flash program/erase can leave the flash
# line buffer/cache in a stale state for AHB reads; disabling cache during
# erase/program/verify makes readback deterministic.
VIMS_BASE = 0x40034000
VIMS_CTL = VIMS_BASE + 0x04
VIMS_STAT = VIMS_BASE + 0x00
VIMS_MODE_OFF = 0x00000003
VIMS_MODE_GPRAM = 0x00000000
VIMS_MODE_CACHE = 0x00000001
VIMS_MODE_MASK = 0x00000003

# Test one non-CCFG flash sector using the ROM DriverLib API from SRAM.
FLASH_TEST_ADDRESS = 0x0001E000
FLASH_TEST_SECTOR_SIZE = 0x1000
FLASH_TEST_SECTORS_REG = 0x4003002C
FLASH_TEST_EXPECTED_SECTORS = 32
FLASH_TEST_ERASE_API_PTR = 0x100002B4
FLASH_TEST_PROGRAM_API_PTR = 0x100002B8
FLASH_TEST_RESULT = SRAM_BASE + 0x80
FLASH_TEST_DONE = SRAM_BASE + 0x88
FLASH_TEST_BUFFER = SRAM_BASE + 0x100
FLASH_TEST_MAGIC = 0xC0DEF1A5
FLASH_TEST_ERROR = 0xDEADF1A5
FLASH_TEST_DATA = [
    0x464C5348, 0xC0DE1001, 0xA55A3CC3, 0x12345678,
    0x87654321, 0x0F1E2D3C, 0x4B5A6978, 0x89ABCDEF,
    0x10293847, 0x56473829, 0xDEADBEEF, 0xCAFEBABE,
    0x13579BDF, 0x2468ACE0, 0x55AA55AA, 0xAA55AA55,
]
FLASH_TEST_PROG_WORDS = [
    0x681B4B0D, 0x30F0F44F, 0x490C4798, 0x28006008,
    0x4B0BD10E, 0x480B681B, 0x31F0F44F, 0x47982240,
    0x60484906, 0xD1032800, 0x48084907, 0xE0026008,
    0x48074905, 0xE7FE6008, 0x100002B4, 0x20000080,
    0x100002B8, 0x20000100, 0x20000088, FLASH_TEST_MAGIC,
    FLASH_TEST_ERROR,
]
FLASH_TEST_SRAM_WORDS = max(
    (FLASH_TEST_DONE - SRAM_TEST_START) // 4 + 1,
    (FLASH_TEST_BUFFER - SRAM_TEST_START) // 4 + len(FLASH_TEST_DATA),
)

# Generic image writer.  The parameter block sits between the result/done
# words and the data buffer so the whole scratch area stays below 0x20000200.
FLASH_PROG_PARAMS = SRAM_BASE + 0x90
FLASH_PROG_RESULT = FLASH_TEST_RESULT
FLASH_PROG_DONE = FLASH_TEST_DONE
FLASH_PROG_BUFFER = FLASH_TEST_BUFFER
FLASH_PROG_CHUNK = 0x400              # 1 KiB staging buffer / transfer chunk
FLASH_PROG_MODE_ERASE = 0
FLASH_PROG_MODE_PROGRAM = 1
FLASH_PROG_MAGIC = FLASH_TEST_MAGIC
FLASH_PROG_ERROR = FLASH_TEST_ERROR
# Assembled from cjtagctl/flash_prog.S (20 words / 80 bytes).
FLASH_PROG_WORDS = [
    0x6808490C, 0xD1042800, 0x681B4B0B, 0x47986848,
    0x4B0AE005, 0x68C8681B, 0x6849688A, 0x49084798,
    0x49086008, 0xD1012800, 0xE0004807, 0x60084807,
    0x0000E7FE, 0x20000090, 0x100002B4, 0x100002B8,
    0x20000080, 0x20000088, 0xC0DEF1A5, 0xDEADF1A5,
]
# Scratch range saved/restored around a flash run: stub, params, results.
FLASH_PROG_SCRATCH_WORDS = (FLASH_PROG_PARAMS + 16 - SRAM_TEST_START) // 4


def _check_flash_target(tap: TapController) -> int:
    """Verify the CC2640R2 flash geometry and ROM DriverLib entry points."""
    sectors = mem_read32(tap, FLASH_TEST_SECTORS_REG)
    if sectors != FLASH_TEST_EXPECTED_SECTORS:
        raise RuntimeError(
            f"unexpected flash sector count {sectors}; expected "
            f"{FLASH_TEST_EXPECTED_SECTORS}; refusing to erase")
    for pointer_address in (FLASH_TEST_ERASE_API_PTR,
                            FLASH_TEST_PROGRAM_API_PTR):
        pointer = mem_read32(tap, pointer_address)
        if not (pointer & 1 and 0x10000000 <= (pointer & ~1) < 0x10020000):
            raise RuntimeError(
                f"invalid ROM flash API pointer at 0x{pointer_address:08x}: "
                f"0x{pointer:08x}")
    return sectors


def _save_cpu_state(tap: TapController) -> dict:
    return {
        "core_regs": {reg: read_core_reg(tap, reg) for reg in CORE_REGS_ALL},
        "syst_csr": mem_read32(tap, SYST_CSR),
        "mpu_ctrl": mem_read32(tap, MPU_CTRL),
        "nvic_iser": mem_read_block(tap, NVIC_ISER, 8),
    }


def _restore_cpu_state(tap: TapController, state: dict):
    mem_write32(tap, SYST_CSR, state["syst_csr"])
    mem_write32(tap, MPU_CTRL, state["mpu_ctrl"])
    time.sleep(0.001)
    mem_write_block(tap, NVIC_ISER, state["nvic_iser"])
    for reg, value in state["core_regs"].items():
        write_core_reg(tap, reg, value)


def _quiesce(tap: TapController):
    """Stop SysTick, the MPU and every NVIC interrupt source."""
    quiesce_system(tap)


def _vims_mode_off(tap: TapController) -> int:
    """Disable VIMS flash cache/line buffer and return previous CTL."""
    prev = mem_read32(tap, VIMS_CTL)
    mem_write32(tap, VIMS_CTL, VIMS_MODE_OFF)
    # Give the mode change a moment to take effect before flash ops/readback.
    for _ in range(50):
        stat = mem_read32(tap, VIMS_STAT)
        if (stat & VIMS_MODE_MASK) == VIMS_MODE_OFF:
            break
        time.sleep(0.001)
    return prev


def _vims_restore(tap: TapController, prev_ctl: int):
    mem_write32(tap, VIMS_CTL, prev_ctl & 0xFFFFFFFF)


def _run_flash_stub(tap: TapController, mode: int, address: int,
                    count: int = 0, timeout_s: float = 10.0) -> dict:
    """Run one erase or program command and return the ROM API status.

    The core is resumed with the stub at SRAM_BASE, the host polls the done
    flag through the AHB-AP, then halts the core again.  A timeout leaves the
    flag at zero so the caller can decide whether to restore SRAM.
    """
    mem_write32(tap, FLASH_PROG_RESULT, 0xFFFFFFFF)
    mem_write32(tap, FLASH_PROG_DONE, 0)
    mem_write_block(tap, FLASH_PROG_PARAMS,
                    [mode, address & 0xFFFFFFFF, count & 0xFFFFFFFF,
                     FLASH_PROG_BUFFER])

    write_core_reg(tap, CORE_REG_SP, SRAM_TOP)
    write_core_reg(tap, CORE_REG_PC, SRAM_BASE | 1)
    write_core_reg(tap, 16, 0x01000000)

    started = time.monotonic()
    cpu_resume(tap)
    flag = 0
    deadline = started + timeout_s
    while time.monotonic() < deadline:
        flag = mem_read32(tap, FLASH_PROG_DONE)
        if flag in (FLASH_PROG_MAGIC, FLASH_PROG_ERROR):
            break
        time.sleep(0.005)
    elapsed = time.monotonic() - started
    cpu_halt(tap)
    # Let flash controller settle before AHB readback; immediate reads can
    # transiently return erased (0xFF) data on CC2640R2 even after a
    # successful ROM program/erase (observed on real hardware).
    time.sleep(0.02)

    status = mem_read32(tap, FLASH_PROG_RESULT)
    return {"flag": flag, "status": status, "elapsed": elapsed}


def _verify_segments(tap: TapController, segments, chunk_words: int = 256):
    """Read the segments back and return a list of mismatching bytes."""
    mismatches = []
    for segment in segments:
        aligned = segment.address & ~0x3
        head = segment.address - aligned
        words = (head + segment.length + 3) // 4
        raw = bytearray()
        for offset in range(0, words, chunk_words):
            count = min(chunk_words, words - offset)
            values = mem_read_block(tap, aligned + offset * 4, count)
            raw += b"".join(value.to_bytes(4, "little") for value in values)
        actual = raw[head:head + segment.length]
        for index, (want, got) in enumerate(zip(segment.data, actual)):
            if want != got:
                mismatches.append((segment.address + index, want, got))
    return mismatches


def flash_test(tap: TapController, timeout_s: float = 10.0,
               data: list[int] | None = None) -> dict:
    """Erase/program/read back a test pattern in one non-CCFG flash sector.

    The flash operation runs from SRAM through the CC2640 ROM DriverLib API.
    The CPU is deliberately left halted afterwards because the erased sector
    may have contained code used by the interrupted application.

    `data` overrides the payload.  It must stay the same length as the SRAM
    stub's fixed transfer (64 bytes / 16 words) so the program and read-back
    sizes match what the stub writes.
    """
    pattern = list(FLASH_TEST_DATA if data is None else data)
    if len(pattern) != len(FLASH_TEST_DATA):
        raise ValueError(
            f"flash test data must be {len(FLASH_TEST_DATA)} words "
            f"({len(FLASH_TEST_DATA) * 4} bytes), got {len(pattern)}")
    if FLASH_TEST_ADDRESS % FLASH_TEST_SECTOR_SIZE:
        raise ValueError("flash test address must be sector-aligned")
    if FLASH_TEST_ADDRESS + FLASH_TEST_SECTOR_SIZE > 0x1F000:
        raise ValueError("flash test sector overlaps the CCFG sector")

    timings = {"cpu_state": 0.0, "staging": 0.0, "program_stub": 0.0, "verify": 0.0}
    started = time.monotonic()
    t_phase = started

    def mark(name: str) -> None:
        nonlocal t_phase
        now = time.monotonic()
        timings[name] += now - t_phase
        t_phase = now

    dap_power_up(tap)
    target_prepare(tap)
    was_halted = bool(mem_read32(tap, DHCSR) & S_HALT)
    halted_here = False
    if not was_halted:
        cpu_halt(tap)
        halted_here = True

    state_saved = False
    flash_started = False
    stub_running = False
    stub_completed = False
    flag = 0
    erase_status = program_status = 0xFFFFFFFF
    elapsed = 0.0
    vims_ctl_prev = None
    try:
        _check_flash_target(tap)

        cpu_state = _save_cpu_state(tap)
        sram_backup = mem_read_block(tap, SRAM_TEST_START,
                                     FLASH_TEST_SRAM_WORDS)
        state_saved = True

        _quiesce(tap)
        vims_ctl_prev = _vims_mode_off(tap)
        mem_write32(tap, FLASH_TEST_RESULT, 0xFFFFFFFF)
        mem_write32(tap, FLASH_TEST_RESULT + 4, 0xFFFFFFFF)
        mem_write32(tap, FLASH_TEST_DONE, 0)
        mem_write_block(tap, FLASH_TEST_BUFFER, pattern)
        mem_write_block(tap, SRAM_BASE, FLASH_TEST_PROG_WORDS)
        mark("cpu_state")

        t = time.monotonic()
        write_core_reg(tap, CORE_REG_SP, SRAM_TOP)
        write_core_reg(tap, CORE_REG_PC, SRAM_BASE | 1)
        write_core_reg(tap, 16, 0x01000000)
        timings["staging"] += time.monotonic() - t

        run_started = time.monotonic()
        flash_started = True
        cpu_resume(tap)
        stub_running = True
        deadline = run_started + timeout_s
        while time.monotonic() < deadline:
            flag = mem_read32(tap, FLASH_TEST_DONE)
            if flag in (FLASH_TEST_MAGIC, FLASH_TEST_ERROR):
                break
            time.sleep(0.005)
        elapsed = time.monotonic() - run_started
        timings["program_stub"] += elapsed
        t_phase = time.monotonic()

        if flag not in (FLASH_TEST_MAGIC, FLASH_TEST_ERROR):
            raise RuntimeError(
                f"flash stub timed out after {timeout_s:g}s; CPU will remain "
                "halted and SRAM command data will be preserved")

        cpu_halt(tap)
        stub_running = False
        stub_completed = True
        # Let flash controller settle before AHB readback; immediate reads can
        # transiently return erased (0xFF) data after a successful ROM program.
        time.sleep(0.02)
        t = time.monotonic()
        erase_status = mem_read32(tap, FLASH_TEST_RESULT)
        program_status = mem_read32(tap, FLASH_TEST_RESULT + 4)
        flash_words = mem_read_block(
            tap, FLASH_TEST_ADDRESS, len(pattern))
        timings["verify"] += time.monotonic() - t
        t_phase = time.monotonic()
    finally:
        t = time.monotonic()
        if stub_running:
            cpu_halt(tap)
        if state_saved and (not flash_started or stub_completed):
            mem_write_block(tap, SRAM_TEST_START, sram_backup)
            _restore_cpu_state(tap, cpu_state)
        if vims_ctl_prev is not None:
            _vims_restore(tap, vims_ctl_prev)
        if halted_here and not flash_started:
            cpu_resume(tap)
        timings["cpu_state"] += time.monotonic() - t

    timings["total"] = time.monotonic() - started
    return {
        "flag": flag,
        "erase_status": erase_status,
        "program_status": program_status,
        "flash_match": flash_words == pattern,
        "elapsed": elapsed,
        "address": FLASH_TEST_ADDRESS,
        "data": pattern,
        "timings": timings,
        "left_halted": True,
    }


def flash_write(tap: TapController, segments, allow_ccfg: bool = False,
                chunk_size: int = FLASH_PROG_CHUNK,
                timeout_s: float = 10.0) -> dict:
    """Erase, program and verify an image.

    ``segments`` is a list of :class:`cjtag_image.Segment`.  Every sector that
    a segment touches is erased in full (flash erase granularity); the last
    sector is refused unless ``allow_ccfg`` is true because it contains the
    CCFG.  The CPU is left halted afterwards, like ``flash_test()``.

    The write path always erases first, so the ``0xFF`` padding that
    ``iter_write_chunks`` adds at segment edges is safe.
    """
    if not 4 <= chunk_size <= FLASH_PROG_CHUNK or chunk_size % 4:
        raise ValueError(
            f"chunk_size must be a multiple of 4 between 4 and "
            f"{FLASH_PROG_CHUNK}, got {chunk_size}")

    segments = merge_segments(segments)
    total = validate_image(segments, allow_ccfg=allow_ccfg)
    sectors = erase_sectors(segments)
    chunks = list(iter_write_chunks(segments, chunk_size))
    buffer_words = max((len(data) // 4 for _, data in chunks), default=0)

    timings = {
        "cpu_state": 0.0,
        "erase": 0.0,
        "staging": 0.0,
        "program_stub": 0.0,
        "verify": 0.0,
    }
    started = time.monotonic()
    t_phase = started

    def mark(name: str) -> None:
        nonlocal t_phase
        now = time.monotonic()
        timings[name] += now - t_phase
        t_phase = now

    dap_power_up(tap)
    target_prepare(tap)
    was_halted = bool(mem_read32(tap, DHCSR) & S_HALT)
    halted_here = False
    if not was_halted:
        cpu_halt(tap)
        halted_here = True

    state_saved = False
    flash_started = False
    stub_completed = False
    erase_status: dict[int, int] = {}
    program_status: list[int] = []
    stub_elapsed = 0.0
    mismatches: list[tuple[int, int, int]] = []
    vims_ctl_prev = None

    def run(mode: int, address: int, count: int = 0) -> dict:
        nonlocal flash_started, stub_completed, stub_elapsed
        flash_started = True
        result = _run_flash_stub(tap, mode, address, count, timeout_s)
        stub_elapsed += result["elapsed"]
        if result["flag"] not in (FLASH_PROG_MAGIC, FLASH_PROG_ERROR):
            raise RuntimeError(
                f"flash stub timed out after {timeout_s:g}s at "
                f"0x{address:08x}; CPU will remain halted and SRAM command "
                "data will be preserved")
        stub_completed = True
        return result

    try:
        _check_flash_target(tap)

        cpu_state = _save_cpu_state(tap)
        sram_backup = mem_read_block(tap, SRAM_TEST_START,
                                     FLASH_PROG_SCRATCH_WORDS)
        buffer_backup = mem_read_block(tap, FLASH_PROG_BUFFER, buffer_words)
        state_saved = True

        _quiesce(tap)
        vims_ctl_prev = _vims_mode_off(tap)
        mem_write_block(tap, SRAM_BASE, FLASH_PROG_WORDS)
        mark("cpu_state")

        for sector in sectors:
            t = time.monotonic()
            result = run(FLASH_PROG_MODE_ERASE, sector)
            t_done = time.monotonic()
            timings["erase"] += result["elapsed"]
            timings["cpu_state"] += max(0.0, t_done - t - result["elapsed"])
            t_phase = t_done
            erase_status[sector] = result["status"]
            if result["status"] != 0:
                raise RuntimeError(
                    f"ROM FlashSectorErase(0x{sector:08x}) failed with "
                    f"status 0x{result['status']:08x}")

        for address, data in chunks:
            t = time.monotonic()
            words = [int.from_bytes(data[i:i + 4], "little")
                     for i in range(0, len(data), 4)]
            mem_write_block(tap, FLASH_PROG_BUFFER, words)
            timings["staging"] += time.monotonic() - t

            t = time.monotonic()
            result = run(FLASH_PROG_MODE_PROGRAM, address, len(data))
            t_done = time.monotonic()
            timings["program_stub"] += result["elapsed"]
            timings["cpu_state"] += max(0.0, t_done - t - result["elapsed"])
            t_phase = t_done
            program_status.append(result["status"])
            if result["status"] != 0:
                raise RuntimeError(
                    f"ROM FlashProgram(0x{address:08x}, {len(data)} bytes) "
                    f"failed with status 0x{result['status']:08x}")

        t = time.monotonic()
        mismatches = _verify_segments(tap, segments)
        timings["verify"] += time.monotonic() - t
        t_phase = time.monotonic()
    finally:
        t = time.monotonic()
        if state_saved and (not flash_started or stub_completed):
            mem_write_block(tap, SRAM_TEST_START, sram_backup)
            mem_write_block(tap, FLASH_PROG_BUFFER, buffer_backup)
            _restore_cpu_state(tap, cpu_state)
        if vims_ctl_prev is not None:
            _vims_restore(tap, vims_ctl_prev)
        if halted_here and not flash_started:
            cpu_resume(tap)
        timings["cpu_state"] += time.monotonic() - t

    elapsed = time.monotonic() - started
    timings["total"] = elapsed
    return {
        "segments": [(segment.address, segment.length) for segment in segments],
        "sectors": sectors,
        "erase_status": erase_status,
        "program_status": program_status,
        "program_runs": len(program_status),
        "bytes": total,
        "verify_match": not mismatches,
        "mismatches": mismatches[:16],
        "stub_elapsed": stub_elapsed,
        "elapsed": elapsed,
        "timings": timings,
        "left_halted": True,
    }


__all__ = [
    "FLASH_TEST_ADDRESS",
    "FLASH_TEST_SECTOR_SIZE",
    "FLASH_TEST_SECTORS_REG",
    "FLASH_TEST_EXPECTED_SECTORS",
    "FLASH_TEST_ERASE_API_PTR",
    "FLASH_TEST_PROGRAM_API_PTR",
    "FLASH_TEST_RESULT",
    "FLASH_TEST_DONE",
    "FLASH_TEST_BUFFER",
    "FLASH_TEST_MAGIC",
    "FLASH_TEST_ERROR",
    "FLASH_TEST_DATA",
    "FLASH_TEST_PROG_WORDS",
    "FLASH_TEST_SRAM_WORDS",
    "FLASH_PROG_PARAMS",
    "FLASH_PROG_RESULT",
    "FLASH_PROG_DONE",
    "FLASH_PROG_BUFFER",
    "FLASH_PROG_CHUNK",
    "FLASH_PROG_MODE_ERASE",
    "FLASH_PROG_MODE_PROGRAM",
    "FLASH_PROG_MAGIC",
    "FLASH_PROG_ERROR",
    "FLASH_PROG_WORDS",
    "FLASH_PROG_SCRATCH_WORDS",
    "flash_test",
    "flash_write",
]
