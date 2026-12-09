/* SPDX-License-Identifier: MIT */

/*
 * epd29_shapes_flash.c - Flash-bootable version of epd29_shapes.c
 * B/W/R shape test: black circle, red triangle, white background.
 */
#define EPD_NO_START
#include "epd29_shapes.c"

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
