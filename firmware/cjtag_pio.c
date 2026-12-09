/* SPDX-License-Identifier: MIT */

#include "cjtag_pio.h"

#include "bits.h"
#include "cjtag.h"

#include "hardware/clocks.h"
#include "hardware/gpio.h"
#include "hardware/pio.h"
#include "pico/time.h"

#include "cjtag_oscan1.pio.h"

static PIO pio = pio0;
static uint sm = 0;
static int sm_claimed = -1;
static uint offset;
static bool program_loaded;
static bool active;
static uint32_t current_khz;

static void pins_to_gpio_idle(void)
{
	/* Leave bus in safe idle: TCKC low, TMSC released/input with pull-up. */
	if (program_loaded)
		pio_sm_set_enabled(pio, sm, false);
	gpio_set_function(CJTAG_TCKC_PIN, GPIO_FUNC_SIO);
	gpio_set_function(CJTAG_TMSC_PIN, GPIO_FUNC_SIO);
	gpio_put(CJTAG_TCKC_PIN, 0);
	gpio_set_dir(CJTAG_TCKC_PIN, GPIO_OUT);
	gpio_set_dir(CJTAG_TMSC_PIN, GPIO_IN);
	gpio_pull_up(CJTAG_TMSC_PIN);
	active = false;
}

void cjtag_pio_init(void)
{
	if (program_loaded)
		return;
	if (!pio_can_add_program(pio, &cjtag_oscan1_shift_program)) {
		pio = pio1;
	}
	if (!pio_can_add_program(pio, &cjtag_oscan1_shift_program))
		return;
	sm_claimed = (int)pio_claim_unused_sm(pio, false);
	if (sm_claimed < 0)
		return;
	sm = (uint)sm_claimed;
	offset = pio_add_program(pio, &cjtag_oscan1_shift_program);
	program_loaded = true;
	current_khz = 0;
	active = false;
}

void cjtag_pio_set_speed_khz(uint32_t khz)
{
	if (khz == current_khz)
		return;
	current_khz = khz;
	/* Reconfigure on next use. */
	if (program_loaded && active)
		pins_to_gpio_idle();
}

static bool configure_sm(uint32_t khz)
{
	if (!program_loaded)
		return false;
	pio_sm_config c = cjtag_oscan1_shift_program_get_default_config(offset);

	/* sideset = TCKC */
	sm_config_set_sideset_pins(&c, CJTAG_TCKC_PIN);
	/* OUT/SET/IN base = TMSC */
	sm_config_set_out_pins(&c, CJTAG_TMSC_PIN, 1);
	sm_config_set_set_pins(&c, CJTAG_TMSC_PIN, 1);
	sm_config_set_in_pins(&c, CJTAG_TMSC_PIN);

	/* OSR: shift right, no autopull (1 word per bit, bit0=nTDI bit1=TMS). */
	sm_config_set_out_shift(&c, true, false, 32);
	/* ISR: shift left, autopush, 1 bit per TDO sample (lands at bit 0). */
	sm_config_set_in_shift(&c, false, true, 1);

	/* 18 PIO cycles per scan bit = 6 TCKC half-periods (3 cycles/half-period).
	 * => PIO freq = 6 * khz * 1000. */
	uint32_t sys_hz = clock_get_hz(clk_sys);
	float div = (float)sys_hz / ((float)khz * 1000.0f * 6.0f);
	if (div < 1.0f)
		div = 1.0f;
	sm_config_set_clkdiv(&c, div);

	/* Initial pin states before handing to PIO. */
	pio_sm_set_pins_with_mask(pio, sm, 0, 1u << CJTAG_TCKC_PIN); /* TCKC low */
	pio_sm_set_pindirs_with_mask(pio, sm,
		(1u << CJTAG_TCKC_PIN) | (0u << CJTAG_TMSC_PIN),
		(1u << CJTAG_TCKC_PIN) | (1u << CJTAG_TMSC_PIN));

	pio_gpio_init(pio, CJTAG_TCKC_PIN);
	pio_gpio_init(pio, CJTAG_TMSC_PIN);
	/* TMSC is bidirectional; start as input (released). */
	gpio_pull_up(CJTAG_TMSC_PIN);

	pio_sm_init(pio, sm, offset, &c);
	/* Drain any stale RX words from previous runs. */
	pio_sm_clear_fifos(pio, sm);
	pio_sm_restart(pio, sm);
	pio_sm_set_enabled(pio, sm, true);
	active = true;
	return true;
}

/*
 * Generic OScan1 bit clock.
 *  - tdi: LSB-first bits (NULL => all 0)
 *  - tms: LSB-first bits (NULL => all 0, unless scan_last_tms1)
 *  - tdo: LSB-first bits out (NULL => discard)
 *  - scan_last_tms1: when true, force TMS=1 only on final bit (tms ignored)
 */
static int clock_oscan1(const uint8_t *tdi, const uint8_t *tms, uint8_t *tdo,
			unsigned nbits, bool scan_last_tms1)
{
	if (!program_loaded || nbits == 0)
		return 0;
	if (!active) {
		uint32_t khz = current_khz ? current_khz : cjtag_get_speed_khz();
		if (!configure_sm(khz))
			return 0;
	}

	/* Drain stale RX. */
	while (!pio_sm_is_rx_fifo_empty(pio, sm))
		(void)pio_sm_get(pio, sm);

	absolute_time_t deadline = make_timeout_time_ms(2000);
	unsigned tx = 0;
	unsigned rx = 0;
	while (rx < nbits) {
		if (absolute_time_diff_us(get_absolute_time(), deadline) < 0) {
			pins_to_gpio_idle();
			return (tx == 0 && rx == 0) ? 0 : -1;
		}
		if (tx < nbits && !pio_sm_is_tx_fifo_full(pio, sm)) {
			uint32_t tms_bit;
			if (scan_last_tms1)
				tms_bit = (tx + 1 == nbits) ? 1u : 0u;
			else
				tms_bit = (uint32_t)(bit_get(tms, tx) & 1u);
			uint32_t word = (uint32_t)(!bit_get(tdi, tx) & 1u); /* nTDI */
			word |= tms_bit << 1;
			pio_sm_put(pio, sm, word);
			tx++;
		}
		if (!pio_sm_is_rx_fifo_empty(pio, sm)) {
			uint32_t v = pio_sm_get(pio, sm);
			if (tdo)
				bit_put(tdo, rx, (int)(v & 1u));
			rx++;
		}
		tight_loop_contents();
	}
	return 1;
}

int cjtag_pio_scan_oscan1(const uint8_t *tdi, uint8_t *tdo, unsigned nbits)
{
	return clock_oscan1(tdi, NULL, tdo, nbits, true);
}

int cjtag_pio_move_oscan1(const uint8_t *tms, unsigned nbits)
{
	return clock_oscan1(NULL, tms, NULL, nbits, false);
}

void cjtag_pio_release(void)
{
	pins_to_gpio_idle();
}
