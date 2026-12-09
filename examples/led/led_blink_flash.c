/* SPDX-License-Identifier: MIT */

/*
 * led_blink_flash.c - Flash-bootable version of led_blink.c.
 * DIO3: red LED breathing (software PWM)
 * DIO4: blue LED 1 Hz blink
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

#define IOCFG3       (*(volatile uint32_t *)0x4008100Cu)
#define IOCFG4       (*(volatile uint32_t *)0x40081010u)
#define GPIO_DOE     (*(volatile uint32_t *)0x400220D0u)
#define GPIO_DOUTSET (*(volatile uint32_t *)0x40022090u)
#define GPIO_DOUTCLR (*(volatile uint32_t *)0x400220A0u)

#define PIN3  (1u << 3)
#define PIN4  (1u << 4)
#define PINS  (PIN3 | PIN4)
#define IOCFG_GPIO_OUT 0x20006000u

#define RAMP_MAX     200u
#define HOLD_FRAMES  380u
#define BLINK_RELOAD 38000u

void reset_handler(void);
void default_handler(void);

static void delay_loop(volatile uint32_t n) { while (n--) __asm__ volatile("nop"); }

__attribute__((section(".vectors")))
const uint32_t vectors[] = {
    0x20005000u,
    (uint32_t)reset_handler,
    (uint32_t)default_handler,
    (uint32_t)default_handler,
    (uint32_t)default_handler,
    (uint32_t)default_handler,
    (uint32_t)default_handler,
    0,0,0,0,
    (uint32_t)default_handler,
    (uint32_t)default_handler,
    0,
    (uint32_t)default_handler,
    (uint32_t)default_handler,
};

void default_handler(void) { for (;;) { } }

void reset_handler(void) {
    PRCM_PDCTL0 |= (1u << 2);
    PRCM_PDCTL1 |= (1u << 1);
    for (volatile uint32_t i = 0; i < 200000; i++) {
        if ((PRCM_PDSTAT0 & (1u << 2)) && (PRCM_PDSTAT1 & (1u << 1))) break;
    }
    PRCM_GPIOCLKGR = 1u;
    PRCM_CLKLOADCTL = 1u;
    for (volatile uint32_t i = 0; i < 200000; i++) {
        if (PRCM_CLKLOADCTL & 1u) break;
    }
    delay_loop(2000);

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
            if (brightness) {
                GPIO_DOUTSET = PIN3;
                delay_loop(brightness);
                GPIO_DOUTCLR = PIN3;
                delay_loop(RAMP_MAX - brightness + 1u);
            } else {
                GPIO_DOUTCLR = PIN3;
                delay_loop(RAMP_MAX + 1u);
            }

            if (blink == 0) {
                blue_on ^= 1u;
                if (blue_on) GPIO_DOUTSET = PIN4; else GPIO_DOUTCLR = PIN4;
                blink = BLINK_RELOAD;
            } else {
                blink--;
            }
        }

        if (dir > 0) {
            brightness++;
            if (brightness >= RAMP_MAX) { brightness = RAMP_MAX; dir = -1; }
        } else {
            if (brightness == 0) dir = 1;
            else {
                brightness--;
                if (brightness == 0) dir = 1;
            }
        }
    }
}
