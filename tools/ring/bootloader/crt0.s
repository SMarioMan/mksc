    .section .header, "ax"
    .arm
    .global _start
_start:
    b _boot_rom
    @ 156-byte Nintendo logo placeholder (filled by gbafix)
    .space 156, 0
    @ Title (12), Game Code (4), Maker (2), Fixed 0x96 (1), Unit (1), Device (1), Reserved (7), Ver (1), Checksum (1), Reserved (2)
    .ascii "MKSC RING   "
    .ascii "AMKE"
    .ascii "01"
    .byte 0x96, 0x00, 0x00
    .space 7, 0
    .byte 0x00, 0x00, 0x00, 0x00
    @ Multiboot entry point at offset 0xC0 (0x020000C0)
    b _boot_mb
    .byte 0x00          @ 0xC4: boot mode
    .byte 0x00          @ 0xC5: slave ID
    .space 26, 0        @ 0xC6..0xDF: reserved
    b _boot_mb          @ 0xE0: JOYBUS entry

_boot_rom:
_boot_mb:
    @ Disable interrupts, set System mode stack in IWRAM
    mov r0, #0x04000000
    mov r1, #0
    str r1, [r0, #0x208]   @ REG_IME = 0
    mov r0, #0x1F          @ System mode, IRQ/FIQ enabled later if needed
    msr cpsr_c, r0
    ldr sp, =0x03007F00
    @ Jump to Thumb main
    ldr r0, =ringBootMain
    bx r0
    .pool
