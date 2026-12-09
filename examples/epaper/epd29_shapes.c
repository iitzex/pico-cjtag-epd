/* SPDX-License-Identifier: MIT */

/*
 * epd29_shapes.c - B/W/R shape test: black circle, red triangle, white background.
 * RED RAM polarity on tested panel: 0=red, 1=no-red (we send ~redbuf).
 */
#include "../common/epd29_ssd1675.h"

static uint8_t bw[EPD_BUF_SIZE];
static uint8_t red[EPD_BUF_SIZE];

static inline void px(int x, int y, int black, int is_red)
{
    if ((unsigned)x >= EPD_W || (unsigned)y >= EPD_H) return;
    uint32_t idx = (uint32_t)y * EPD_W_BYTES + (uint32_t)x / 8u;
    uint8_t bit = (uint8_t)(0x80u >> (x & 7));
    if (black) bw[idx] &= (uint8_t)~bit; else bw[idx] |= bit;
    if (is_red) red[idx] |= bit; else red[idx] &= (uint8_t)~bit; /* 1=red */
}

static void fill_bg_white(void)
{
    for (uint32_t i = 0; i < EPD_BUF_SIZE; i++) { bw[i] = 0xFF; red[i] = 0x00; }
}

static void draw_circle(int cx, int cy, int r)
{
    int r2 = r * r;
    for (int y = cy - r; y <= cy + r; y++)
        for (int x = cx - r; x <= cx + r; x++) {
            int dx = x - cx, dy = y - cy;
            if (dx * dx + dy * dy <= r2) px(x, y, 1, 0);
        }
}

static void draw_triangle(int x0, int y0, int x1, int y1, int x2, int y2)
{
    /* Filled triangle by horizontal scanlines. Assumes y0 <= y1 <= y2. */
    for (int y = y0; y <= y2; y++) {
        int xa, xb;
        if (y2 == y0) break;
        if (y <= y1 && y1 != y0) {
            xa = x0 + (x1 - x0) * (y - y0) / (y1 - y0);
            xb = x0 + (x2 - x0) * (y - y0) / (y2 - y0);
        } else if (y2 == y1) { xa = x1; xb = x2; }
        else {
            xa = x1 + (x2 - x1) * (y - y1) / (y2 - y1);
            xb = x0 + (x2 - x0) * (y - y0) / (y2 - y0);
        }
        if (xa > xb) { int t = xa; xa = xb; xb = t; }
        for (int x = xa; x <= xb; x++) px(x, y, 0, 1);
    }
}

__attribute__((noreturn)) static void app(void)
{
    cc2640_gpio_power_on();
    leds_init();
    epd_pins_init();
    led_blink_alive(4);

    fill_bg_white();
    draw_circle(64, 80, 38);                   /* black */
    draw_triangle(64, 150, 20, 260, 108, 260); /* red */

    led_set(true, true);
    (void)epd_init_ssd1675_296x128();
    led_set(false, true);
    (void)epd_draw_bwr(bw, red, false);
    (void)epd_sleep();

    epd_heartbeat_loop();
}

#ifndef EPD_NO_START
__attribute__((noreturn, section(".text.start"))) void start(void) { app(); }
#endif
