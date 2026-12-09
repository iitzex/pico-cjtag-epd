/* SPDX-License-Identifier: MIT */

/*
 * epd29_tricolor.c - CC2640R2 + 2.9" tri-color (B/W/R) e-paper test (SRAM).
 * SSD1675-style init; BW RAM(0x24): 1=white,0=black.
 * RED RAM(0x26) on this panel: 1=red, 0=no-red.
 * Note: when RED pixel is set, BW pixel for same location should be white (1).
 */
#include "../common/epd29_ssd1675.h"

static uint8_t bw[EPD_BUF_SIZE];
static uint8_t red[EPD_BUF_SIZE];

static inline void px(int x, int y, int black, int is_red)
{
    if ((unsigned)x >= EPD_W || (unsigned)y >= EPD_H) return;
    uint32_t idx = (uint32_t)y * EPD_W_BYTES + (uint32_t)x / 8u;
    uint8_t bit = (uint8_t)(0x80u >> (x & 7));
    /* RED takes priority on this panel: when red, BW must be white. */
    if (is_red) { red[idx] |= bit; bw[idx] |= bit; }
    else { red[idx] &= (uint8_t)~bit; if (black) bw[idx] &= (uint8_t)~bit; else bw[idx] |= bit; }
}
static void fill(int x, int y, int w, int h, int black, int is_red)
{
    for (int yy = y; yy < y + h; yy++)
        for (int xx = x; xx < x + w; xx++)
            px(xx, yy, black, is_red);
}

static void build_tricolor(void)
{
    for (uint32_t i = 0; i < EPD_BUF_SIZE; i++) { bw[i] = 0xFF; red[i] = 0x00; }
    /* border */
    fill(0,0,EPD_W,4,1,0); fill(0,EPD_H-4,EPD_W,4,1,0);
    fill(0,0,4,EPD_H,1,0); fill(EPD_W-4,0,4,EPD_H,1,0);
    /* black / white / red bars */
    fill(10, 10, 34, 50, 1, 0); fill(47, 10, 34, 50, 0, 0); fill(84, 10, 34, 50, 0, 1);
    fill(10, 64, 34, 4, 1, 0);
    fill(47,64,34,1,1,0); fill(47,67,34,1,1,0); fill(47,64,1,4,1,0); fill(80,64,1,4,1,0);
    fill(84, 64, 34, 4, 0, 1);
    /* red checkerboard */
    for (int y = 80; y < 160; y++)
        for (int x = 10; x < 118; x++)
            px(x, y, 0, (((x - 10) / 8) + ((y - 80) / 8)) & 1);
    /* black/red/white stripes */
    for (int y = 170; y < 220; y++) {
        int s = ((y - 170) / 6) % 3;
        for (int x = 10; x < 118; x++) px(x, y, s == 0, s == 1);
    }
    /* mixed block */
    fill(10,230,108,56,0,1); fill(16,236,96,44,0,0);
    fill(20,242,30,8,1,0); fill(55,242,30,8,1,0); fill(20,254,65,8,0,1); fill(20,268,88,4,1,0);
    fill(100,270,18,18,0,1); fill(104,274,10,10,0,0); fill(107,277,4,4,0,1);
}

__attribute__((noreturn, section(".text.start")))
void start(void)
{
    cc2640_gpio_power_on();
    leds_init();
    epd_pins_init();
    led_blink_alive(4);

    build_tricolor();
    led_set(true, true);
    (void)epd_init_ssd1675_296x128();
    led_set(false, true);
    (void)epd_draw_bwr(bw, red, false);
    (void)epd_sleep();

    epd_heartbeat_loop();
}
