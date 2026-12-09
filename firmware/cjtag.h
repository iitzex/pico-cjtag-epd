/* SPDX-License-Identifier: MIT */

/*
 * IEEE 1149.7 (cJTAG) two-wire engine for the RP2040.
 *
 * Wiring (fixed):
 *   GP28 -> TCKC  (always driven by the probe)
 *   GP29 <-> TMSC (bidirectional, driven by the probe or by the target)
 *   GND  -> GND
 *
 * Timing model: a logical "cycle" is one IEEE 1149.1 clock.  In JScan0 a
 * logical cycle is one TCKC pulse.  In OScan1 it is always three TCKC
 * pulses (nTDI, TMS, TDO).  In OScan2 it is one pulse outside the IR/DR
 * shift states and three pulses inside them.
 */
#ifndef PICO_CJTAG_CJTAG_H
#define PICO_CJTAG_CJTAG_H

#include <stdbool.h>
#include <stdint.h>

#include "tap.h"

#define CJTAG_TCKC_PIN 28
#define CJTAG_TMSC_PIN 29

/* Largest scan/move accepted in a single command. */
#define CJTAG_MAX_BITS 4096

enum cjtag_scfmt {
	CJTAG_JSCAN0 = 0,
	CJTAG_JSCAN3 = 3,
	CJTAG_OSCAN1 = 9,
	CJTAG_OSCAN2 = 10,
};

void cjtag_init(void);

/* TCKC frequency in kHz.  The actual clock is approximate; see README. */
void cjtag_set_speed_khz(uint32_t khz);
uint32_t cjtag_get_speed_khz(void);

void cjtag_set_format(enum cjtag_scfmt fmt);
enum cjtag_scfmt cjtag_get_format(void);
bool cjtag_format_is_advanced(void);

enum tap_state cjtag_get_state(void);
void cjtag_set_state(enum tap_state state);

/*
 * Emit one logical cycle without touching the tracked TAP state.  The cycle
 * format still depends on the current state (OScan2).  Used for check
 * packets, whose TMSC bits are protocol data rather than TAP transitions.
 */
int cjtag_raw_cycle(int tms, int tdi);

/*
 * Emit one plain single-TCKC cycle regardless of the scan format, without
 * touching the tracked TAP state.  A cJTAG check packet is counted in raw
 * TCKC clocks (the target is in check-process-active mode and treats every
 * clock as a check-packet bit), so it must not be sent as OScan1/OScan2
 * scan packets.  OpenOCD clocks it through the JScan0 cycle for this reason.
 */
int cjtag_slow_cycle(int tms);

/*
 * KEEPER probe: drive TMSC to `level` with TCKC low, clock TCKC high, then
 * release TMSC and sample it.  A live cJTAG target holds the level via its
 * KEEPER logic; with nothing attached the pull-up wins (level 0 reads back
 * as 1).
 */
int cjtag_keeper_probe(int level);

/* Move along a TMS sequence, LSB-first, one bit per logical cycle. */
void cjtag_move(const uint8_t *bits, unsigned nbits);

/* Shift nbits through TDI/TDO.  Requires the tracked state to be a shift
 * state.  The last bit drives TMS = 1, so the scan ends in IR-/DREXIT1
 * (the caller must then finish the state move).  tdo is filled LSB-first
 * and may be NULL. */
void cjtag_scan(const uint8_t *tdi, uint8_t *tdo, unsigned nbits);

/*
 * Run `count` consecutive DR scans of `nbits` each in one call, without
 * going back through the USB command layer.  Every scan except the last is
 * followed by DREXIT1 -> DRUPDATE -> IDLE -> DRSELECT -> DRCAPTURE ->
 * DRSHIFT so the DR update (the actual AP/DP access) happens between
 * packets, then the TAP re-enters the shift state.  The final packet leaves
 * the TAP in DREXIT1 exactly like cjtag_scan(), so the caller still emits
 * the closing state move.  tdi/tdo hold `count` packets of ceil(nbits/8)
 * bytes each, packed LSB-first.
 */
void cjtag_scan_batch(const uint8_t *tdi, uint8_t *tdo,
		      unsigned nbits, unsigned count);

/* Clock n logical cycles with TMS = 0 in the current state. */
void cjtag_runtest(unsigned cycles);

/*
 * Escape sequence: hold TCKC high and toggle TMSC `edges` times with the
 * IEEE 1149.7 guard interval between edges.  Returns with TCKC low.
 * For edges >= 8 the target resets, so the tracked state becomes RESET and
 * the scan format returns to JScan0.
 */
void cjtag_escape(unsigned edges);

/* Put the pins in their idle state: TCKC low, TMSC released. */
void cjtag_idle_pins(void);

/* Sample the current pin levels, mostly for wiring checks. */
void cjtag_read_pins(int *tckc, int *tmsc);

#endif /* PICO_CJTAG_CJTAG_H */
