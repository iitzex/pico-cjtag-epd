/* SPDX-License-Identifier: MIT */

/*
 * epd29_pick.c - Show 3-color logo image on 2.9" B/W/R e-paper (SRAM).
 * Assets/header: assets/logo*.png and pick_image.h
 */
#include "../common/epd29_ssd1675.h"
#include "pick_image.h"

__attribute__((noreturn)) static void app(void)
{
    cc2640_gpio_power_on();
    leds_init();
    epd_pins_init();
    led_blink_alive(4);

    led_set(true, true);
    (void)epd_init_ssd1675_296x128();
    led_set(false, true);
    (void)epd_draw_bwr(PICK_IMG_BW, PICK_IMG_RED, true);
    (void)epd_sleep();

    epd_heartbeat_loop();
}

#ifndef EPD_NO_START
__attribute__((noreturn, section(".text.start"))) void start(void) { app(); }
#endif
