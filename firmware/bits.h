/* SPDX-License-Identifier: MIT */

/*
 * Little-endian packed-bit helpers shared by the cJTAG engine and its PIO
 * path.  Bit 0 of byte 0 is the first bit on the wire.
 */
#ifndef PICO_CJTAG_BITS_H
#define PICO_CJTAG_BITS_H

#include <stdint.h>

static inline int bit_get(const uint8_t *buf, unsigned idx)
{
	if (!buf)
		return 0;
	return (buf[idx >> 3] >> (idx & 7)) & 1;
}

static inline void bit_put(uint8_t *buf, unsigned idx, int value)
{
	if (value)
		buf[idx >> 3] |= (uint8_t)(1u << (idx & 7));
	else
		buf[idx >> 3] &= (uint8_t)~(1u << (idx & 7));
}

#endif /* PICO_CJTAG_BITS_H */
