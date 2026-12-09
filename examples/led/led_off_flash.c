/* SPDX-License-Identifier: MIT */

/*
 * led_off_flash.c - CC2640R2 LED-off example for FLASH execution.
 *
 * Turns DIO3 (red LED) and DIO4 (blue LED) off and holds them off.
 *
 * Bare-metal Cortex-M3 image with a minimal vector table.
 * Linked at 0x00000000 so it can be programmed to flash and boot.
 *
 * Build:
 *   arm-none-eabi-gcc -mcpu=cortex-m3 -mthumb -Os -ffreestanding -nostdlib \
 *     -ffunction-sections -fdata-sections -Wl,--gc-sections \
 *     -T examples/flash.ld \
 *     -o build/examples/led/led_off_flash.elf examples/led/led_off_flash.c
 *   arm-none-eabi-objcopy -O binary build/examples/led/led_off_flash.elf \
 *     build/examples/led/led_off_flash.bin
 */
#include <stdint.h>

#define REG(addr) (*(volatile uint32_t *)(uintptr_t)(addr))

#define PRCM_BASE       0x40082000u
#define PRCM_GPIOCLKGR  REG(PRCM_BASE + 0x48u)
#define PRCM_CLKLOADCTL REG(PRCM_BASE + 0x28u)
#define PRCM_PDCTL0     REG(PRCM_BASE + 0x12Cu)
#define PRCM_PDSTAT0    REG(PRCM_BASE + 0x140u)
#define PRCM_PDCTL1     REG(PRCM_BASE + 0x17Cu)
#define PRCM_PDSTAT1    REG(PRCM_BASE + 0x194u)

#define IOCFG3       REG(0x4008100Cu)
#define IOCFG4       REG(0x40081010u)
#define GPIO_DOE     REG(0x400220D0u)
#define GPIO_DOUTSET REG(0x40022090u)
#define GPIO_DOUTCLR REG(0x400220A0u)

#define PIN3  (1u << 3)
#define PIN4  (1u << 4)
#define PINS  (PIN3 | PIN4)
#define IOCFG_GPIO_OUT 0x20006000u

void reset_handler(void);
void default_handler(void);

static void delay_loop(volatile uint32_t n) {
    while (n--) __asm__ volatile("nop");
}

static void gpio_power_on(void) {
    /* Power on PERIPH domain and request CPU on (safe if already on). */
    PRCM_PDCTL0 |= (1u << 2); /* PERIPH_ON */
    PRCM_PDCTL1 |= (1u << 1); /* CPU_ON */
    /* Wait for peripheral power domain. */
    for (volatile uint32_t i = 0; i < 100000; i++) {
        if ((PRCM_PDSTAT0 & (1u << 2)) && (PRCM_PDSTAT1 & (1u << 1))) break;
    }
    /* Enable GPIO clock and load settings. */
    PRCM_GPIOCLKGR = 1u;
    PRCM_CLKLOADCTL = 1u;
    for (volatile uint32_t i = 0; i < 100000; i++) {
        if (PRCM_CLKLOADCTL & 1u) break; /* wait for LOAD_DONE */
    }
    /* small settle */
    delay_loop(2000);
}

void reset_handler(void) {
    gpio_power_on();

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

void default_handler(void) {
    for (;;) {}
}

/* Vector table at flash base. */
__attribute__((section(".vectors"), used))
const uint32_t vectors[] = {
    0x20005000u,
    (uint32_t)reset_handler,
    (uint32_t)default_handler, /* NMI */
    (uint32_t)default_handler, /* HardFault */
    (uint32_t)default_handler, /* MemManage */
    (uint32_t)default_handler, /* BusFault */
    (uint32_t)default_handler, /* UsageFault */
    0, 0, 0, 0,                 /* Reserved */
    (uint32_t)default_handler, /* SVCall */
    (uint32_t)default_handler, /* DebugMon */
    0,                          /* Reserved */
    (uint32_t)default_handler, /* PendSV */
    (uint32_t)default_handler, /* SysTick */
};
