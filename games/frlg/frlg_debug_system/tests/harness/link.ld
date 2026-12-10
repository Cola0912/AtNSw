ENTRY(_start)
SECTIONS {
  . = 0x08000000;
  .text : { *(.text.start) *(.text*) *(.rodata*) }
  . = 0x02000000;
  .ewram_res (NOLOAD) : { *(.ewram_res) }
  .data : AT(LOADADDR(.text) + SIZEOF(.text)) { __data_lma = LOADADDR(.data); __data_start = .; *(.data*) __data_end = .; }
  .bss (NOLOAD) : { __bss_start = .; *(.bss*) *(COMMON) __bss_end = .; }
}
