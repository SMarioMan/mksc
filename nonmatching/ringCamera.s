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
    add r6, r8, #0x300
    add r6, r6, #0x80
    ldr r9, [r8, #0x50]
    ldr r7, =BgAffineBuf
    add r7, r7, r9, lsl #9
    add r7, r7, r9, lsl #10
    add r7, r7, #0x500
    add r7, r7, #0x100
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

/* ARM IWRAM reciprocal divider for scaled OAM coordinates. Bit-identical to
 * BIOS Div / __divsi3 across all inputs without invoking a SWI on the fast path. */
.align 2
.global ring_spriteDivide
.type ring_spriteDivide, %function
ring_spriteDivide:
    cmp r1, #1
    bxeq lr
    cmp r1, #2
    blt .Lring_div_fallback
    cmp r1, #4096
    bgt .Lring_div_fallback
    add r3, r0, #0x10000
    cmp r3, #0x20000
    bhi .Lring_div_fallback
    sub r2, r1, #2
    movs r3, r0
    rsbmi r3, r3, #0
    ldr ip, =ring_sSpriteReciprocal
    add ip, ip, r2, lsl #1
    ldrh r2, [ip]
    mul r2, r3, r2
    mov r2, r2, lsr #16
    mul ip, r2, r1
    sub ip, r3, ip
    cmp ip, r1
    addhs r2, r2, #1
    cmp r0, #0
    rsblt r0, r2, #0
    movge r0, r2
    bx lr
.Lring_div_fallback:
    ldr ip, =__divsi3
    bx ip
    .ltorg
.size ring_spriteDivide, .-ring_spriteDivide

/* Compute both projected screen coordinates (px, py) in 0-waitstate ARM IWRAM
 * and return packed (u16)(s16)px | ((u32)(u16)(s16)py << 16). */
.align 2
.global ring_projectDivPair
.type ring_projectDivPair, %function
ring_projectDivPair:
    push {r4, r5, lr}
    mov r4, r1
    bl .Lproj_div
    mov r1, r0
    mov r0, r4
    mov r4, r1
    bl .Lproj_div
    mov r4, r4, lsl #16
    mov r4, r4, lsr #16
    orr r0, r4, r0, lsl #16
    pop {r4, r5, lr}
    bx lr
.Lproj_div:
    movs r1, r0
    rsbmi r1, r1, #0
    umull r5, ip, r1, r3
    mul r5, ip, r2
    sub r1, r1, r5
    cmp r1, r2
    addhs ip, ip, #1
    cmp r0, #0
    rsblt r0, ip, #0
    movge r0, ip
    bx lr
.size ring_projectDivPair, .-ring_projectDivPair

/* High 32 bits of unsigned 32x32 product (used by subpixel path). */
.text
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
 * and Timer 2 (0x20) IRQs enabled so slaves never miss link packets during DMA. */
.align 2
.global ring_runWithSerialIrq
.type ring_runWithSerialIrq, %function
ring_runWithSerialIrq:
    push {r4, r5, lr}
    mrs r4, spsr
    ldr r5, =0x04000200
    ldrh r3, [r5]
    push {r3, r4}
    and r3, r3, #0xA0
    strh r3, [r5]
    msr cpsr_c, #0x1F
    push {r0, lr}
    mov lr, pc
    bx r0
    pop {r0, lr}
    msr cpsr_c, #0x92
    pop {r3, r4}
    strh r3, [r5]
    msr spsr_cxsf, r4
    pop {r4, r5, lr}
    bx lr
    .ltorg
.size ring_runWithSerialIrq, .-ring_runWithSerialIrq
.thumb
.text
