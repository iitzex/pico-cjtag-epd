/* SPDX-License-Identifier: MIT */

@ SRAM-resident flash erase/program worker for CC2640R2.
@ The host writes a parameter block, points PC here, and starts the core.
@ Mode 0 erases one sector; mode 1 programs a byte range from the SRAM buffer
@ through the ROM DriverLib FlashProgram() API.  The result is stored at
@ FLASH_PROG_RESULT and the completion flag at FLASH_PROG_DONE.

    .syntax unified
    .thumb

    .equ FLASH_ERASE_PTR,   0x100002B4
    .equ FLASH_PROGRAM_PTR, 0x100002B8
    .equ FLASH_PROG_PARAMS, 0x20000090
    .equ P_MODE,            0
    .equ P_ADDR,            4
    .equ P_COUNT,           8
    .equ P_BUF,             12
    .equ FLASH_PROG_RESULT, 0x20000080
    .equ FLASH_PROG_DONE,   0x20000088
    .equ FLASH_PROG_MAGIC,  0xC0DEF1A5
    .equ FLASH_PROG_ERROR,  0xDEADF1A5

    .text
    .global start
    .thumb_func
start:
    ldr     r1, =FLASH_PROG_PARAMS
    ldr     r0, [r1, #P_MODE]
    cmp     r0, #0
    bne     program

    ldr     r3, =FLASH_ERASE_PTR
    ldr     r3, [r3]
    ldr     r0, [r1, #P_ADDR]
    blx     r3
    b       store

program:
    ldr     r3, =FLASH_PROGRAM_PTR
    ldr     r3, [r3]
    ldr     r0, [r1, #P_BUF]
    ldr     r2, [r1, #P_COUNT]
    ldr     r1, [r1, #P_ADDR]
    blx     r3

store:
    ldr     r1, =FLASH_PROG_RESULT
    str     r0, [r1]
    ldr     r1, =FLASH_PROG_DONE
    cmp     r0, #0
    bne     failed
    ldr     r0, =FLASH_PROG_MAGIC
    b       write_done

failed:
    ldr     r0, =FLASH_PROG_ERROR
write_done:
    str     r0, [r1]
wait:
    b       wait

    .ltorg
