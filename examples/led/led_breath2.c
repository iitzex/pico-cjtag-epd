/* SPDX-License-Identifier: MIT */

/*
 * led_breath2.c - CC2640R2 target example for cjtagctl
 *
 * DIO3: red LED breathing
 * DIO4: blue LED breathing (different frequency from DIO3)
 *
 * Bare-metal Thumb-2 code for Cortex-M3. Runs from SRAM when loaded by the
 * cjtagctl host (examples/README.md). No TI SDK/DriverLib dependency.
 *
 * Build (from repo root):
 *   arm-none-eabi-gcc -mcpu=cortex-m3 -mthumb -Os -ffreestanding -nostdlib \
 *     -Wl,-Ttext=0x20000000 -Wl,-e,start -o build/examples/led_breath2.elf \
 *     examples/led_breath2.c
 *   arm-none-eabi-objcopy -O binary build/examples/led_breath2.elf \
 *     build/examples/led_breath2.bin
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

/* IOCFG: output, input buffer enabled, no pulls. */
#define IOCFG_GPIO_OUT 0x20006000u

/* Software PWM resolution. */
#define RAMP_MAX 200u

/* Brightness updates every N PWM frames => different breathing frequencies.
 * Larger value = slower breathing. */
#define RED_HOLD   3u   /* slower */
#define BLUE_HOLD  1u   /* faster */

static void delay_loop(volatile uint32_t n) {
    while (n--) {
        __asm__ volatile("nop");
    }
}

static void step_breath(uint32_t *brightness, int32_t *dir) {
    if (*dir > 0) {
        (*brightness)++;
        if (*brightness >= RAMP_MAX) {
            *brightness = RAMP_MAX;
            *dir = -1;
        }
    } else {
        if (*brightness == 0) {
            *dir = 1;
        } else {
            (*brightness)--;
            if (*brightness == 0) {
                *dir = 1;
            }
        }
    }
}

__attribute__((noreturn, section(".text.start")))
void start(void) {
    /* Configure DIO3/DIO4 as GPIO outputs. */
    IOCFG3 = IOCFG_GPIO_OUT;
    IOCFG4 = IOCFG_GPIO_OUT;
    GPIO_DOE |= PINS;
    GPIO_DOUTCLR = PINS;

    uint32_t red = 0;
    uint32_t blue = 0;
    int32_t red_dir = 1;
    int32_t blue_dir = 1;
    uint32_t red_tick = 0;
    uint32_t blue_tick = 0;

    for (;;) {
        /* One software-PWM frame. Both LEDs share the frame, but their
         * brightness levels change at different rates. */
        for (uint32_t i = 0; i < RAMP_MAX; i++) {
            if (i < red)   GPIO_DOUTSET = PIN3;
            else           GPIO_DOUTCLR = PIN3;
            if (i < blue)  GPIO_DOUTSET = PIN4;
            else           GPIO_DOUTCLR = PIN4;
            delay_loop(60);
        }

        if (++red_tick >= RED_HOLD) {
            red_tick = 0;
            step_breath(&red, &red_dir);
        }
        if (++blue_tick >= BLUE_HOLD) {
            blue_tick = 0;
            step_breath(&blue, &blue_dir);
        }
    }
}
