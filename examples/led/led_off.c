/* SPDX-License-Identifier: MIT */

/*
 * led_off.c - CC2640R2 target example for cjtagctl
 *
 * Turns DIO3 (red LED) and DIO4 (blue LED) off and holds them off.
 *
 * Bare-metal Thumb-2 code for Cortex-M3. Runs from SRAM when loaded by the
 * cjtagctl host (examples/README.md). No TI SDK/DriverLib dependency.
 *
 * Build (from repo root):
 *   arm-none-eabi-gcc -mcpu=cortex-m3 -mthumb -Os -ffreestanding -nostdlib \
 *     -Wl,-Ttext=0x20000000 -Wl,-e,start -o build/examples/led/led_off.elf \
 *     examples/led/led_off.c
 *   arm-none-eabi-objcopy -O binary build/examples/led/led_off.elf \
 *     build/examples/led/led_off.bin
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

__attribute__((noreturn, section(".text.start")))
void start(void) {
    /* Configure DIO3/DIO4 as GPIO outputs.
     * Drive high to turn LEDs off on active-low boards (common on CC2640 kits).
     * If your board is active-high, swap DOUTSET/DOUTCLR below.
     */
    IOCFG3 = IOCFG_GPIO_OUT;
    IOCFG4 = IOCFG_GPIO_OUT;
    GPIO_DOE |= PINS;
    GPIO_DOUTSET = PINS;

    for (;;) {
        __asm__ volatile("wfi");
    }
}
