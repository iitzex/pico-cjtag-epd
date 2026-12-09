/* SPDX-License-Identifier: MIT */

/*
 * epd29_white.c - CC2640R2 + 2.9" e-paper white-screen test (SRAM).
 * Wiring: DIO5=MOSI DIO6=SCLK DIO7=CS DIO8=DC DIO9=RST DIO10=BUSY, DIO3/4 LEDs.
 */
#include "../common/epd29_ssd1675.h"

__attribute__((noreturn, section(".text.start")))
void start(void)
{
    cc2640_gpio_power_on();
    leds_init();
    epd_pins_init();
    led_blink_alive(4);

    led_set(true, true);
    (void)epd_init_ssd1675_296x128();
    led_set(false, true);
    epd_fill_ram(0x24, 0xFF, PIN_BLUE); /* white */
    epd_fill_ram(0x26, 0x00, PIN_RED);  /* no red */
    (void)epd_update_full();
    (void)epd_sleep();

    epd_heartbeat_loop();
}
