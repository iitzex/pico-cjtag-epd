/*
 * Link the test program into GPRAM (0x11000000, 8 KiB) so FPB rev0 can set
 * hardware breakpoints.  The stack stays in normal SRAM at 0x20005000.
 */
ENTRY(reset_handler)

MEMORY
{
    GPRAM (rwx) : ORIGIN = 0x11000000, LENGTH = 0x1F00
    SRAM  (rwx) : ORIGIN = 0x20000000, LENGTH = 0x5000
}

SECTIONS
{
    .text : {
        *(.text.reset_handler)
        *(.text*)
        *(.rodata*)
    } > GPRAM

    .data : {
        *(.data*)
    } > GPRAM

    .bss (NOLOAD) : {
        __bss_start__ = .;
        *(.bss*)
        *(COMMON)
        __bss_end__ = .;
    } > GPRAM

    __stack_top__ = ORIGIN(SRAM) + LENGTH(SRAM);

    /DISCARD/ : {
        *(.ARM.exidx*)
        *(.ARM.attributes)
    }
}
