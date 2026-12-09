/* Minimal CC2640R2 flash link script for bare-metal example. */
MEMORY {
  FLASH (rx) : ORIGIN = 0x00000000, LENGTH = 0x0001F000 /* reserve last 4KB (CCFG) */
  SRAM  (rwx): ORIGIN = 0x20000000, LENGTH = 0x00005000
}

ENTRY(reset_handler)

SECTIONS {
  .text : {
    KEEP(*(.vectors))
    *(.text*)
    *(.rodata*)
  } > FLASH

  .data : {
    *(.data*)
  } > SRAM AT > FLASH

  .bss (NOLOAD) : {
    *(.bss*)
    *(COMMON)
  } > SRAM
}
