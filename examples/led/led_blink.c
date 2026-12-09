/* SPDX-License-Identifier: MIT */

/*
 * led_blink.c - CC2640R2 target example for cjtagctl
 *
 * DIO3: red LED breathing (software PWM)
 * DIO4: blue LED 1 Hz blink (500 ms on / 500 ms off)
 *
 * Bare-metal Thumb-2 code for Cortex-M3. Runs from SRAM when loaded by the
 * cjtagctl host (examples/README.md). No TI SDK/DriverLib dependency.
 *
 * Build (from repo root):
 *   arm-none-eabi-gcc -mcpu=cortex-m3 -mthumb -Os -ffreestanding -nostdlib \
 *     -Wl,-Ttext=0x20000000 -Wl,-e,start -o build/examples/led_blink.elf \
 *     examples/led_blink.c
 *   arm-none-eabi-objcopy -O binary build/examples/led_blink.elf \
 *     build/examples/led_blink.bin
 */
#include <stdint.h>

#define IOCFG3       (*(volatile uint32_t *)0x4008100Cu)
#define IOCFG4       (*(volatile uint32_t *)0x40081010u)
#define GPIO_DOE     (*(volatile uint32_t *)0x400220D0u)
#define GPIO_DOUTSET (*(volatile uint32_t *)0x40022090u)
#define GPIO_DOUTCLR (*(volatile uint32_t *)0x400220A0u)

#define PIN3  (1u << 3)
#define PIN4  (1u << 4)
#define PINS  (PIN3 | PIN4)

/* IOCFG: output, input buffer enabled, no pulls (matches cjtagctl IOCFG_GPIO). */
#define IOCFG_GPIO_OUT 0x20006000u

/* Timing tuned roughly for 48 MHz system clock. */
#define RAMP_MAX     200u
#define HOLD_FRAMES  380u
#define BLINK_RELOAD 38000u

static void delay_loop(volatile uint32_t n) {
    while (n--) {
        __asm__ volatile("nop");
    }
}

__attribute__((noreturn, section(".text.start")))
void start(void) {
    /* Configure DIO3/DIO4 as GPIO outputs. */
    IOCFG3 = IOCFG_GPIO_OUT;
    IOCFG4 = IOCFG_GPIO_OUT;
    GPIO_DOE |= PINS;
    GPIO_DOUTCLR = PINS;

    uint32_t brightness = 0;
    int32_t dir = 1;
    uint32_t blink = BLINK_RELOAD;
    uint32_t blue_on = 0;

    for (;;) {
        for (uint32_t hold = 0; hold < HOLD_FRAMES; hold++) {
            /* DIO3 software PWM (fixed frame length). */
            if (brightness) {
                GPIO_DOUTSET = PIN3;
                delay_loop(brightness);
            }
            if (brightness < RAMP_MAX) {
                GPIO_DOUTCLR = PIN3;
                delay_loop(RAMP_MAX - brightness);
            }

            /* DIO4: 1 Hz blink. */
            if (--blink == 0) {
                blink = BLINK_RELOAD;
                if (blue_on) {
                    GPIO_DOUTCLR = PIN4;
                    blue_on = 0;
                } else {
                    GPIO_DOUTSET = PIN4;
                    blue_on = 1;
                }
            }
        }

        /* Breathing ramp up/down. */
        if (dir > 0) {
            brightness++;
            if (brightness >= RAMP_MAX) {
                brightness = RAMP_MAX;
                dir = -1;
            }
        } else {
            if (brightness == 0) {
                dir = 1;
            } else {
                brightness--;
                if (brightness == 0) dir = 1;
            }
        }
    }
}
