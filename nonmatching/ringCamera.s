/* Native HDMA projection arithmetic in ARM/IWRAM. All products wrap to
 * 32 bits and signed /32768 and /256 truncate toward zero, as in camera.c. */
.syntax unified
.section .ring_irq,"ax",%progbits
.arm
.align 2
.global sub_SetHDMA
.type sub_SetHDMA, %function
sub_SetHDMA:
    push {r0-r11, lr}
    mov r8, r0
    ldrsh r9, [r8, #0x14]
    cmp r9, #0
    addlt r9, r9, #63
    mov r9, r9, asr #6
    rsb r10, r9, #256
    mov r10, r10, lsl #22
    mov r10, r10, lsr #20
    ldr r11, =gSinTable
    ldr r0, [r11, r10]
    mov r9, r9, lsl #22
    mov r9, r9, lsr #20
    ldr r1, [r11, r9]
    ldr r2, [r8, #0x18]
    cmp r2, #0
    addlt r2, r2, #255
    mov r2, r2, asr #8
    ldr r3, [r8, #0x1c]
    cmp r3, #0
    addlt r3, r3, #255
    mov r3, r3, asr #8
    ldr r4, [r8, #0x24]
    rsb r4, r4, #0
    ldr r5, [r8, #0x28]
    rsb r5, r5, #159
    add r6, r8, #0x380
    ldr r9, [r8, #0x50]
    ldr r7, =BgAffineBuf
    add r7, r7, r9, lsl #9
    add r7, r7, r9, lsl #10
    add r7, r7, #0x600
    mov r8, #190
    ldr r11, =gRingMirrorMode
    ldrb r11, [r11]
    cmp r11, #0
    orrne r8, r8, #1
.Lring_hdma_line:
    ldmdb r6!, {r9, r10}
    tst r8, #1
    rsbne r10, r10, #0
    mul r11, r10, r0
    mov ip, r11, asr #31
    add r11, r11, ip, lsr #17
    mov r11, r11, asr #15
    strh r11, [r7, #-16]!
    mul ip, r4, r11
    add ip, ip, r2
    mul r11, r9, r1
    rsb r11, r11, #0
    mov lr, r11, asr #31
    add r11, r11, lr, lsr #17
    mov r11, r11, asr #15
    strh r11, [r7, #2]
    mla ip, r5, r11, ip
    str ip, [r7, #8]
    mul r11, r10, r1
    mov ip, r11, asr #31
    add r11, r11, ip, lsr #17
    mov r11, r11, asr #15
    strh r11, [r7, #4]
    mul ip, r4, r11
    add ip, ip, r3
    mul r11, r9, r0
    mov lr, r11, asr #31
    add r11, r11, lr, lsr #17
    mov r11, r11, asr #15
    strh r11, [r7, #6]
    mla ip, r5, r11, ip
    str ip, [r7, #12]
    sub r5, r5, #1
    subs r8, r8, #2
    bpl .Lring_hdma_line
    /* Match the supplied USA 60 FPS patch: leave the selected write bank
     * unchanged. The road display consumes bank zero; alternating writes
     * previously made only every other projection visible (0x08030C18 in
     * the clean ROM). Other camera publication helpers remain unchanged. */
    pop {r0-r11, lr}
    bx lr
    .ltorg
.size sub_SetHDMA, .-sub_SetHDMA

/* Reciprocal divider for scaled OAM coordinates in Thumb ROM. Bit-identical to
 * BIOS Div / __divsi3 across all inputs without invoking a SWI on the fast path. */
.text
.thumb
.align 1
.global ring_spriteDivide
.type ring_spriteDivide, %function
.thumb_func
ring_spriteDivide:
    cmp r1, #1
    beq .Lring_div_ret
    cmp r1, #2
    blt .Lring_div_fallback
    movs r2, #1
    lsls r2, r2, #12
    cmp r1, r2
    bgt .Lring_div_fallback
    lsls r2, r2, #4
    adds r3, r0, r2
    lsls r2, r2, #1
    cmp r3, r2
    bhi .Lring_div_fallback
    subs r2, r1, #2
    lsls r2, r2, #1
    ldr r3, =ring_sSpriteReciprocal
    ldrh r2, [r3, r2]
    movs r3, r0
    bpl .Lring_div_pos
    negs r3, r3
.Lring_div_pos:
    muls r2, r3
    lsrs r2, r2, #16
    push {r4}
    movs r4, r2
    muls r4, r1
    subs r3, r3, r4
    pop {r4}
    cmp r3, r1
    blo .Lring_div_sign
    adds r2, r2, #1
.Lring_div_sign:
    cmp r0, #0
    bge .Lring_div_done
    negs r2, r2
.Lring_div_done:
    movs r0, r2
.Lring_div_ret:
    bx lr
.Lring_div_fallback:
    ldr r2, =__divsi3
    bx r2
    .ltorg
.size ring_spriteDivide, .-ring_spriteDivide

/* High 32 bits of unsigned 32x32 product (used by subpixel path). */
.arm
.align 2
.global ring_umul3232H32
.type ring_umul3232H32, %function
ring_umul3232H32:
    umull r2, r3, r0, r1
    mov r0, r3
    bx lr
.size ring_umul3232H32, .-ring_umul3232H32

/* Run a VBlank graphics-publication callback in SYS mode with ONLY SIO (0x80)
 * IRQ enabled so hardware 4-byte UART RX FIFO IRQs preempt DMA without idle
 * Timer 2 ticks pushing VBlank publication past scanline 227. */
.align 2
.global ring_runWithSerialIrq
.type ring_runWithSerialIrq, %function
ring_runWithSerialIrq:
    push {r4, r5, lr}
    mrs r4, spsr
    ldr r5, =0x04000200
    mov r2, #0
    strh r2, [r5, #8]           @ REG_IME = 0 before modifying REG_IE (GBA HW rule)
    ldrh r3, [r5]
    push {r3, r4}
    and r3, r3, #0x80
    strh r3, [r5]
    mov r2, #1
    strh r2, [r5, #8]           @ REG_IME = 1
    msr cpsr_c, #0x9F
    mov r1, sp
    ldr sp, =ring_vblankStack + 512
    push {r1, lr}
    msr cpsr_c, #0x1F
    mov lr, pc
    bx r0
    msr cpsr_c, #0x9F
    pop {r1, lr}
    mov sp, r1
    msr cpsr_c, #0x92
    mov r2, #0
    strh r2, [r5, #8]           @ REG_IME = 0 before restoring REG_IE
    pop {r3, r4}
    strh r3, [r5]
    mov r2, #1
    strh r2, [r5, #8]           @ REG_IME = 1
    msr spsr_cxsf, r4
    pop {r4, r5, lr}
    bx lr
    .ltorg
.size ring_runWithSerialIrq, .-ring_runWithSerialIrq

/* Run audio mixing on a dedicated 2 KiB EWRAM stack so SoundMain_4 (372 B)
 * never overflows SP_usr into .ring_irq IWRAM code from any caller. */
.text
.arm
.align 2
.global ring_runOnAudioStack
.type ring_runOnAudioStack, %function
ring_runOnAudioStack:
    ldr r2, =ring_audioStack
    sub r1, sp, r2
    cmp r1, #2048
    bls 1f
    mov r1, sp
    add r2, r2, #2048
    stmdb r2!, {r1, lr}
    mov sp, r2
    mov lr, pc
    bx r0
    ldmia sp!, {r1, lr}
    mov sp, r1
    bx lr
1:
    bx r0
    .ltorg
.size ring_runOnAudioStack, .-ring_runOnAudioStack
.thumb
.text
