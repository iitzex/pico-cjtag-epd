/* SPDX-License-Identifier: MIT */

/*
 * Minimal CC2640R2L GPRAM program: toggle all 32 DIOs at ~1 Hz.
 *
 * It is loaded and started by the cjtagctl GDB server through the AHB-AP,
 * so it must be freestanding: no SDK, no libc, no interrupt vectors.  The
 * code lives in GPRAM at 0x11000000, which is inside the FPB rev0 code
 * region (0x00000000-0x1FFFFFFF), so GDB hardware breakpoints work even
 * though FPB rev0 cannot compare SRAM addresses.
 *
 * Clock: the CC2640R2L system clock is 48 MHz after reset.  SysTick is
 * polled (TICKINT=0) and toggles GPIO_DOUTTGL once per 0.5 s, giving a 1 Hz
 * square wave on every DIO configured as an output.
 */

#include <stdint.h>

#define REG(address) (*(volatile uint32_t *)(address))

#define PRCM_BASE             0x40082000u
#define PRCM_CLKLOADCTL       (PRCM_BASE + 0x28u)
#define PRCM_GPIOCLKGR        (PRCM_BASE + 0x48u)
#define PRCM_PDCTL0           (PRCM_BASE + 0x12cu)
#define PRCM_PDCTL1           (PRCM_BASE + 0x17cu)
#define PRCM_PDCTL0_PERIPH_ON (1u << 2)
#define PRCM_PDCTL1_CPU_ON    (1u << 1)
#define PRCM_CLKLOAD          1u

#define GPIO_BASE    0x40022000u
#define GPIO_DOUT    (GPIO_BASE + 0x80u)
#define GPIO_DOUTTGL (GPIO_BASE + 0xB0u)
#define GPIO_DIN     (GPIO_BASE + 0xC0u)
#define GPIO_DOE     (GPIO_BASE + 0xD0u)

#define IOC_BASE   0x40081000u
#define IOCFG_GPIO 0x20006000u  /* GPIO output, input enabled, no pull */

#define SYST_BASE           0xE000E010u
#define SYST_CSR            (SYST_BASE + 0x00u)
#define SYST_RVR            (SYST_BASE + 0x04u)
#define SYST_CVR            (SYST_BASE + 0x08u)
#define SYST_CSR_ENABLE     (1u << 0)
#define SYST_CSR_CLKSOURCE  (1u << 2)
#define SYST_CSR_COUNTFLAG  (1u << 16)

#define SYSCLK_HZ      48000000u
/* SysTick is 24-bit, so 0.5 s at 48 MHz (24,000,000) does not fit in RVR.
 * Count two 0.25 s periods instead. */
#define SYSTICK_RELOAD (SYSCLK_HZ / 4u - 1u)  /* 0.25 s */
#define SYSTICK_PER_HALF 2u

/* LaunchPad LED DIOs, exposed as symbols for the hardware test. */
#define DIO6 (1u << 6)
#define DIO7 (1u << 7)

extern uint32_t __bss_start__;
extern uint32_t __bss_end__;
extern uint32_t __stack_top__;

int main(void);

/* GDB reads these symbols to verify progress and pin state. */
volatile uint32_t toggle_count;
volatile uint32_t dout_last;
volatile uint32_t din_last;
volatile uint32_t doe_readback;

/* Startup: set the stack pointer, zero .bss, then run main().
 *
 * This must be naked: the compiler would otherwise emit a prologue that
 * pushes onto the caller's stack before the inline asm sets SP.  The reset
 * handler is the ELF entry point and is loaded into GPRAM by GDB, so it
 * also disables interrupts (there is no vector table in this program). */
__attribute__((naked, noreturn)) void reset_handler(void)
{
	__asm volatile (
		"cpsid   i\n\t"
		"ldr     r0, =__stack_top__\n\t"
		"mov     sp, r0\n\t"
		"ldr     r1, =__bss_start__\n\t"
		"ldr     r2, =__bss_end__\n\t"
		"movs    r3, #0\n\t"
		"1:      cmp     r1, r2\n\t"
		"bhs     2f\n\t"
		"str     r3, [r1]\n\t"
		"adds    r1, #4\n\t"
		"b       1b\n\t"
		"2:      bl      main\n\t"
		"3:      b       3b\n\t"
	);
}

void configure_all_dio(void)
{
	uint32_t dio;

	REG(PRCM_PDCTL1) |= PRCM_PDCTL1_CPU_ON;
	REG(PRCM_PDCTL0) |= PRCM_PDCTL0_PERIPH_ON;
	REG(PRCM_GPIOCLKGR) = 1u;
	REG(PRCM_CLKLOADCTL) = PRCM_CLKLOAD;

	for (dio = 0u; dio < 32u; ++dio)
		REG(IOC_BASE + 4u * dio) = IOCFG_GPIO;

	REG(GPIO_DOUT) = 0u;
	REG(GPIO_DOE) = 0xFFFFFFFFu;
	doe_readback = REG(GPIO_DOE);
}

void systick_start(void)
{
	REG(SYST_RVR) = SYSTICK_RELOAD;
	REG(SYST_CVR) = 0u;
	REG(SYST_CSR) = SYST_CSR_CLKSOURCE | SYST_CSR_ENABLE;
}

void delay_half_second(void)
{
	uint32_t periods;

	for (periods = 0u; periods < SYSTICK_PER_HALF; ++periods) {
		while ((REG(SYST_CSR) & SYST_CSR_COUNTFLAG) == 0u)
			;
	}
}

void toggle_all_dio(void)
{
	REG(GPIO_DOUTTGL) = 0xFFFFFFFFu;
	++toggle_count;
	dout_last = REG(GPIO_DOUT);
	din_last = REG(GPIO_DIN);
}

int main(void)
{
	configure_all_dio();
	systick_start();

	for (;;) {
		delay_half_second();
		toggle_all_dio();
	}
}
