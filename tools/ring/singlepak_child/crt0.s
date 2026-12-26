    .syntax unified
    .thumb

    .section .text.header, "ax", %progbits
    .align 2
    .global mb_patch_header
mb_patch_header:
    .4byte mb_onEnterState30
    .4byte mb_pickerPreSync
    .4byte mb_pickerPostSync
    .4byte mb_initDriverWeight
    .4byte mb_courseSelectCupTick

    .thumb_func
    .global mb_courseSelectCupTick
mb_courseSelectCupTick:
    adds r0, r6, #0
    ldr r1, .LhostCupTick
    ldr r1, [r1]
    bx r1

    .thumb_func
    .global mb_pickerPreSync
mb_pickerPreSync:
    movs r1, #0
    b mb_pickerTick

    .thumb_func
    .global mb_pickerPostSync
mb_pickerPostSync:
    movs r1, #1
    b mb_pickerTick

    /* Called from 0x02010BC2 (replaces movs r0, #91; strh r0, [r2, #0]).
     * Inputs: r2 = &driver->weight (driver + 0x58), r5 = driver.
     * Must preserve r2, r3, r4, r5, r6! Only clobbers r0, r1. */
    .thumb_func
    .global mb_initDriverWeight
mb_initDriverWeight:
    movs r0, #0x4C
    ldrb r0, [r5, r0]
    movs r1, #3
    ands r0, r1
    movs r1, #84
    muls r0, r1
    ldr r1, .LgMbCharStatsWeight
    adds r0, r0, r1
    ldrh r0, [r0, #0]
    strh r0, [r2, #0]
    bx lr

    .align 2
.LhostCupTick:
    .4byte 0x02037850
.LgMbCharStatsWeight:
    .4byte 0x02000400 + 80
