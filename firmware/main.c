/* SPDX-License-Identifier: MIT */

/*
 * cjtagctl: IEEE 1149.7 (cJTAG) two-wire engine on a Raspberry Pi Pico.
 *
 * The firmware is deliberately a thin engine: it owns the GPIO timing, the
 * cJTAG scan-packet formats and the TAP state, and exposes small primitives
 * over USB CDC.  All protocol decisions (TAP.7 control levels, check packets,
 * ICEPick routing) live in the Python host so they can be iterated without
 * reflashing.
 */
#include "pico/stdlib.h"

#include "cjtag.h"
#include "cli.h"

int main(void)
{
	stdio_init_all();
	cjtag_init();
	cli_run();
}
