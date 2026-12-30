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
    .4byte mb_kartOamTrampoline
    .4byte mb_afterSkyLoad
    .4byte mb_playCharVoiceHook

    .thumb_func
    .global mb_courseSelectCupTick
mb_courseSelectCupTick:
    adds r0, r6, #0
    add  r1, sp, #16
    ldr  r2, .LhostCupTick
    ldr  r2, [r2]
    bx   r2

    .thumb_func
    .global mb_pickerPreSync
mb_pickerPreSync:
    movs r1, #0
    add  r2, sp, #16
    b    mb_pickerTick

    .thumb_func
    .global mb_pickerPostSync
mb_pickerPostSync:
    movs r1, #1
    add  r2, sp, #16
    b    mb_pickerTick

    /* Called from 0x0201438E: r5=oam, r6=tileOffset, r7=playerId. Must preserve r2! */
    .thumb_func
    .global mb_kartOamTrampoline
mb_kartOamTrampoline:
    push {r2, lr}
    adds r0, r5, #0
    adds r1, r6, #0
    adds r2, r7, #0
    bl   mb_kartOamHook
    pop  {r2, pc}

    /* Called from 0x0201B6F2 / 0x0201B73A (replaces bl m4aSongNumStart):
     * plays original SFX in r0 (MS 6/3) and triggers local character voice (song 68). */
    .thumb_func
    .global mb_playCharVoiceHook
mb_playCharVoiceHook:
    push {r4, lr}
    ldr  r4, .Lm4aSongNumStart
    bl   .LcallR4
    movs r0, #68
    bl   .LcallR4
    pop  {r4, pc}
.LcallR4:
    bx   r4
    .align 2
.Lm4aSongNumStart:
    .4byte 0x0201FFBD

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
