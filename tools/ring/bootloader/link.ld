ENTRY(_start)
MEMORY {
    EWRAM : ORIGIN = 0x02000000, LENGTH = 0x4000
}
SECTIONS {
    . = 0x02000000;
    .header : { KEEP(*(.header)) } > EWRAM
    .text   : { *(.text*) *(.rodata*) } > EWRAM
    .data   : { *(.data*) . = ALIGN(16); } > EWRAM
    .bss    : { *(.bss*) *(COMMON) } > EWRAM
}
