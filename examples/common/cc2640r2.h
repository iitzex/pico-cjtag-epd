/* SPDX-License-Identifier: MIT */

/* Minimal CC2640R2 bare-metal register defs/helpers for examples. */
#ifndef CC2640R2_EXAMPLE_H
#define CC2640R2_EXAMPLE_H

#include <stdint.h>
#include <stdbool.h>

#define REG(addr) (*(volatile uint32_t *)(uintptr_t)(addr))

/* PRCM */
#define PRCM_BASE        0x40082000u
#define PRCM_GPIOCLKGR   REG(PRCM_BASE + 0x48u)
#define PRCM_CLKLOADCTL  REG(PRCM_BASE + 0x28u)
#define PRCM_PDCTL0      REG(PRCM_BASE + 0x12Cu)
#define PRCM_PDSTAT0     REG(PRCM_BASE + 0x140u)
#define PRCM_PDCTL1      REG(PRCM_BASE + 0x17Cu)
#define PRCM_PDSTAT1     REG(PRCM_BASE + 0x194u)

/* IOC / GPIO */
#define IOC_BASE     0x40081000u
#define IOCFG(n)     REG(IOC_BASE + 4u * (uint32_t)(n))
#define GPIO_BASE    0x40022000u
#define GPIO_DOUTSET REG(GPIO_BASE + 0x90u)
#define GPIO_DOUTCLR REG(GPIO_BASE + 0xA0u)
#define GPIO_DOUTTGL REG(GPIO_BASE + 0xB0u)
#define GPIO_DIN     REG(GPIO_BASE + 0xC0u)
#define GPIO_DOE     REG(GPIO_BASE + 0xD0u)

#define PIN(n) (1u << (uint32_t)(n))

/* IOCFG values used by examples (GPIO function, no pull, output/input buffer on) */
#define IOCFG_GPIO_OUT 0x00006000u
#define IOCFG_GPIO_IN  0x20006000u

static inline void delay_cycles(volatile uint32_t n) { while (n--) __asm__ volatile("nop"); }
static inline void delay_ms(uint32_t ms) { while (ms--) delay_cycles(6000); }
static inline void pin_hi(uint32_t mask) { GPIO_DOUTSET = mask; }
static inline void pin_lo(uint32_t mask) { GPIO_DOUTCLR = mask; }
static inline void pin_tgl(uint32_t mask) { GPIO_DOUTTGL = mask; }
static inline uint32_t pin_read(uint32_t mask) { return (GPIO_DIN & mask) != 0; }

static inline void cc2640_gpio_power_on(void)
{
    PRCM_PDCTL0 |= (1u << 2); /* PERIPH power domain */
    PRCM_PDCTL1 |= (1u << 1); /* CPU/periph-on request as used by examples */
    for (volatile uint32_t i = 0; i < 200000; i++) {
        if ((PRCM_PDSTAT0 & (1u << 2)) && (PRCM_PDSTAT1 & (1u << 1))) break;
    }
    PRCM_GPIOCLKGR = 1u;
    PRCM_CLKLOADCTL = 1u;
    for (volatile uint32_t i = 0; i < 200000; i++) {
        if (PRCM_CLKLOADCTL & 1u) break; /* LOAD_DONE */
    }
    delay_cycles(2000);
}

#endif
