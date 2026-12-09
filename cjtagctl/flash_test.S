/* SPDX-License-Identifier: MIT */

@ SRAM-resident flash erase/program test for CC2640R2.
@ The host stages a test pattern at FLASH_TEST_BUFFER, then starts this stub.
@ It erases one non-CCFG sector and programs the pattern through ROM DriverLib.

    .syntax unified
    .thumb

    .equ FLASH_ERASE_PTR,   0x100002B4
    .equ FLASH_PROGRAM_PTR, 0x100002B8
    .equ FLASH_TEST_ADDR,   0x0001E000
    .equ FLASH_TEST_RESULT, 0x20000080
    .equ FLASH_TEST_DONE,   0x20000088
    .equ FLASH_TEST_BUFFER, 0x20000100
    .equ FLASH_TEST_MAGIC,  0xC0DEF1A5
    .equ FLASH_TEST_ERROR,  0xDEADF1A5
    .equ FLASH_TEST_BYTES,  64

    .text
    .global start
    .thumb_func
start:
    ldr     r3, =FLASH_ERASE_PTR
    ldr     r3, [r3]
    ldr     r0, =FLASH_TEST_ADDR
    blx     r3
    ldr     r1, =FLASH_TEST_RESULT
    str     r0, [r1]
    cmp     r0, #0
    bne     failed

    ldr     r3, =FLASH_PROGRAM_PTR
    ldr     r3, [r3]
    ldr     r0, =FLASH_TEST_BUFFER
    ldr     r1, =FLASH_TEST_ADDR
    movs    r2, #FLASH_TEST_BYTES
    blx     r3
    ldr     r1, =FLASH_TEST_RESULT
    str     r0, [r1, #4]
    cmp     r0, #0
    bne     failed

    ldr     r1, =FLASH_TEST_DONE
    ldr     r0, =FLASH_TEST_MAGIC
    str     r0, [r1]
    b       wait

failed:
    ldr     r1, =FLASH_TEST_DONE
    ldr     r0, =FLASH_TEST_ERROR
    str     r0, [r1]
wait:
    b       wait

    .ltorg
