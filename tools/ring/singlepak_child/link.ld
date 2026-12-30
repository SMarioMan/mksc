ENTRY(mb_patch_header)

SECTIONS
{
    . = 0x020300DC;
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

ASSERT(. <= 0x020309B0, "singlepakChildPatch.bin exceeds 0x8D4-byte (2260B) budget at 0x020300DC..0x020309AF")
