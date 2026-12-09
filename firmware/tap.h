/* SPDX-License-Identifier: MIT */

/*
 * Minimal IEEE 1149.1 TAP state machine model.
 *
 * The firmware tracks the TAP state so that the OScan2 cycle format can be
 * selected per clock (three-clock packets in IR/DR shift, one clock
 * elsewhere).  The host mirrors the same model; both must agree at every
 * command boundary.
 */
#ifndef PICO_CJTAG_TAP_H
#define PICO_CJTAG_TAP_H

#include <stdbool.h>

enum tap_state {
	TAP_INVALID = -1,
	TAP_RESET = 0,
	TAP_IDLE,
	TAP_DRSELECT,
	TAP_DRCAPTURE,
	TAP_DRSHIFT,
	TAP_DREXIT1,
	TAP_DRPAUSE,
	TAP_DREXIT2,
	TAP_DRUPDATE,
	TAP_IRSELECT,
	TAP_IRCAPTURE,
	TAP_IRSHIFT,
	TAP_IREXIT1,
	TAP_IRPAUSE,
	TAP_IREXIT2,
	TAP_IRUPDATE,
};

/* Next state for a single TCKC with the given TMS value. */
enum tap_state tap_state_transition(enum tap_state state, int tms);

/* True for the two shift states, where the cJTAG scan packet carries data. */
bool tap_state_is_shift(enum tap_state state);

const char *tap_state_name(enum tap_state state);

/* Accepts "IDLE", "DRSHIFT", "RUN/IDLE", "TEST-LOGIC-RESET", ... */
enum tap_state tap_state_by_name(const char *name);

#endif /* PICO_CJTAG_TAP_H */
