/* SPDX-License-Identifier: MIT */

#include "tap.h"

#include <ctype.h>
#include <stddef.h>

/*
 * IEEE 1149.1 state transitions.  Index 0 is the next state for TMS = 0,
 * index 1 for TMS = 1.
 */
static const enum tap_state tap_next[TAP_IRUPDATE + 1][2] = {
	[TAP_RESET] = { TAP_IDLE, TAP_RESET },
	[TAP_IDLE] = { TAP_IDLE, TAP_DRSELECT },
	[TAP_DRSELECT] = { TAP_DRCAPTURE, TAP_IRSELECT },
	[TAP_DRCAPTURE] = { TAP_DRSHIFT, TAP_DREXIT1 },
	[TAP_DRSHIFT] = { TAP_DRSHIFT, TAP_DREXIT1 },
	[TAP_DREXIT1] = { TAP_DRPAUSE, TAP_DRUPDATE },
	[TAP_DRPAUSE] = { TAP_DRPAUSE, TAP_DREXIT2 },
	[TAP_DREXIT2] = { TAP_DRSHIFT, TAP_DRUPDATE },
	[TAP_DRUPDATE] = { TAP_IDLE, TAP_DRSELECT },
	[TAP_IRSELECT] = { TAP_IRCAPTURE, TAP_RESET },
	[TAP_IRCAPTURE] = { TAP_IRSHIFT, TAP_IREXIT1 },
	[TAP_IRSHIFT] = { TAP_IRSHIFT, TAP_IREXIT1 },
	[TAP_IREXIT1] = { TAP_IRPAUSE, TAP_IRUPDATE },
	[TAP_IRPAUSE] = { TAP_IRPAUSE, TAP_IREXIT2 },
	[TAP_IREXIT2] = { TAP_IRSHIFT, TAP_IRUPDATE },
	[TAP_IRUPDATE] = { TAP_IDLE, TAP_DRSELECT },
};

enum tap_state tap_state_transition(enum tap_state state, int tms)
{
	if (state < TAP_RESET || state > TAP_IRUPDATE)
		return TAP_INVALID;
	return tap_next[state][tms ? 1 : 0];
}

bool tap_state_is_shift(enum tap_state state)
{
	return state == TAP_DRSHIFT || state == TAP_IRSHIFT;
}

static const char *const tap_names[] = {
	[TAP_RESET] = "RESET",
	[TAP_IDLE] = "IDLE",
	[TAP_DRSELECT] = "DRSELECT",
	[TAP_DRCAPTURE] = "DRCAPTURE",
	[TAP_DRSHIFT] = "DRSHIFT",
	[TAP_DREXIT1] = "DREXIT1",
	[TAP_DRPAUSE] = "DRPAUSE",
	[TAP_DREXIT2] = "DREXIT2",
	[TAP_DRUPDATE] = "DRUPDATE",
	[TAP_IRSELECT] = "IRSELECT",
	[TAP_IRCAPTURE] = "IRCAPTURE",
	[TAP_IRSHIFT] = "IRSHIFT",
	[TAP_IREXIT1] = "IREXIT1",
	[TAP_IRPAUSE] = "IRPAUSE",
	[TAP_IREXIT2] = "IREXIT2",
	[TAP_IRUPDATE] = "IRUPDATE",
};

const char *tap_state_name(enum tap_state state)
{
	if (state < TAP_RESET || state > TAP_IRUPDATE)
		return "INVALID";
	return tap_names[state];
}

/* Compare with '-' and '/' ignored and case folded. */
static bool name_matches(const char *a, const char *b)
{
	for (;;) {
		while (*a == '-' || *a == '/')
			a++;
		while (*b == '-' || *b == '/')
			b++;
		if (*a == '\0' && *b == '\0')
			return true;
		if (tolower((unsigned char)*a) != tolower((unsigned char)*b))
			return false;
		if (*a == '\0')
			return false;
		a++;
		b++;
	}
}

enum tap_state tap_state_by_name(const char *name)
{
	if (!name)
		return TAP_INVALID;

	for (int i = TAP_RESET; i <= TAP_IRUPDATE; i++) {
		if (name_matches(name, tap_names[i]))
			return (enum tap_state)i;
	}

	/* Common aliases. */
	if (name_matches(name, "RUN/IDLE"))
		return TAP_IDLE;
	if (name_matches(name, "TEST-LOGIC-RESET") || name_matches(name, "TLR"))
		return TAP_RESET;
	if (name_matches(name, "TEST/IDLE"))
		return TAP_IDLE;

	return TAP_INVALID;
}
