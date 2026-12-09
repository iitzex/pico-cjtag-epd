/* SPDX-License-Identifier: MIT */

#include "cli.h"

#include <ctype.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "hardware/structs/sio.h"
#include "pico/stdlib.h"
#include "pico/stdio_usb.h"
#include "tusb.h"

#include "bits.h"
#include "cjtag.h"
#include "tap.h"
#include "usb_lowpower.h"

#define FW_VERSION "0.3.0"
#define STATUS_LED_PIN 25
#define LINE_MAX_LEN 8192
#define BIT_BUF_BYTES (CJTAG_MAX_BITS / 8)
/* Largest batch scan: count packets, all with the same bit length. */
#define CJTAG_MAX_BATCH 256
#define CJTAG_BATCH_BYTES 2048
/* Largest number of M/S operations in one Q script. */
#define CJTAG_MAX_SCRIPT_OPS 32

static char line_buf[LINE_MAX_LEN];
static uint8_t bit_buf[BIT_BUF_BYTES];
static uint8_t out_buf[BIT_BUF_BYTES];
static uint8_t batch_buf[CJTAG_BATCH_BYTES];
static uint8_t batch_out[CJTAG_BATCH_BYTES];
static uint8_t raw_buf[CJTAG_BATCH_BYTES + BIT_BUF_BYTES];
static uint8_t post_buf[BIT_BUF_BYTES];

/* GP25: onboard LED shows awake/sleep status (awake=on, sleep=off). */
static void status_led_set(int on)
{
	gpio_put(STATUS_LED_PIN, on != 0);
}

static void status_led_init(void)
{
	gpio_init(STATUS_LED_PIN);
	gpio_set_dir(STATUS_LED_PIN, GPIO_OUT);
	status_led_set(0);
}

static void ui_show_awake_idle(void)
{
	status_led_set(1);          /* GP25 on while awake */
}

static void ui_show_sleep(void)
{
	status_led_set(0);          /* GP25 off while sleeping */
}

/*
 * Hex replies are assembled here and written with one stdio call.  Printing
 * the reply one printf/putchar per byte makes stdio take the stdout lock and
 * poke the USB driver for every single character, which dominates large S/B
 * responses.  The buffer holds the largest batch (2 chars per byte plus one
 * separating space per packet) with room for the terminator.
 */
#define HEX_REPLY_BYTES (CJTAG_BATCH_BYTES * 2 + CJTAG_MAX_BATCH + 1)
static char hex_reply[HEX_REPLY_BYTES];

/*
 * Input is also read in chunks.  getchar_timeout_us() reads one byte per
 * stdio call, so a 2 KB hex payload costs thousands of calls into the USB
 * driver.  Anything after the line terminator is kept for the next command
 * in case the host pipelines writes.
 */
#define RX_CHUNK_BYTES 256
static char rx_chunk[RX_CHUNK_BYTES];
static size_t rx_pos;
static size_t rx_len;

/*
 * Read exactly n bytes for a binary command payload.  The payload may
 * contain newline bytes, so it must never go through read_line_blocking().
 * The deadline applies to the whole payload: if it expires, the stream is
 * left in an undefined position and the host must resync with "P".
 */
static bool read_exact_blocking(uint8_t *buf, size_t n)
{
	size_t len = 0;
	absolute_time_t deadline = make_timeout_time_us(1000000);

	while (len < n) {
		if (rx_pos == rx_len) {
			int got = stdio_get_until((char *)(buf + len),
						  (int)(n - len), deadline);
			if (got == PICO_ERROR_TIMEOUT)
				return false;
			if (got <= 0)
				continue;
			len += (size_t)got;
			continue;
		}
		buf[len++] = rx_chunk[rx_pos++];
	}
	return true;
}

static const char *format_name(enum cjtag_scfmt fmt)
{
	switch (fmt) {
	case CJTAG_JSCAN0:
		return "jscan0";
	case CJTAG_JSCAN3:
		return "jscan3";
	case CJTAG_OSCAN1:
		return "oscan1";
	case CJTAG_OSCAN2:
		return "oscan2";
	default:
		return "unknown";
	}
}

static bool parse_format(const char *name, enum cjtag_scfmt *fmt)
{
	if (!strcmp(name, "jscan0")) {
		*fmt = CJTAG_JSCAN0;
	} else if (!strcmp(name, "jscan3")) {
		*fmt = CJTAG_JSCAN3;
	} else if (!strcmp(name, "oscan1")) {
		*fmt = CJTAG_OSCAN1;
	} else if (!strcmp(name, "oscan2")) {
		*fmt = CJTAG_OSCAN2;
	} else {
		return false;
	}
	return true;
}

static int hex_nibble(char c)
{
	if (c >= '0' && c <= '9')
		return c - '0';
	if (c >= 'a' && c <= 'f')
		return c - 'a' + 10;
	if (c >= 'A' && c <= 'F')
		return c - 'A' + 10;
	return -1;
}

/*
 * Parse a hex string into a bit buffer, LSB-first (bit 0 of the first byte
 * is the first bit on the wire).  The string holds ceil(nbits/8) bytes,
 * least significant byte first.
 */
static bool parse_hex_bytes(const char *hex, unsigned nbytes, uint8_t *buf)
{
	size_t len = strlen(hex);

	if (len != (size_t)nbytes * 2)
		return false;

	memset(buf, 0, nbytes);
	for (unsigned i = 0; i < nbytes; i++) {
		int hi = hex_nibble(hex[i * 2]);
		int lo = hex_nibble(hex[i * 2 + 1]);
		if (hi < 0 || lo < 0)
			return false;
		buf[i] = (uint8_t)((hi << 4) | lo);
	}
	return true;
}

static bool parse_hex_bits(const char *hex, unsigned nbits, uint8_t *buf)
{
	if (nbits > CJTAG_MAX_BITS)
		return false;
	return parse_hex_bytes(hex, (nbits + 7) / 8, buf);
}

/*
 * Format a packed bit buffer as lowercase hex, LSB-first, into `out` and
 * return the number of characters written.  No NUL is appended; callers pass
 * the length to stdio.
 */
static unsigned format_hex_bits(char *out, const uint8_t *buf, unsigned nbits)
{
	static const char digits[] = "0123456789abcdef";
	unsigned nbytes = (nbits + 7) / 8;
	unsigned n = 0;

	if (nbytes == 0) {
		out[n++] = '0';
		return n;
	}
	for (unsigned i = 0; i < nbytes; i++) {
		out[n++] = digits[buf[i] >> 4];
		out[n++] = digits[buf[i] & 0x0f];
	}
	return n;
}

static void print_state_line(void)
{
	printf("fmt=%s state=%s speed=%lukHz\n",
	       format_name(cjtag_get_format()),
	       tap_state_name(cjtag_get_state()),
	       (unsigned long)cjtag_get_speed_khz());
}

static void print_help(void)
{
	printf("OK commands:\n");
	printf("  ?|P                info\n");
	printf("  K <khz>            set TCKC frequency\n");
	printf("  E <edges>          cJTAG escape sequence\n");
	printf("  F <fmt>            jscan0|jscan3|oscan1|oscan2\n");
	printf("  M <bits> <hex>     drive TMS/TMSC sequence, update TAP state\n");
	printf("  X <bits> <hex> [state]  raw sequence, optionally force TAP state\n");
	printf("  Y <bits> <hex>     raw single-TCKC clocks (cJTAG check packet)\n");
	printf("  S <bits> <hex>     shift scan in IR/DR shift, returns TDO\n");
	printf("  B <bits> <count> <hex>  batch shift scans (count packets)\n");
	printf("  D <bits> <count> <pre_n> <pre_hex|-> <post_n> <post_hex|-> <hex>\n");
	printf("                         move, batch scan, move in one round trip\n");
	printf("  Q M|S <bits> <hex> ...  run moves/scans in one round trip\n");
	printf("  b <bits> <count> <len>  binary B: header line + <len> raw bytes\n");
	printf("  d <bits> <count> <pre_n> <post_n> <len>\n");
	printf("                         binary D: header line + <len> raw bytes\n");
	printf("  C <cycles>         clock with TMS=0\n");
	printf("  Z                  idle pins (TCKC low, TMSC released)\n");
	printf("  V                  sample pin levels\n");
	printf("  R                  KEEPER probe (is a cJTAG target alive?)\n");
	printf("  W <us>             wait\n");
	printf("  U [sleep|off]      USB suspend low-power status/arm\n");
}

/* Split a command line in place, returning at most `max` tokens. */
static int tokenize(char *cmd, char *tokens[], int max)
{
	char *save = NULL;
	int n = 0;

	for (char *tok = strtok_r(cmd, " \t", &save); tok && n < max;
	     tok = strtok_r(NULL, " \t", &save))
		tokens[n++] = tok;
	return n;
}

/*
 * Return the argument with leading/trailing whitespace trimmed, or NULL.
 */
static char *trim(char *s)
{
	while (*s && isspace((unsigned char)*s))
		s++;
	char *end = s + strlen(s);
	while (end > s && isspace((unsigned char)end[-1]))
		*--end = '\0';
	return s;
}

/* Parse an unsigned number using the same base rules as strtoul(..., 0). */
static bool parse_ulong(const char *token, unsigned long *value)
{
	char *end = NULL;
	unsigned long v = strtoul(token, &end, 0);

	if (end == token || *end)
		return false;
	*value = v;
	return true;
}

static bool parse_range(const char *token, unsigned long min,
			unsigned long max, unsigned long *value)
{
	unsigned long v;

	if (!parse_ulong(token, &v) || v < min || v > max)
		return false;
	*value = v;
	return true;
}

static bool parse_bits(const char *token, unsigned long min,
		       unsigned *nbits)
{
	unsigned long v;

	if (!parse_range(token, min, CJTAG_MAX_BITS, &v)) {
		printf("ERR bad bit count\n");
		return false;
	}
	*nbits = (unsigned)v;
	return true;
}

/* Parse "<bits> <count>" and the derived buffer geometry for B/b/D/d. */
static bool parse_batch(const char *bits_tok, const char *count_tok,
			unsigned *nbits, unsigned *count,
			unsigned *total_bytes)
{
	unsigned long c;

	if (!parse_bits(bits_tok, 1, nbits))
		return false;
	if (!parse_range(count_tok, 1, CJTAG_MAX_BATCH, &c)) {
		printf("ERR bad batch count\n");
		return false;
	}
	*count = (unsigned)c;
	*total_bytes = (*nbits + 7) / 8 * (unsigned)c;
	if (*total_bytes > CJTAG_BATCH_BYTES) {
		printf("ERR batch too large\n");
		return false;
	}
	return true;
}

/* A data scan needs both a shift state and an advanced scan format. */
static bool require_scan_context(void)
{
	if (!tap_state_is_shift(cjtag_get_state())) {
		printf("ERR not in IR/DR shift (state=%s)\n",
		       tap_state_name(cjtag_get_state()));
		return false;
	}
	if (!cjtag_format_is_advanced()) {
		printf("ERR data scans need oscan1/oscan2\n");
		return false;
	}
	return true;
}

static void print_batch_reply(const uint8_t *buf, unsigned nbits,
			      unsigned count)
{
	unsigned len = 0;
	unsigned nbytes = (nbits + 7) / 8;

	for (unsigned i = 0; i < count; i++) {
		if (i)
			hex_reply[len++] = ' ';
		len += format_hex_bits(hex_reply + len, buf + i * nbytes, nbits);
	}
	printf("OK ");
	stdio_put_string(hex_reply, (int)len, false, false);
	printf(" state=%s\n", tap_state_name(cjtag_get_state()));
}

static void print_binary_reply(const uint8_t *buf, unsigned len)
{
	printf("OK %u state=%s\n", len, tap_state_name(cjtag_get_state()));
	stdio_put_string((const char *)buf, (int)len, false, false);
}

/*
 * Q script: execute a list of M (TMS move) and S (IR/DR scan) operations in
 * one USB round trip.  The firmware stays semantically dumb: it just runs the
 * bit sequences the host computed, so the same command also covers future
 * multi-TAP or non-DAP sequences.  The reply concatenates the TDO of every S
 * operation in order; the host knows each width and splits it again.
 */
static void handle_script(char *cmd)
{
	char *save = NULL;
	unsigned ops = 0;
	unsigned out_len = 0;

	(void)strtok_r(cmd, " \t", &save); /* "Q" */

	for (;;) {
		char *kind = strtok_r(NULL, " \t", &save);
		if (!kind)
			break;
		if (ops >= CJTAG_MAX_SCRIPT_OPS) {
			printf("ERR too many script ops\n");
			return;
		}
		char *bits_tok = strtok_r(NULL, " \t", &save);
		char *hex_tok = strtok_r(NULL, " \t", &save);
		if (!bits_tok || !hex_tok || kind[1] != '\0') {
			printf("ERR script syntax\n");
			return;
		}
		unsigned nbits;
		if (!parse_bits(bits_tok, 1, &nbits))
			return;
		if (!parse_hex_bits(hex_tok, nbits, bit_buf)) {
			printf("ERR bad hex data\n");
			return;
		}
		if (kind[0] == 'M') {
			cjtag_move(bit_buf, nbits);
		} else if (kind[0] == 'S') {
			if (!require_scan_context())
				return;
			unsigned nbytes = (nbits + 7) / 8;
			if (out_len + nbytes * 2 + 1 > sizeof(hex_reply)) {
				printf("ERR script reply too large\n");
				return;
			}
			cjtag_scan(bit_buf, out_buf, nbits);
			out_len += format_hex_bits(hex_reply + out_len, out_buf,
						   nbits);
		} else {
			printf("ERR unknown script op '%s'\n", kind);
			return;
		}
		ops++;
	}

	if (ops == 0) {
		printf("ERR empty script\n");
		return;
	}
	if (out_len) {
		printf("OK ");
		stdio_put_string(hex_reply, (int)out_len, false, false);
		printf(" state=%s\n", tap_state_name(cjtag_get_state()));
	} else {
		printf("OK state=%s\n", tap_state_name(cjtag_get_state()));
	}
}

void cli_handle_line(char *line)
{
	char *cmd = trim(line);
	if (*cmd == '\0')
		return;

	if (cmd[0] == 'Q' && (cmd[1] == '\0' || isspace((unsigned char)cmd[1]))) {
		handle_script(cmd);
		return;
	}
	if (cmd[0] == 'b' && (cmd[1] == '\0' || isspace((unsigned char)cmd[1]))) {
		/* Binary batch: header "b <bits> <count> <payload_len>\n"
		 * followed by payload_len raw bytes (count packets, packed
		 * little-endian like the hex form).  Reply: "OK <out_len>
		 * state=<STATE>\n" then out_len raw TDO bytes.  All error
		 * replies stay ASCII so the stream is resyncable with "P". */
		char *a[4];
		if (tokenize(cmd, a, 4) < 4) {
			printf("ERR syntax\n");
			return;
		}
		unsigned nbits, count, total_bytes;
		if (!parse_batch(a[1], a[2], &nbits, &count, &total_bytes))
			return;
		unsigned long payload_len;
		if (!parse_ulong(a[3], &payload_len) || payload_len != total_bytes) {
			printf("ERR bad payload length\n");
			return;
		}
		if (!read_exact_blocking(batch_buf, total_bytes)) {
			printf("ERR short payload\n");
			return;
		}
		if (!require_scan_context())
			return;
		cjtag_scan_batch(batch_buf, batch_out, nbits, count);
		print_binary_reply(batch_out, total_bytes);
		return;
	}
	if (cmd[0] == 'd' && (cmd[1] == '\0' || isspace((unsigned char)cmd[1]))) {
		/* Binary move + batch + move: header
		 * "d <bits> <count> <pre_n> <post_n> <payload_len>\n" followed
		 * by payload_len raw bytes = pre bits, count packets, post
		 * bits (each byte-packed).  Reply like "b". */
		char *a[6];
		if (tokenize(cmd, a, 6) < 6) {
			printf("ERR syntax\n");
			return;
		}
		unsigned nbits, count, pre_n, post_n, total_bytes;
		if (!parse_batch(a[1], a[2], &nbits, &count, &total_bytes))
			return;
		if (!parse_bits(a[3], 0, &pre_n) ||
		    !parse_bits(a[4], 0, &post_n))
			return;
		unsigned pre_bytes = (pre_n + 7) / 8;
		unsigned post_bytes = (post_n + 7) / 8;
		unsigned payload_len = pre_bytes + total_bytes + post_bytes;
		if (payload_len > sizeof(raw_buf)) {
			printf("ERR batch too large\n");
			return;
		}
		unsigned long declared;
		if (!parse_ulong(a[5], &declared) || declared != payload_len) {
			printf("ERR bad payload length\n");
			return;
		}
		if (!read_exact_blocking(raw_buf, payload_len)) {
			printf("ERR short payload\n");
			return;
		}
		cjtag_move(raw_buf, pre_n);
		if (!require_scan_context())
			return;
		cjtag_scan_batch(raw_buf + pre_bytes, batch_out, nbits,
				 count);
		cjtag_move(raw_buf + pre_bytes + total_bytes, post_n);
		print_binary_reply(batch_out, total_bytes);
		return;
	}
	if (cmd[0] == 'D' && (cmd[1] == '\0' || isspace((unsigned char)cmd[1]))) {
		/* Move + batch scans + move in one USB round trip.
		 * Args: <bits> <count> <pre_n> <pre_hex|-> <post_n> <post_hex|-> <hex> */
		char *a[8];
		if (tokenize(cmd, a, 8) < 8) {
			printf("ERR syntax\n");
			return;
		}
		unsigned nbits, count, pre_n, post_n, total_bytes;
		if (!parse_batch(a[1], a[2], &nbits, &count, &total_bytes))
			return;
		if (!parse_bits(a[3], 0, &pre_n) ||
		    !parse_bits(a[5], 0, &post_n))
			return;
		if (pre_n > 0 && !parse_hex_bits(a[4], pre_n, bit_buf)) {
			printf("ERR bad hex data\n");
			return;
		}
		if (post_n > 0 && !parse_hex_bits(a[6], post_n, post_buf)) {
			printf("ERR bad hex data\n");
			return;
		}
		if (!parse_hex_bytes(a[7], total_bytes, batch_buf)) {
			printf("ERR bad hex data\n");
			return;
		}
		cjtag_move(bit_buf, pre_n);
		if (!require_scan_context())
			return;
		cjtag_scan_batch(batch_buf, batch_out, nbits, count);
		cjtag_move(post_buf, post_n);
		print_batch_reply(batch_out, nbits, count);
		return;
	}

	/* Split into at most four tokens; keep the rest for the hex argument. */
	char *argv[4];
	int argc = tokenize(cmd, argv, 4);

	char op = argv[0][0];
	if (argv[0][1] != '\0')
		op = '\0';

	switch (op) {
	case '?':
	case 'P':
		printf("OK cjtagctl %s bin=1 ", FW_VERSION);
		print_state_line();
		return;

	case 'H':
		print_help();
		return;

	case 'K': {
		unsigned long khz;
		if (argc != 2 || !parse_range(argv[1], 1, UINT32_MAX, &khz))
			goto syntax;
		cjtag_set_speed_khz((uint32_t)khz);
		printf("OK speed=%lukHz\n", (unsigned long)cjtag_get_speed_khz());
		return;
	}

	case 'E': {
		unsigned long edges;
		if (argc != 2 || !parse_range(argv[1], 0, 32, &edges))
			goto syntax;
		cjtag_escape((unsigned)edges);
		printf("OK ");
		print_state_line();
		return;
	}

	case 'F': {
		if (argc != 2)
			goto syntax;
		enum cjtag_scfmt fmt;
		if (!parse_format(argv[1], &fmt)) {
			printf("ERR unknown format '%s'\n", argv[1]);
			return;
		}
		cjtag_set_format(fmt);
		printf("OK ");
		print_state_line();
		return;
	}

	case 'M': {
		unsigned nbits;
		if (argc < 3)
			goto syntax;
		if (!parse_bits(argv[1], 1, &nbits))
			return;
		if (!parse_hex_bits(argv[2], nbits, bit_buf)) {
			printf("ERR bad hex data\n");
			return;
		}
		cjtag_move(bit_buf, nbits);
		printf("OK ");
		print_state_line();
		return;
	}

	case 'X': {
		unsigned nbits;
		if (argc < 3)
			goto syntax;
		if (!parse_bits(argv[1], 1, &nbits))
			return;
		if (!parse_hex_bits(argv[2], nbits, bit_buf)) {
			printf("ERR bad hex data\n");
			return;
		}
		enum tap_state forced = TAP_INVALID;
		if (argc >= 4) {
			forced = tap_state_by_name(argv[3]);
			if (forced == TAP_INVALID) {
				printf("ERR unknown state '%s'\n", argv[3]);
				return;
			}
		}
		for (unsigned i = 0; i < nbits; i++)
			cjtag_raw_cycle(bit_get(bit_buf, i), 0);
		if (forced != TAP_INVALID)
			cjtag_set_state(forced);
		printf("OK ");
		print_state_line();
		return;
	}

	case 'Y': {
		/* Raw single-TCKC clocks, used for cJTAG check packets.  These
		 * are counted as check-packet bits by the target, so they must
		 * not be sent as scan packets and must not move the TAP. */
		unsigned nbits;
		if (argc < 3)
			goto syntax;
		if (!parse_bits(argv[1], 1, &nbits))
			return;
		if (!parse_hex_bits(argv[2], nbits, bit_buf)) {
			printf("ERR bad hex data\n");
			return;
		}
		for (unsigned i = 0; i < nbits; i++)
			cjtag_slow_cycle(bit_get(bit_buf, i));
		printf("OK ");
		print_state_line();
		return;
	}

	case 'S': {
		unsigned nbits;
		if (argc < 3)
			goto syntax;
		if (!parse_bits(argv[1], 1, &nbits))
			return;
		if (!parse_hex_bits(argv[2], nbits, bit_buf)) {
			printf("ERR bad hex data\n");
			return;
		}
		if (!require_scan_context())
			return;
		cjtag_scan(bit_buf, out_buf, nbits);
		unsigned out_len = format_hex_bits(hex_reply, out_buf, nbits);
		printf("OK ");
		stdio_put_string(hex_reply, (int)out_len, false, false);
		printf(" state=%s\n", tap_state_name(cjtag_get_state()));
		return;
	}

	case 'B': {
		/* Batch: <count> scans of <bits>, all in the current shift
		 * state.  One USB round trip for many TAP operations. */
		unsigned nbits, count, total_bytes;
		if (argc < 4)
			goto syntax;
		if (!parse_batch(argv[1], argv[2], &nbits, &count, &total_bytes))
			return;
		if (!parse_hex_bytes(argv[3], total_bytes, batch_buf)) {
			printf("ERR bad hex data\n");
			return;
		}
		if (!require_scan_context())
			return;
		cjtag_scan_batch(batch_buf, batch_out, nbits, count);
		print_batch_reply(batch_out, nbits, count);
		return;
	}

	case 'U': {
		/* USB low-power status/control (for macOS USB-only setup).
		 * U        -> report suspend state
		 * U sleep  -> arm: when USB becomes suspended, the main loop
		 *             enters __wfi() until USB resume.
		 * U force  -> test mode: enter WFI now (no macOS suspend needed).
		 *             Wake by reopening serial port (USB activity) or
		 *             unplug/replug USB. Does not prove macOS suspend.
		 * U off    -> disarm
		 * Note: cooperative low power (USB suspend-driven), not RP2040
		 * dormant. macOS may not suspend idle CDC devices reliably.
		 * Unplugging USB is the only guaranteed 0 mA. */
		if (argc == 1) {
			printf("OK usb_suspended=%u armed=%u force=%u gp25=%u\n",
			       cjtag_usb_suspended ? 1u : 0u,
			       cjtag_usb_sleep_armed ? 1u : 0u,
			       cjtag_usb_force_sleep ? 1u : 0u,
			       (unsigned)((sio_hw->gpio_out >> STATUS_LED_PIN) & 1u));
			return;
		}
		if (argc == 2 && !strcmp(argv[1], "off")) {
			cjtag_usb_sleep_armed = false;
			cjtag_usb_force_sleep = false;
			ui_show_awake_idle();
			printf("OK usb_sleep_armed=0 force=0\n");
			return;
		}
		if (argc == 2 && !strcmp(argv[1], "sleep")) {
			cjtag_usb_sleep_armed = true;
			cjtag_usb_force_sleep = false;
			printf("OK usb_sleep_armed=1 usb_suspended=%u\n",
			       cjtag_usb_suspended ? 1u : 0u);
			return;
		}
		if (argc == 2 && !strcmp(argv[1], "force")) {
			/* Enter test sleep immediately. Print reply first, then turn
			 * LED off and WFI-loop until USB activity/resume wakes us.
			 * The host still holds the port open right now, so wait for
			 * it to close the session before checking "connected" --
			 * otherwise the WFI loop below falls straight through and
			 * the device never sleeps. */
			cjtag_usb_force_sleep = true;
			cjtag_usb_sleep_armed = false;
			printf("OK force_sleep=1 (wake: reopen serial / replug USB)\n");
			stdio_flush();
			absolute_time_t close_deadline = make_timeout_time_ms(2000);
			while ((tud_cdc_connected() || stdio_usb_connected()) &&
			       !time_reached(close_deadline)) {
				tight_loop_contents();
			}
			ui_show_sleep();
			while (cjtag_usb_force_sleep && !tud_cdc_connected() && !stdio_usb_connected()) {
				__asm volatile ("wfi");
			}
			cjtag_usb_force_sleep = false;
			ui_show_awake_idle();
			return;
		}
		goto syntax;
	}

	case 'C': {
		unsigned long cycles;
		if (argc != 2 || !parse_range(argv[1], 1, 100000, &cycles))
			goto syntax;
		cjtag_runtest((unsigned)cycles);
		printf("OK ");
		print_state_line();
		return;
	}

	case 'R': {
		/* KEEPER probe: does a live cJTAG target hold TMSC? */
		int low = cjtag_keeper_probe(0);
		int high = cjtag_keeper_probe(1);
		printf("OK keeper_low=%d keeper_high=%d\n", low, high);
		return;
	}

	case 'Z':
		cjtag_idle_pins();
		printf("OK idle\n");
		return;

	case 'V': {
		int tckc, tmsc;
		cjtag_read_pins(&tckc, &tmsc);
		/* Also report the raw SIO output-enable and output-latch bits so a
		 * wiring problem can be told apart from a pin that never releases. */
		unsigned oe = (sio_hw->gpio_oe >> CJTAG_TMSC_PIN) & 1u;
		unsigned out = (sio_hw->gpio_out >> CJTAG_TMSC_PIN) & 1u;
		printf("OK tckc=%d tmsc=%d tmsc_oe=%u tmsc_out=%u\n",
		       tckc, tmsc, oe, out);
		return;
	}

	case 'W': {
		unsigned long us;
		if (argc != 2 || !parse_range(argv[1], 0, 5000000, &us))
			goto syntax;
		busy_wait_us((uint64_t)us);
		printf("OK\n");
		return;
	}

	default:
		printf("ERR unknown command '%s'\n", argv[0]);
		return;
	}

syntax:
	printf("ERR syntax\n");
}

static void read_line_blocking(char *buf, size_t size)
{
	size_t len = 0;

	for (;;) {
		/* Cooperative USB low-power: when host suspended USB and tool
		 * armed sleep mode, park CPU in WFI until an IRQ (USB resume).
		 * GP25 status LED: on while awake, off while in the actual
		 * suspend+WFI sleep loop. */
		if (cjtag_usb_sleep_armed && cjtag_usb_suspended) {
			ui_show_sleep();
			while (cjtag_usb_sleep_armed && cjtag_usb_suspended)
				__asm volatile ("wfi");
			ui_show_awake_idle();
		}

		if (rx_pos == rx_len) {
			int n = stdio_get_until(rx_chunk, (int)sizeof(rx_chunk),
						make_timeout_time_us(1000));

			/* Timeouts just give the USB stack a chance to run. */
			if (n <= 0)
				continue;
			rx_pos = 0;
			rx_len = (size_t)n;
		}

		char c = rx_chunk[rx_pos++];
		if (c == '\r' || c == '\n') {
			if (len == 0)
				continue;
			break;
		}
		if (len + 1 < size)
			buf[len++] = c;
	}
	buf[len] = '\0';
}

void cli_run(void)
{
	/* GP25: awake/sleep status LED. */
	status_led_init();
	ui_show_awake_idle();

	printf("\nOK cjtagctl %s ready bin=1 ", FW_VERSION);
	print_state_line();

	for (;;) {
		read_line_blocking(line_buf, sizeof(line_buf));
		cli_handle_line(line_buf);
	}
}
