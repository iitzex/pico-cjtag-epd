/* SPDX-License-Identifier: MIT */

/*
 * led_breath2_flash.c - CC2640R2 LED example for FLASH execution.
 *
 * DIO3: red LED breathing
 * DIO4: blue LED breathing (different frequency)
 *
 * Bare-metal Cortex-M3 image with a minimal vector table.
 * Linked at 0x00000000 so it can be programmed to flash and boot.
 *
 * Build:
 *   arm-none-eabi-gcc -mcpu=cortex-m3 -mthumb -Os -ffreestanding -nostdlib \
 *     -ffunction-sections -fdata-sections -Wl,--gc-sections \
 *     -T examples/flash.ld \
 *     -o build/examples/led_breath2_flash.elf examples/led_breath2_flash.c
 *   arm-none-eabi-objcopy -O binary build/examples/led_breath2_flash.elf \
 *     build/examples/led_breath2_flash.bin
 */
#include <stdint.h>

#define REG(addr)    (*(volatile uint32_t *)(addr))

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

#define RAMP_MAX 200u
#define RED_HOLD   3u
#define BLUE_HOLD  1u

void reset_handler(void);
void default_handler(void);

static void delay_loop(volatile uint32_t n) {
    while (n--) __asm__ volatile("nop");
}

static void step_breath(uint32_t *brightness, int32_t *dir) {
    if (*dir > 0) {
        (*brightness)++;
        if (*brightness >= RAMP_MAX) { *brightness = RAMP_MAX; *dir = -1; }
    } else {
        if (*brightness == 0) { *dir = 1; }
        else {
            (*brightness)--;
            if (*brightness == 0) *dir = 1;
        }
    }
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

static void main_loop(void) {
    gpio_power_on();

    IOCFG3 = IOCFG_GPIO_OUT;
    IOCFG4 = IOCFG_GPIO_OUT;
    GPIO_DOE |= PINS;
    GPIO_DOUTCLR = PINS;

    uint32_t red = 0, blue = 0, red_tick = 0, blue_tick = 0;
    int32_t red_dir = 1, blue_dir = 1;

    for (;;) {
        for (uint32_t i = 0; i < RAMP_MAX; i++) {
            if (i < red)  GPIO_DOUTSET = PIN3; else GPIO_DOUTCLR = PIN3;
            if (i < blue) GPIO_DOUTSET = PIN4; else GPIO_DOUTCLR = PIN4;
            delay_loop(60);
        }
        if (++red_tick >= RED_HOLD) { red_tick = 0; step_breath(&red, &red_dir); }
        if (++blue_tick >= BLUE_HOLD) { blue_tick = 0; step_breath(&blue, &blue_dir); }
    }
}

void reset_handler(void) {
    main_loop();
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
    0, 0, 0, 0,
    (uint32_t)default_handler, /* SVCall */
    (uint32_t)default_handler, /* Debug */
    0,
    (uint32_t)default_handler, /* PendSV */
    (uint32_t)default_handler, /* SysTick */
};
