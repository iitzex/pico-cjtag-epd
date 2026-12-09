# SPDX-License-Identifier: MIT
"""TI ICEPick-C routing and ARM Cortex-M DAP access.

After the TI bring-up the scan chain is ``[CPU ir4][ICEPick ir6]`` with the
ICEPick in bypass.  This module connects the ICEPick, adds the Cortex-M TAP,
and provides the DP/AP register access used by the memory and core layers.
"""

from __future__ import annotations

import time

from .bits import bits_to_int, int_to_bits
from .bringup import cc26x0_bringup
from .link import PicoLink
from .tap import TapController

JRC_IR_BITS = 6
CPU_IR_BITS = 4

ICEPICK_IR_ROUTER = 0x02
ICEPICK_IR_CONNECT = 0x07
# Mainline OpenOCD selects bypass with 0x00 for ICEPick-C (probe-rs uses 0x3F).
ICEPICK_IR_BYPASS = 0x00
ICEPICK_ROUTER_BITS = 32

# ARM Debug Interface v5 JTAG-DP opcodes (4-bit CPU IR).
CPU_IR_ABORT = 0x8
CPU_IR_DPACC = 0xA
CPU_IR_APACC = 0xB
CPU_IR_IDCODE = 0xE
CPU_IR_BYPASS = 0xF

# After routing the chain is [CPU ir4][ICEPick ir6]; the ICEPick stays bypass.
CHAIN_IR_BITS = CPU_IR_BITS + JRC_IR_BITS
# DPACC/APACC are 35-bit packets; the ICEPick bypass adds one bit after them.
DAP_DR_BITS = 35 + 1

DP_CTRL_STAT = 1
DP_SELECT = 2
DP_RDBUFF = 3

AP_IDR_ADDR = 3
AP_IDR_BANKSEL = 0xF

# AHB-AP access port; used as the default for select_ap().
AHB_AP_APSEL = 0

CDBGPWRUPREQ = 1 << 28
CSYSPWRUPREQ = 1 << 30
# Write-one-to-clear sticky bits: WDATAERR, STICKYERR, STICKYCMP, STICKYORUN.
CTRL_STAT_CLEAR = (1 << 7) | (1 << 5) | (1 << 4) | (1 << 1)


def icepick_router_value(rw: int, block: int, register: int, payload: int) -> int:
    """ICEPick-C ROUTER DR: (rw<<31) | (block<<28) | (reg<<24) | payload[23:0]."""
    return (((rw & 0x1) << 31) | ((block & 0x7) << 28) |
            ((register & 0xF) << 24) | (payload & 0xFFFFFF))


def icepick_connect(tap: TapController, connect: bool = True) -> int:
    """Enter (key 0x89) or leave (key 0x86) the ICEPick connected state."""
    key = 0x89 if connect else 0x86
    tap.irscan(ICEPICK_IR_CONNECT, JRC_IR_BITS, end="IRPAUSE")
    return tap.drscan(key, 8, end="DRPAUSE")


def icepick_router(tap: TapController, rw: int, block: int, register: int,
                   payload: int) -> int:
    """Issue one ICEPick-C ROUTER write/read, returning the previous value."""
    value = icepick_router_value(rw, block, register, payload)
    tap.irscan(ICEPICK_IR_ROUTER, JRC_IR_BITS, end="IRPAUSE")
    return tap.drscan(value, ICEPICK_ROUTER_BITS, end="DRPAUSE")


def cc26x0_route(link: PicoLink, tap: TapController, fmt: str = "oscan2",
                 speed_khz: int = 1000, settle_us: int = 1000,
                 reset_first: bool = True, port: int = 0,
                 verbose: bool = True):
    """Bring up cJTAG, connect ICEPick-C and add one TAP (CPU) to the chain.

    This is the equivalent of OpenOCD's icepick_c_tapenable + the CC26x0
    cJTAG bring-up.  It must be redone after a target reset: the ICEPick stops
    routing the CPU TAP once RESET is entered.
    """
    def note(text: str):
        if verbose:
            print(f"[route] {text}")

    # Re-routing means a new TAP was added: any DP SELECT / AP CSW left over
    # from a previous session no longer describes the bus.
    tap.invalidate_dap()

    cc26x0_bringup(link, tap, fmt, speed_khz, settle_us,
                   reset_first=reset_first, verbose=verbose)

    note("ICEPick CONNECT (key 0x89)")
    icepick_connect(tap, True)

    note("ICEPick setup (block 0, register 1)")
    icepick_router(tap, 1, 0x0, 0x1, 0x001000)

    if 0 <= port < 16:
        block, tapnum = 0x2, port
    elif 16 <= port < 32:
        block, tapnum = 0x1, port - 16
    else:
        raise ValueError("ICEPick port must be 0..31")

    note(f"ICEPick tapenable port {port} (block {block})")
    icepick_router(tap, 1, block, tapnum, 0x110048)
    icepick_router(tap, 1, block, tapnum, 0x112048)
    icepick_router(tap, 1, block, tapnum, 0x112148)

    note("ICEPick bypass + 10 clocks")
    tap.irscan(ICEPICK_IR_BYPASS, JRC_IR_BITS, end="IDLE")
    link.clocks(10)


def cpu_irscan(tap: TapController, value: int) -> int:
    """Load a 4-bit CPU instruction while keeping the ICEPick in bypass."""
    value &= 0xF
    if tap.cpu_ir == value:
        return value | (ICEPICK_IR_BYPASS << CPU_IR_BITS)
    combined = value | (ICEPICK_IR_BYPASS << CPU_IR_BITS)
    out = tap.irscan(combined, CHAIN_IR_BITS, end="IDLE")
    tap.cpu_ir = value
    return out


def read_cpu_idcode(tap: TapController) -> int:
    """Read the Cortex-M DAP IDCODE (expected 0x4BA00477 on CC26x0)."""
    cpu_irscan(tap, CPU_IR_IDCODE)
    # CPU IDCODE (32 bits) + ICEPick bypass (1 bit).
    return tap.drscan(0, 32 + 1, end="IDLE") & 0xFFFFFFFF


# One Q script allows at most 32 M/S ops (firmware CJTAG_MAX_SCRIPT_OPS).
# Every DAP packet costs 3 ops (move to DRSHIFT, scan, move to IDLE).
# Loading IR costs 3 ops (move to IRSHIFT, scan, move to IDLE).
Q_SCRIPT_MAX_OPS = 32
Q_SCRIPT_MAX_PACKETS = (Q_SCRIPT_MAX_OPS - 3) // 3  # 9, when IR must be loaded


def ap_scan_script(tap: TapController, requests: list[int],
                   ir: int = CPU_IR_APACC) -> list[int]:
    """Load ``ir`` (if needed) and run DPACC/APACC packets in one Q script.

    Posted-read pipelining is preserved: packet N's TDO carries the result of
    packet N-1.  Returns the TDO word of every packet, in order.
    """
    if not requests:
        return []
    ir &= 0xF
    load_ir = tap.cpu_ir != ir
    # Q script budget: IR load uses 3 ops; each DR packet uses 3.
    max_packets = Q_SCRIPT_MAX_PACKETS if load_ir else (Q_SCRIPT_MAX_OPS // 3)
    if len(requests) > max_packets:
        raise ValueError(
            f"at most {max_packets} DAP packets fit in one Q script")

    ops: list[tuple[str, object]] = []
    if load_ir:
        combined = ir | (ICEPICK_IR_BYPASS << CPU_IR_BITS)
        ops.extend([
            ("move", "IRSHIFT"),
            ("scan", int_to_bits(combined, CHAIN_IR_BITS)),
            # Keep Update-IR -> IDLE -> DRSHIFT explicit so emitted TMS bits
            # match the legacy separate-command sequence.
            ("move", "IDLE"),
        ])
    for request in requests:
        ops.extend([
            ("move", "DRSHIFT"),
            ("scan", int_to_bits(request, DAP_DR_BITS)),
            ("move", "IDLE"),
        ])
    tdo = tap.script(ops)
    if load_ir:
        tap.cpu_ir = ir
    return [bits_to_int(bits) for bits in tdo[(1 if load_ir else 0):]]


def _dap_request(addr: int, data: int = 0, *, read: bool) -> int:
    """DPACC/APACC packet: data[34:3], A[3:2], RnW."""
    return ((data & 0xFFFFFFFF) << 3) | ((addr & 0x3) << 1) | (1 if read else 0)


def _dap_scan(tap: TapController, ir: int, value: int) -> int:
    """IR scan + DR scan + state moves as one firmware Q script."""
    return ap_scan_script(tap, [value], ir)[0]


def dp_write(tap: TapController, addr: int, data: int):
    """Write a DP register (addr is A[3:2])."""
    _dap_scan(tap, CPU_IR_DPACC, _dap_request(addr, data, read=False))
    if addr == DP_SELECT:
        tap.dp_select = data & 0xFFFFFFFF


def _dap_read_posted(tap: TapController, ir: int, addr: int) -> int:
    """Read a DP/AP register (posted result returned by the second scan)."""
    request = _dap_request(addr, read=True)
    raw = ap_scan_script(tap, [request, request], ir)[1]
    return (raw >> 3) & 0xFFFFFFFF


def dp_read(tap: TapController, addr: int) -> int:
    """Read a DP register. DP reads are pipelined (two DR scans, one script)."""
    return _dap_read_posted(tap, CPU_IR_DPACC, addr)


def ap_write(tap: TapController, addr: int, data: int):
    """Write an AP register (addr is A[3:2] within the selected bank)."""
    _dap_scan(tap, CPU_IR_APACC, _dap_request(addr, data, read=False))
    if addr == 0:
        # CSW is bank 0 offset 0; keep the cache honest if someone writes it
        # through the raw helper instead of write_ap_csw().
        if tap.dp_select is not None and ((tap.dp_select >> 4) & 0xF) == 0:
            tap.ap_csw[(tap.dp_select >> 24) & 0xFF] = data & 0xFFFFFFFF
        else:
            tap.ap_csw.clear()


def ap_read(tap: TapController, addr: int) -> int:
    """Read an AP register. AP reads are pipelined (two DR scans, one script)."""
    return _dap_read_posted(tap, CPU_IR_APACC, addr)


def dap_power_up(tap: TapController, settle_s: float = 0.05) -> int:
    """Request debug and system power and clear sticky errors.

    A previous session can leave STICKYERR set; while it is set every AP
    access returns zero, so clear it as part of power-up.  Power-up is also
    the point where a new target may have been reset, so drop the DP/AP
    register cache.
    """
    tap.invalidate_dap()
    dp_write(tap, DP_CTRL_STAT,
             CSYSPWRUPREQ | CDBGPWRUPREQ | CTRL_STAT_CLEAR)
    time.sleep(settle_s)
    return dp_read(tap, DP_CTRL_STAT)


def read_ap_idr(tap: TapController) -> int:
    """Power up, select AP 0, and read its IDR."""
    dap_power_up(tap)
    dp_write(tap, DP_SELECT, (AP_IDR_BANKSEL << 4) | 0)
    return ap_read(tap, AP_IDR_ADDR)


def dap_clear_sticky(tap: TapController) -> int:
    """Clear WDATAERR/STICKYERR and return CTRL/STAT.

    While STICKYERR is set the AHB-AP returns zero for every access, so this
    is needed after a failed bus access (for example a peripheral whose power
    domain is off).  The AP may have been reset by the same event, so the
    DP/AP register cache is dropped too.
    """
    tap.invalidate_dap()
    dp_write(tap, DP_CTRL_STAT,
             CSYSPWRUPREQ | CDBGPWRUPREQ | CTRL_STAT_CLEAR)
    time.sleep(0.005)
    return dp_read(tap, DP_CTRL_STAT)


def select_ap(tap: TapController, apsel: int = AHB_AP_APSEL,
              apbanksel: int = 0) -> int:
    """Select an access port and register bank via DP SELECT.

    The write is skipped when the cached SELECT already has this value, which
    is the common case inside a memory block or a register burst.
    """
    value = ((apsel & 0xFF) << 24) | ((apbanksel & 0xF) << 4)
    if tap.dp_select != value:
        dp_write(tap, DP_SELECT, value)
    return value


def prepare_ap_csw(tap: TapController, value: int) -> tuple[int, int, int] | None:
    """Return (apsel, value, request) when CSW needs writing, else None.

    Does not mutate cache or issue the request; caller must commit via
    ``commit_ap_csw()`` after the request is successfully sent.
    """
    value &= 0xFFFFFFFF
    csw_addr = 0  # MEM-AP CSW is A[3:2]=0
    if tap.dp_select is not None:
        apsel, bank = (tap.dp_select >> 24) & 0xFF, (tap.dp_select >> 4) & 0xF
        if bank == 0 and tap.ap_csw.get(apsel) == value:
            return None
        return (apsel, value, _ap_write_request(csw_addr, value))
    # Unknown bank/AP selection: don't cache.
    return (-1, value, _ap_write_request(csw_addr, value))


def commit_ap_csw(tap: TapController, apsel: int, value: int) -> None:
    """Record a CSW value as written for *apsel* (bank-0 context only)."""
    if apsel >= 0 and tap.dp_select is not None:
        _apsel, bank = (tap.dp_select >> 24) & 0xFF, (tap.dp_select >> 4) & 0xF
        if bank == 0 and _apsel == apsel:
            tap.ap_csw[apsel] = value & 0xFFFFFFFF
            return
    tap.ap_csw.clear()


def write_ap_csw(tap: TapController, value: int) -> None:
    """Write AHB-AP CSW unless the selected AP already has this value.

    CSW is bank 0 offset 0 and persists until the AP is reset, so repeating
    the same 0xA2000012 setting before every word is pure USB overhead.
    """
    pending = prepare_ap_csw(tap, value)
    if pending is None:
        return
    apsel, val, req = pending
    _dap_scan(tap, CPU_IR_APACC, req)
    commit_ap_csw(tap, apsel, val)


def _ap_write_request(addr: int, data: int) -> int:
    """APACC packet for a register write (addr is A[3:2])."""
    return _dap_request(addr, data, read=False)


def _ap_read_request(addr: int) -> int:
    """APACC packet for a register read (addr is A[3:2])."""
    return _dap_request(addr, read=True)


def _ap_write_once(tap: TapController, addr: int, data: int) -> int:
    return _dap_scan(tap, CPU_IR_APACC, _ap_write_request(addr, data))


def ap_scan_batch(tap: TapController, requests: list[int]) -> list[int]:
    """Run a batch of APACC packets in a single USB round trip.

    The caller must already have selected the access port.  Each request is
    a full APACC packet value (see ``_ap_write_request``); the return list
    holds the 36-bit TDO word for every request, preserving the posted-read
    pipelining (a read's data shows up in the next packet).
    """
    cpu_irscan(tap, CPU_IR_APACC)
    return tap.drscan_batch(requests, DAP_DR_BITS, end="IDLE")



__all__ = [
    "JRC_IR_BITS",
    "CPU_IR_BITS",
    "ICEPICK_IR_ROUTER",
    "ICEPICK_IR_CONNECT",
    "ICEPICK_IR_BYPASS",
    "ICEPICK_ROUTER_BITS",
    "CPU_IR_ABORT",
    "CPU_IR_DPACC",
    "CPU_IR_APACC",
    "CPU_IR_IDCODE",
    "CPU_IR_BYPASS",
    "CHAIN_IR_BITS",
    "DAP_DR_BITS",
    "DP_CTRL_STAT",
    "DP_SELECT",
    "DP_RDBUFF",
    "AP_IDR_ADDR",
    "AP_IDR_BANKSEL",
    "AHB_AP_APSEL",
    "CDBGPWRUPREQ",
    "CSYSPWRUPREQ",
    "CTRL_STAT_CLEAR",
    "Q_SCRIPT_MAX_OPS",
    "Q_SCRIPT_MAX_PACKETS",
    "icepick_router_value",
    "icepick_connect",
    "icepick_router",
    "cc26x0_route",
    "cpu_irscan",
    "read_cpu_idcode",
    "dp_write",
    "dp_read",
    "ap_write",
    "ap_read",
    "dap_power_up",
    "read_ap_idr",
    "dap_clear_sticky",
    "select_ap",
    "prepare_ap_csw",
    "commit_ap_csw",
    "write_ap_csw",
    "ap_scan_script",
    "ap_scan_batch",
]
