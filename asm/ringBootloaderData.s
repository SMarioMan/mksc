.ifdef MKSC_RING
    .section .rodata
.ifdef MKSC_RING_SINGLEPAK_BOOT
    .align 2
    .global ring_bootloader_bin
    .global ring_bootloader_bin_end
ring_bootloader_bin:
    .incbin "build-ring/ringBootloader.mb"
ring_bootloader_bin_end:
.endif
    .align 2
    .global ring_singlePakChildPatch_bin
    .global ring_singlePakChildPatch_bin_end
ring_singlePakChildPatch_bin:
    .incbin "build-ring/singlepakChildPatch.bin"
ring_singlePakChildPatch_bin_end:
    .align 2
    .global ring_singlePakChildStats_bin
    .global ring_singlePakChildStats_bin_end
ring_singlePakChildStats_bin:
    .incbin "build-ring/singlepakChildStats.bin"
ring_singlePakChildStats_bin_end:
    .align 2
.include "build-ring/singlepak-chars.inc"
    .align 2
    .global ring_colorLutGBP
ring_colorLutGBP:
    .incbin "build-ring/ringColorLutGBP.bin"
    .align 2
    .global ring_colorLutDS
ring_colorLutDS:
    .incbin "build-ring/ringColorLutDS.bin"
.endif
