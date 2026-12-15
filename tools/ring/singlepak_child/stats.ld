ENTRY(mb_initDriverStats)

SECTIONS
{
    . = 0x02010A58;
    .text : {
        *(.text*)
        *(.rodata*)
    }
    /DISCARD/ : {
        *(.comment*)
        *(.ARM.*)
        *(.eh_frame*)
    }
}

ASSERT(. <= 0x02010B74, "singlepakChildStats.bin exceeds 0x11C-byte (284B) budget at 0x02010A58..0x02010B73")
