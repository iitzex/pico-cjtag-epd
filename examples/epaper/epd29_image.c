/* SPDX-License-Identifier: MIT */

/*
 * epd29_image.c - CC2640R2 + 2.9" e-paper B/W pattern test (SRAM).
 */
#include "../common/epd29_ssd1675.h"

static uint8_t image[EPD_BUF_SIZE];

static inline void px(int x, int y, int black)
{
    if ((unsigned)x >= EPD_W || (unsigned)y >= EPD_H) return;
    uint32_t idx = (uint32_t)y * EPD_W_BYTES + (uint32_t)x / 8u;
    uint8_t bit = (uint8_t)(0x80u >> (x & 7));
    if (black) image[idx] &= (uint8_t)~bit;
    else image[idx] |= bit;
}

static void fill_rect(int x, int y, int w, int h, int black)
{
    for (int yy = y; yy < y + h; yy++)
        for (int xx = x; xx < x + w; xx++)
            px(xx, yy, black);
}
static void hline(int x, int y, int w, int black) { fill_rect(x, y, w, 1, black); }
static void vline(int x, int y, int h, int black) { fill_rect(x, y, 1, h, black); }

/* Tiny 5x7 glyphs for a short label. */
static const uint8_t font5x7[][5] = {
    {0x7E,0x11,0x11,0x11,0x7E}, /* C */
    {0x36,0x49,0x49,0x49,0x36}, /* 2 */
    {0x21,0x41,0x45,0x4B,0x31}, /* 6 */
    {0x00,0x41,0x7F,0x41,0x00}, /* I */
    {0x7F,0x09,0x09,0x09,0x06}, /* P */
    {0x3E,0x41,0x41,0x41,0x3E}, /* O */
};
enum { CH_C, CH_2, CH_6, CH_I, CH_P, CH_O };

static void draw_char(int x, int y, int ch, int scale)
{
    if (ch < 0 || ch > CH_O) return;
    for (int col = 0; col < 5; col++) {
        uint8_t bits = font5x7[ch][col];
        for (int row = 0; row < 7; row++)
            if (bits & (1u << row)) fill_rect(x + col * scale, y + row * scale, scale, scale, 1);
    }
}
static void draw_text(int x, int y, const int *chars, int n, int scale)
{
    for (int i = 0; i < n; i++) draw_char(x + i * (6 * scale), y, chars[i], scale);
}

static void build_image(void)
{
    for (uint32_t i = 0; i < EPD_BUF_SIZE; i++) image[i] = 0xFF;
    fill_rect(0, 0, EPD_W, 4, 1);
    fill_rect(0, EPD_H - 4, EPD_W, 4, 1);
    fill_rect(0, 0, 4, EPD_H, 1);
    fill_rect(EPD_W - 4, 0, 4, EPD_H, 1);

    { const int t[] = {CH_C, CH_C, CH_2, CH_6, CH_6, CH_O}; draw_text(10, 12, t, 6, 2); }
    { const int t[] = {CH_P, CH_I, CH_C, CH_O}; draw_text(10, 32, t, 4, 2); }
    hline(10, 56, 108, 1);

    for (int y = 70; y < 150; y++)
        for (int x = 10; x < 74; x++)
            px(x, y, (((x - 10) / 8) + ((y - 70) / 8)) & 1);
    hline(9, 69, 66, 1); hline(9, 150, 66, 1); vline(9, 69, 82, 1); vline(74, 69, 82, 1);

    for (int y = 70; y < 150; y += 6) fill_rect(82, y, 36, 3, 1);
    for (int i = 0; i < 90; i++) { px(10 + i, 165 + i / 2, 1); px(10 + i, 210 - i / 2, 1); }

    fill_rect(10, 225, 108, 8, 1);
    fill_rect(10, 238, 54, 8, 1);
    fill_rect(10, 251, 27, 8, 1);
    fill_rect(100, 270, 18, 18, 1);
    fill_rect(104, 274, 10, 10, 0);
    fill_rect(107, 277, 4, 4, 1);
}

__attribute__((noreturn, section(".text.start")))
void start(void)
{
    cc2640_gpio_power_on();
    leds_init();
    epd_pins_init();
    led_blink_alive(4);

    build_image();
    led_set(true, true);
    (void)epd_init_ssd1675_296x128();
    led_set(false, true);
    (void)epd_draw_bw(image, false);
    (void)epd_sleep();

    epd_heartbeat_loop();
}
