/* SPDX-License-Identifier: MIT */

/*
 * epd29_pick_flash.c - Flash-bootable version of epd29_pick.
 * Shows 3-color logo image on 2.9" B/W/R e-paper (SSD1675), then sleeps.
 */
#define EPD_NO_START
#include "epd29_pick.c"

void reset_handler(void);
void default_handler(void);

__attribute__((section(".vectors")))
const uint32_t vectors[] = {
    0x20005000u,
    (uint32_t)reset_handler,
    (uint32_t)default_handler,
    (uint32_t)default_handler,
    (uint32_t)default_handler,
    (uint32_t)default_handler,
    (uint32_t)default_handler,
    0, 0, 0, 0,
    (uint32_t)default_handler,
    (uint32_t)default_handler,
    0,
    (uint32_t)default_handler,
    (uint32_t)default_handler,
};

void default_handler(void) { for (;;) { } }
void reset_handler(void) { app(); }
