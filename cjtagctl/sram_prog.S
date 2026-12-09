/* SPDX-License-Identifier: MIT */

@ Minimal Cortex-M3 program used by --sram-run.
@
@ It is assembled to raw Thumb machine code and loaded into SRAM by the host;
@ the CPU's PC is pointed at `start`.  The program:
@   1. computes 1 + 2 + ... + 100 (= 5050) and stores it at RESULT,
@   2. drives DIO6 high/low 10 times as a visual "it ran" signal,
@   3. stores the magic value at FLAG so the host knows it finished,
@   4. loops forever.
@
@ The host disables SysTick, the NVIC interrupts and the MPU around the run
@ (and restores them afterwards), so the program does not need `cpsid i`.
@ That keeps PRIMASK untouched for the firmware we return to.
@
@ Regenerate the embedded bytes with:
@   arm-none-eabi-as -mcpu=cortex-m3 -o sram_prog.o sram_prog.S
@   arm-none-eabi-objcopy -O binary sram_prog.o sram_prog.bin
@   arm-none-eabi-objdump -d sram_prog.o
@
@ Keep the .S and the embedded copy in python3 -m cjtagctl in sync.

    .syntax unified
    .thumb

    .equ RESULT,        0x20000200
    .equ FLAG,          0x20000204
    .equ IOCFG6,        0x40081018
    .equ GPIO_DOE,      0x400220D0
    .equ GPIO_DOUTSET,  0x40022090
    .equ GPIO_DOUTCLR,  0x400220A0
    .equ PIN6,          0x40

    .text
    .global start
    .thumb_func
start:
    @ sum = 1 + 2 + ... + 100 = 5050
    movs    r0, #0
    movs    r1, #1
    movs    r2, #100
1:
    adds    r0, r0, r1
    adds    r1, r1, #1
    cmp     r1, r2
    bls     1b

    ldr     r3, =RESULT
    str     r0, [r3]

    @ DIO6 -> GPIO output, input enabled, no pull
    ldr     r3, =IOCFG6
    ldr     r4, =0x20006000
    str     r4, [r3]
    ldr     r3, =GPIO_DOE
    movs    r4, #PIN6
    str     r4, [r3]

    ldr     r5, =GPIO_DOUTSET
    ldr     r6, =GPIO_DOUTCLR
    movs    r7, #10
2:
    str     r4, [r5]
    ldr     r0, =400000
3:
    subs    r0, r0, #1
    bne     3b
    str     r4, [r6]
    ldr     r0, =400000
4:
    subs    r0, r0, #1
    bne     4b
    subs    r7, r7, #1
    bne     2b

    ldr     r3, =FLAG
    ldr     r4, =0xC0DEF00D
    str     r4, [r3]
5:
    b       5b

    .ltorg
