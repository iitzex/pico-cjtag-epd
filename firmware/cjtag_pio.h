/* SPDX-License-Identifier: MIT */

#ifndef PICO_CJTAG_PIO_H
#define PICO_CJTAG_PIO_H

#include <stdint.h>

void cjtag_pio_init(void);
void cjtag_pio_set_speed_khz(uint32_t khz);
/* Clock nbits OScan1 packets. tdi/tms/tdo are LSB-first bit buffers.
 * NULL tdi/tms means all zeros. NULL tdo discards.
 * Caller updates TAP state.
 * Return: 1 ok, 0 not started (safe fallback), -1 mid-transfer failure. */
int cjtag_pio_scan_oscan1(const uint8_t *tdi, uint8_t *tdo, unsigned nbits);
int cjtag_pio_move_oscan1(const uint8_t *tms, unsigned nbits);
/* Restore pins to idle GPIO/SIO state (TCKC low, TMSC released). */
void cjtag_pio_release(void);

#endif
