.ifdef MKSC_RING
    .section .rodata
    .align 2
    .global ring_bootloader_bin
    .global ring_bootloader_bin_end
ring_bootloader_bin:
    .incbin "build-ring/ringBootloader.mb"
ring_bootloader_bin_end:
    .align 2
.include "build-ring/singlepak-chars.inc"
.endif
