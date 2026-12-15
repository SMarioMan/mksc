ENTRY(mb_patch_header)

SECTIONS
{
    . = 0x020373E8;
    .text : {
        KEEP(*(.text.header))
        *(.text*)
        *(.rodata*)
    }
    /DISCARD/ : {
        *(.comment*)
        *(.ARM.*)
        *(.eh_frame*)
    }
}

ASSERT(. <= 0x02037800, "singlepakChildPatch.bin exceeds 0x418-byte (1048B) budget at 0x020373E8..0x020377FF")
