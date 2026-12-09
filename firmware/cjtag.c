/* SPDX-License-Identifier: MIT */

#include "cjtag.h"

#include "bits.h"
#include "cjtag_pio.h"

#include "hardware/clocks.h"
#include "hardware/gpio.h"
#include "hardware/structs/sio.h"
#include "pico/platform.h"
#include "pico/stdlib.h"


#define TCKC_MASK (1u << CJTAG_TCKC_PIN)
#define TMSC_MASK (1u << CJTAG_TMSC_PIN)

/* IEEE 1149.7 Rule 10.4.2 c: minimum TMSC edge separation in an escape. */
#define CJTAG_ESCAPE_GUARD_US 5

#define CJTAG_MIN_SPEED_KHZ 10
#define CJTAG_MAX_SPEED_KHZ 10000
#define CJTAG_DEFAULT_SPEED_KHZ 5000

static enum cjtag_scfmt cjtag_fmt = CJTAG_JSCAN0;
static enum tap_state cjtag_state = TAP_RESET;
static uint32_t cjtag_speed_khz = CJTAG_DEFAULT_SPEED_KHZ;
static uint32_t half_period_cycles;

static inline void tckc_write(int value)
{
	if (value)
		sio_hw->gpio_set = TCKC_MASK;
	else
		sio_hw->gpio_clr = TCKC_MASK;
}

/*
 * Set the TMSC output latch first, then enable the driver.  Doing it in the
 * other order would briefly drive the previous/undefined level.
 */
static inline void tmsc_drive(int value)
{
	if (value)
		sio_hw->gpio_set = TMSC_MASK;
	else
		sio_hw->gpio_clr = TMSC_MASK;
	sio_hw->gpio_oe_set = TMSC_MASK;
}

static inline void tmsc_release(void)
{
	sio_hw->gpio_oe_clr = TMSC_MASK;
}

static inline int tmsc_read(void)
{
	return (sio_hw->gpio_in & TMSC_MASK) ? 1 : 0;
}

static inline void half_delay(void)
{
	busy_wait_at_least_cycles(half_period_cycles);
}

/* ------------------------------------------------------------------ */
/* Cycle formats                                                       */
/* ------------------------------------------------------------------ */

/* Classic IEEE 1149.1: one TCKC pulse carrying TMS and TDI. */
static int jtag_cycle(int tms, int tdi, int *tdo)
{
	/* On the 2-wire pinout TMSC only carries TMS here; there is no TDI. */
	(void)tdi;
	tckc_write(0);
	tmsc_drive(tms);
	half_delay();
	tckc_write(1);
	/* TDO has been stable since the previous falling edge. */
	if (tdo)
		*tdo = tmsc_read();
	half_delay();
	tckc_write(0);
	return 0;
}

/*
 * cJTAG scan packet.  Unless tms_only, the packet is three TCKC pulses:
 *   1. TMSC = nTDI (TDI inverted)
 *   2. TMSC = TMS
 *   3. TMSC released, target drives TDO, sampled while TCKC is low
 * tms_only is the OScan2 non-shift form: a single pulse carrying TMS.
 */
static int cjtag_packet_cycle(int tms, int tdi, bool tms_only, int *tdo)
{
	if (tms_only) {
		tckc_write(0);
		tmsc_drive(tms);
		half_delay();
		tckc_write(1);
		half_delay();
		tckc_write(0);
		return 0;
	}

	/* Phase 1: nTDI */
	tckc_write(0);
	tmsc_drive(!tdi);
	half_delay();
	tckc_write(1);
	half_delay();

	/* Phase 2: TMS */
	tckc_write(0);
	tmsc_drive(tms);
	half_delay();
	tckc_write(1);
	half_delay();

	/* Phase 3: TDO */
	tmsc_release();
	tckc_write(0);
	half_delay();
	if (tdo)
		*tdo = tmsc_read();
	tckc_write(1);
	half_delay();
	tckc_write(0);
	return 0;
}

static int do_cycle(int tms, int tdi, int *tdo, bool update_state)
{
	enum tap_state before = cjtag_state;
	int value = 0;

	if (cjtag_fmt == CJTAG_JSCAN0 || cjtag_fmt == CJTAG_JSCAN3) {
		jtag_cycle(tms, tdi, &value);
	} else {
		bool tms_only = (cjtag_fmt == CJTAG_OSCAN2) &&
				!tap_state_is_shift(before);
		cjtag_packet_cycle(tms, tdi, tms_only, &value);
	}

	if (update_state)
		cjtag_state = tap_state_transition(before, tms);

	if (tdo)
		*tdo = value;
	return value;
}

/* ------------------------------------------------------------------ */
/* Public API                                                          */
/* ------------------------------------------------------------------ */

void cjtag_init(void)
{
	gpio_init(CJTAG_TCKC_PIN);
	gpio_set_dir(CJTAG_TCKC_PIN, GPIO_OUT);
	gpio_put(CJTAG_TCKC_PIN, 0);

	gpio_init(CJTAG_TMSC_PIN);
	gpio_set_dir(CJTAG_TMSC_PIN, GPIO_IN);
	gpio_pull_up(CJTAG_TMSC_PIN);
	sio_hw->gpio_oe_clr = TMSC_MASK;

	cjtag_set_speed_khz(CJTAG_DEFAULT_SPEED_KHZ);
	cjtag_pio_init();
}

void cjtag_set_speed_khz(uint32_t khz)
{
	if (khz < CJTAG_MIN_SPEED_KHZ)
		khz = CJTAG_MIN_SPEED_KHZ;
	if (khz > CJTAG_MAX_SPEED_KHZ)
		khz = CJTAG_MAX_SPEED_KHZ;

	cjtag_speed_khz = khz;

	uint32_t sys_hz = clock_get_hz(clk_sys);
	/* khz is in kilohertz, so one TCKC period is sys_hz / (khz * 1000)
	 * cycles and a half period is half of that. */
	uint32_t cycles = sys_hz / (2u * khz * 1000u);
	if (cycles < 6)
		cycles = 6;
	half_period_cycles = cycles;
	cjtag_pio_set_speed_khz(cjtag_speed_khz);
}

uint32_t cjtag_get_speed_khz(void)
{
	return cjtag_speed_khz;
}

void cjtag_set_format(enum cjtag_scfmt fmt)
{
	cjtag_fmt = fmt;
}

enum cjtag_scfmt cjtag_get_format(void)
{
	return cjtag_fmt;
}

bool cjtag_format_is_advanced(void)
{
	return cjtag_fmt > CJTAG_JSCAN3;
}

enum tap_state cjtag_get_state(void)
{
	return cjtag_state;
}

void cjtag_set_state(enum tap_state state)
{
	cjtag_state = state;
}

int cjtag_raw_cycle(int tms, int tdi)
{
	return do_cycle(tms, tdi, NULL, false);
}

int cjtag_slow_cycle(int tms)
{
	return jtag_cycle(tms, 0, NULL);
}

/*
 * KEEPER probe (SEGGER KB "KEEPER logic"): a cJTAG target takes over TMSC on
 * the rising edge of TCKC and holds the last level driven on the falling
 * edge.  Drive a level while TCKC is low, clock high, release, then sample.
 * Without a live target the RP2040 pull-up wins and the value returns to 1.
 */
int cjtag_keeper_probe(int level)
{
	tckc_write(0);
	tmsc_drive(level);
	half_delay();
	tckc_write(1);
	half_delay();
	tmsc_release();
	half_delay();
	half_delay();
	int value = tmsc_read();
	tckc_write(0);
	return value;
}

void cjtag_move(const uint8_t *bits, unsigned nbits)
{
	if (cjtag_fmt == CJTAG_OSCAN1 && nbits > 0) {
		int r = cjtag_pio_move_oscan1(bits, nbits);
		if (r > 0) {
			for (unsigned i = 0; i < nbits; i++)
				cjtag_state = tap_state_transition(cjtag_state, bit_get(bits, i));
		}
		cjtag_pio_release();
		if (r != 0)
			return; /* r < 0: mid-transfer failure, state uncertain. */
		/* r == 0: PIO unavailable/not started; fall through to bit-bang. */
	}

	for (unsigned i = 0; i < nbits; i++)
		do_cycle(bit_get(bits, i), 0, NULL, true);
}

void cjtag_scan(const uint8_t *tdi, uint8_t *tdo, unsigned nbits)
{
	if (cjtag_fmt == CJTAG_OSCAN1 && tap_state_is_shift(cjtag_state) && nbits > 0) {
		int r = cjtag_pio_scan_oscan1(tdi, tdo, nbits);
		if (r > 0)
			cjtag_state = tap_state_transition(cjtag_state, 1); /* last bit TMS=1 */
		cjtag_pio_release();
		if (r != 0)
			return;
		/* r == 0: fall through to bit-bang. */
	}

	for (unsigned i = 0; i < nbits; i++) {
		/*
		 * The last bit carries TMS = 1 so the target leaves the shift
		 * state on the same cJTAG packet that shifts the final data bit.
		 * Sending the exit as a separate packet would clock one extra
		 * data bit into IR/DR before the state change: reads still look
		 * correct (TDO is sampled before the extra bit) but every write
		 * is shifted right by one and never latches.
		 */
		int tms = (i + 1 == nbits) ? 1 : 0;
		int value = do_cycle(tms, bit_get(tdi, i), NULL, true);
		bit_put(tdo, i, value);
	}
}

static int scan_batch_pio_oscan1(const uint8_t *tdi, uint8_t *tdo,
				 unsigned nbits, unsigned count)
{
	unsigned nbytes = (nbits + 7) / 8;

	for (unsigned p = 0; p < count; p++) {
		const uint8_t *src = tdi + p * nbytes;
		uint8_t *dst = tdo + p * nbytes;

		if (!cjtag_pio_scan_oscan1(src, dst, nbits)) {
			cjtag_pio_release();
			return (p == 0) ? 0 : -1;
		}
		/* PIO emitted the final bit with TMS=1; update tracked TAP state. */
		cjtag_state = tap_state_transition(cjtag_state, 1);

		/* Release PIO pins before bit-banged inter-packet moves. */
		cjtag_pio_release();

		if (p + 1 == count)
			break;

		/* Finish DR update for this packet, then re-enter DRSHIFT.
		 * Matches existing bit-bang batch semantics (DR batch). */
		do_cycle(1, 0, NULL, true);  /* DREXIT1  -> DRUPDATE  */
		do_cycle(0, 0, NULL, true);  /* DRUPDATE -> IDLE      */
		do_cycle(1, 0, NULL, true);  /* IDLE     -> DRSELECT  */
		do_cycle(0, 0, NULL, true);  /* DRSELECT -> DRCAPTURE */
		do_cycle(0, 0, NULL, true);  /* DRCAPTURE-> DRSHIFT   */
	}

	return 1;
}

void cjtag_scan_batch(const uint8_t *tdi, uint8_t *tdo,
		      unsigned nbits, unsigned count)
{
	unsigned nbytes = (nbits + 7) / 8;

	/* Prototype: PIO acceleration only for OScan1 shift scans. */
	if (cjtag_fmt == CJTAG_OSCAN1 && tap_state_is_shift(cjtag_state)) {
		int r = scan_batch_pio_oscan1(tdi, tdo, nbits, count);
		if (r != 0) {
			/* r < 0: mid-batch failure, state uncertain. */
			if (r < 0)
				cjtag_idle_pins();
			return;
		}
		/* r == 0: no packets completed, safe to fall through to bit-bang. */
	}

	for (unsigned p = 0; p < count; p++) {
		const uint8_t *src = tdi + p * nbytes;
		uint8_t *dst = tdo + p * nbytes;

		for (unsigned i = 0; i < nbits; i++) {
			int tms = (i + 1 == nbits) ? 1 : 0;
			int value = do_cycle(tms, bit_get(src, i), NULL, true);
			bit_put(dst, i, value);
		}

		if (p + 1 == count)
			break;

		/* Finish the DR update for this packet, then re-enter DRSHIFT
		 * for the next one.  Without the DRUPDATE the AP/DP access
		 * would not actually happen. */
		do_cycle(1, 0, NULL, true);  /* DREXIT1  -> DRUPDATE  */
		do_cycle(0, 0, NULL, true);  /* DRUPDATE -> IDLE      */
		do_cycle(1, 0, NULL, true);  /* IDLE     -> DRSELECT  */
		do_cycle(0, 0, NULL, true);  /* DRSELECT -> DRCAPTURE */
		do_cycle(0, 0, NULL, true);  /* DRCAPTURE-> DRSHIFT   */
	}
}

void cjtag_runtest(unsigned cycles)
{
	for (unsigned i = 0; i < cycles; i++)
		do_cycle(0, 0, NULL, true);
}

void cjtag_escape(unsigned edges)
{
	int tmsc = 1;

	/* Enter idle from either direction. */
	tckc_write(0);
	tmsc_drive(tmsc);
	half_delay();

	/* Keep TCKC high for the whole escape. */
	tckc_write(1);
	busy_wait_us(CJTAG_ESCAPE_GUARD_US);

	for (unsigned i = 0; i < edges; i++) {
		tmsc = !tmsc;
		tmsc_drive(tmsc);
		busy_wait_us(CJTAG_ESCAPE_GUARD_US);
	}

	tckc_write(0);

	if (edges >= 8) {
		/* Reset escape returns the target to JScan0 and TLR. */
		cjtag_state = TAP_RESET;
		cjtag_fmt = CJTAG_JSCAN0;
	}
}

void cjtag_idle_pins(void)
{
	tckc_write(0);
	tmsc_release();
}

void cjtag_read_pins(int *tckc, int *tmsc)
{
	if (tckc)
		*tckc = (sio_hw->gpio_in & TCKC_MASK) ? 1 : 0;
	if (tmsc)
		*tmsc = tmsc_read();
}
