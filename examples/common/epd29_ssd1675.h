/* SPDX-License-Identifier: MIT */

/* Shared 2.9" (296x128) SSD1675-style e-paper helpers for CC2640R2 examples.
 * Wiring (default for this repo's demos):
 *   DIO5=MOSI DIO6=SCLK DIO7=CS DIO8=DC DIO9=RST DIO10=BUSY
 * Optional LEDs: DIO3 red, DIO4 blue.
 */
#ifndef EPD29_SSD1675_H
#define EPD29_SSD1675_H

#include "cc2640r2.h"

#ifndef EPD_MOSI
#define EPD_MOSI 5u
#define EPD_SCLK 6u
#define EPD_CS   7u
#define EPD_DC   8u
#define EPD_RST  9u
#define EPD_BUSY 10u
#endif

#ifndef LED_RED
#define LED_RED  3u
#define LED_BLUE 4u
#endif

#define PIN_MOSI PIN(EPD_MOSI)
#define PIN_SCLK PIN(EPD_SCLK)
#define PIN_CS   PIN(EPD_CS)
#define PIN_DC   PIN(EPD_DC)
#define PIN_RST  PIN(EPD_RST)
#define PIN_BUSY PIN(EPD_BUSY)
#define PIN_RED  PIN(LED_RED)
#define PIN_BLUE PIN(LED_BLUE)

#define EPD_W 128u
#define EPD_H 296u
#define EPD_W_BYTES (EPD_W / 8u)
#define EPD_BUF_SIZE (EPD_W_BYTES * EPD_H)

static inline void leds_init(void)
{
    IOCFG(LED_RED) = IOCFG_GPIO_OUT;
    IOCFG(LED_BLUE) = IOCFG_GPIO_OUT;
    GPIO_DOE |= PIN_RED | PIN_BLUE;
    pin_lo(PIN_RED | PIN_BLUE);
}

static inline void led_set(bool red, bool blue)
{
    if (red)  pin_hi(PIN_RED);  else pin_lo(PIN_RED);
    if (blue) pin_hi(PIN_BLUE); else pin_lo(PIN_BLUE);
}

static inline void led_blink_alive(uint32_t times)
{
    for (uint32_t i = 0; i < times; i++) {
        led_set(true, false); delay_ms(100);
        led_set(false, true); delay_ms(100);
    }
    led_set(false, false);
}

static inline void epd_pins_init(void)
{
    IOCFG(EPD_MOSI) = IOCFG_GPIO_OUT;
    IOCFG(EPD_SCLK) = IOCFG_GPIO_OUT;
    IOCFG(EPD_CS)   = IOCFG_GPIO_OUT;
    IOCFG(EPD_DC)   = IOCFG_GPIO_OUT;
    IOCFG(EPD_RST)  = IOCFG_GPIO_OUT;
    IOCFG(EPD_BUSY) = IOCFG_GPIO_IN;
    GPIO_DOE |= PIN_MOSI | PIN_SCLK | PIN_CS | PIN_DC | PIN_RST;
    GPIO_DOE &= ~PIN_BUSY;
    pin_hi(PIN_CS | PIN_DC | PIN_RST);
    pin_lo(PIN_SCLK | PIN_MOSI);
}

static inline void epd_spi_write(uint8_t b)
{
    for (int i = 7; i >= 0; i--) {
        pin_lo(PIN_SCLK);
        if (b & (1u << i)) pin_hi(PIN_MOSI); else pin_lo(PIN_MOSI);
        delay_cycles(2);
        pin_hi(PIN_SCLK);
        delay_cycles(2);
    }
    pin_lo(PIN_SCLK);
}

static inline void epd_cmd(uint8_t c)
{
    pin_lo(PIN_DC);
    pin_lo(PIN_CS);
    epd_spi_write(c);
    pin_hi(PIN_CS);
}

static inline void epd_data(uint8_t d)
{
    pin_hi(PIN_DC);
    pin_lo(PIN_CS);
    epd_spi_write(d);
    pin_hi(PIN_CS);
}

/* BUSY high = busy (matches Hanshow/Stellar-M3 refs). Timeout prevents hang. */
static inline bool epd_wait_busy(uint32_t timeout_ms)
{
    while (pin_read(PIN_BUSY)) {
        if (timeout_ms == 0) return false;
        delay_ms(10);
        timeout_ms = (timeout_ms > 10) ? (timeout_ms - 10) : 0;
    }
    return true;
}

static inline void epd_reset(void)
{
    pin_hi(PIN_RST); delay_ms(200);
    pin_lo(PIN_RST); delay_ms(10);
    pin_hi(PIN_RST); delay_ms(200);
}

static inline void epd_set_cursor_full(void)
{
    epd_cmd(0x4E); epd_data(0x00);
    epd_cmd(0x4F); epd_data((EPD_H - 1) & 0xFF); epd_data((EPD_H - 1) >> 8);
}

static inline uint8_t epd_rev8(uint8_t v)
{
    v = (uint8_t)((v >> 4) | (v << 4));
    v = (uint8_t)(((v & 0xCCu) >> 2) | ((v & 0x33u) << 2));
    v = (uint8_t)(((v & 0xAAu) >> 1) | ((v & 0x55u) << 1));
    return v;
}

/* Mirror X within each 128px row for panel orientation fix (program-side). */
static inline uint8_t epd_mirror_x_byte(const uint8_t *row, uint32_t x_byte)
{
    return epd_rev8(row[(EPD_W_BYTES - 1u) - x_byte]);
}

static inline void epd_write_ram(uint8_t cmd, const uint8_t *buf, bool mirror_x, uint32_t led_mask)
{
    epd_set_cursor_full();
    epd_cmd(cmd);
    for (uint32_t y = 0; y < EPD_H; y++) {
        const uint8_t *row = &buf[y * EPD_W_BYTES];
        for (uint32_t x = 0; x < EPD_W_BYTES; x++) {
            epd_data(mirror_x ? epd_mirror_x_byte(row, x) : row[x]);
        }
        if ((led_mask != 0u) && ((y & 0x3Fu) == 0)) pin_tgl(led_mask);
    }
    if (led_mask != 0u) pin_lo(led_mask);
}

static inline void epd_fill_ram(uint8_t cmd, uint8_t value, uint32_t led_mask)
{
    epd_set_cursor_full();
    epd_cmd(cmd);
    for (uint32_t i = 0; i < EPD_BUF_SIZE; i++) {
        epd_data(value);
        if ((led_mask != 0u) && ((i & 0x3FFu) == 0)) pin_tgl(led_mask);
    }
    if (led_mask != 0u) pin_lo(led_mask);
}

static inline bool epd_init_ssd1675_296x128(void)
{
    epd_reset();
    if (!epd_wait_busy(5000)) return false;
    epd_cmd(0x12); /* SW reset */
    if (!epd_wait_busy(5000)) return false;

    epd_cmd(0x74); epd_data(0x54); /* analog block control */
    epd_cmd(0x7E); epd_data(0x3B); /* digital block control */

    epd_cmd(0x01); /* driver output */
    epd_data((EPD_H - 1) & 0xFF);
    epd_data((EPD_H - 1) >> 8);
    epd_data(0x00);

    epd_cmd(0x11); epd_data(0x01); /* data entry: X+, Y- */
    epd_cmd(0x44); epd_data(0x00); epd_data(EPD_W_BYTES - 1); /* X range */
    epd_cmd(0x45); /* Y range */
    epd_data((EPD_H - 1) & 0xFF);
    epd_data((EPD_H - 1) >> 8);
    epd_data(0x00);
    epd_data(0x00);

    epd_cmd(0x3C); epd_data(0x01); /* border */
    epd_cmd(0x2C); epd_data(0x55); /* VCOM */
    epd_cmd(0x18); epd_data(0x80); /* internal temp */
    /* Skip init-time LUT activation refresh (saves one BUSY cycle).
     * Final update performs the actual display refresh. */
    return true;
}

/* Display update control 2 (0x22) values. */
#define EPD_UPDATE_FULL 0xC7u               /* common full refresh */
#define EPD_UPDATE_FAST_EXPERIMENTAL 0xF7u  /* panel-proven on this SSD1675 2.9" module */

#ifndef EPD_UPDATE_DEFAULT
#define EPD_UPDATE_DEFAULT EPD_UPDATE_FAST_EXPERIMENTAL
#endif

static inline bool epd_update(uint8_t update_seq)
{
    epd_cmd(0x22); epd_data(update_seq);
    epd_cmd(0x20);
    return epd_wait_busy(20000);
}

static inline bool epd_update_full(void)
{
    return epd_update(EPD_UPDATE_DEFAULT);
}

static inline bool epd_sleep(void)
{
    epd_cmd(0x22); epd_data(0xC3); epd_cmd(0x20);
    bool ok = epd_wait_busy(3000);
    epd_cmd(0x10); epd_data(0x01); /* deep sleep */
    delay_ms(100);
    return ok;
}

/* BW RAM (0x24): 1=white,0=black. RED RAM (0x26) on this panel: 1=red,0=no-red. */
static inline bool epd_draw_bwr(const uint8_t *bwbuf, const uint8_t *redbuf, bool mirror_x)
{
    epd_write_ram(0x24, bwbuf, mirror_x, PIN_BLUE);
    epd_write_ram(0x26, redbuf, mirror_x, PIN_RED);
    return epd_update_full();
}

static inline bool epd_draw_bw(const uint8_t *bwbuf, bool mirror_x)
{
    epd_write_ram(0x24, bwbuf, mirror_x, PIN_BLUE);
    epd_fill_ram(0x26, 0x00, PIN_RED); /* clear RED/old plane */
    return epd_update_full();
}

__attribute__((noreturn)) static inline void epd_heartbeat_loop(void)
{
    for (;;) {
        led_set(true, true);
        delay_ms(300);
        led_set(false, false);
        delay_ms(700);
    }
}

#endif
