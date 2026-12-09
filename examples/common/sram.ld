/* Minimal SRAM link script for CC2640R2 bare-metal examples (loaded by cjtagctl). */
MEMORY {
  SRAM (rwx) : ORIGIN = 0x20000000, LENGTH = 0x00005000
}
ENTRY(start)
SECTIONS {
  .text : {
    KEEP(*(.text.start))
    *(.text*)
    *(.rodata*)
    *(.glue_7) *(.glue_7t)
  } > SRAM
  .data : { *(.data*) } > SRAM
  .bss (NOLOAD) : { *(.bss*) *(COMMON) } > SRAM
}
