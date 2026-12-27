#include "common.h"
#ifdef MKSC_RING
#include "camera.h"
#include "ringLink.h"

void ring_stockProjectActor(Camera*, Actor*, Vec2s16*, s16*);
u32 ring_umul3232H32(u32, u32);

const u32 ring_sProjectionReciprocal[] = {
#include "ringProjectionReciprocal.inc"
};

typedef struct
{
    u16 keyLo;
    s8 fracX;
    s8 fracY;
} RingSubpixelEntry;

static RingSubpixelEntry sProjSubpixel[128];
u16 gRingSubpixelOam[128];
u8 gRingSubpixelWasActive;
/* Shared non-reentrant main-thread scratch (512 B) and balloon offset cache
 * (64 B) placed in ringProjection EWRAM (0x0203D000..0x0203E000) so hot
 * menus, race collision, OAM, and ghost paths stay well off sp_usr. */
u32 ring_ewramScratch[128];
u32 ring_balloonOffsetCache[16];
/* Dedicated 512-byte stack for ring_runWithSerialIrq() so VBlank graphics/
 * palette publication never adds stack depth onto the interrupted sp_usr. */
u32 ring_vblankStack[128] __attribute__((aligned(8)));

void ring_resetSubpixel(void)
{
    /* Called from oam_reset() inside VBlank IRQ: never invoke BIOS SWI here,
     * since VBlank can preempt an outer SWI (Div/ArcTan2/LZ77/CpuFastSet). */
    u32* p = (u32*)sProjSubpixel;
    u32 i;
    for (i = 0; i < sizeof(sProjSubpixel) / sizeof(u32); i++)
        p[i] = 0;
    p = (u32*)gRingSubpixelOam;
    for (i = 0; i < sizeof(gRingSubpixelOam) / sizeof(u32); i++)
        p[i] = 0;
}

void ring_storeSubpixel(const Vec2s16* position, s8 fx, s8 fy)
{
    RingSubpixelEntry* e = &sProjSubpixel[((u32)position >> 2) & 127];
    e->keyLo = (u16)(u32)position;
    e->fracX = fx;
    e->fracY = fy;
}

u16 ring_lookupSubpixel(const Vec2s16* position)
{
    u16 keyLo = (u16)(u32)position;
    const RingSubpixelEntry* e = &sProjSubpixel[((u32)position >> 2) & 127];
    if (e->keyLo == keyLo)
        return (u16)((u8)e->fracX | ((u16)(u8)e->fracY << 8));
    /* Course objects project ground position to obj+0x1C, then copy/elevate
     * to obj+0x20 via sub_804AF24 before calling oam_renderMipmapCellData. */
    e = &sProjSubpixel[(((u32)position - 4) >> 2) & 127];
    if (e->keyLo == (u16)(keyLo - 4))
        return (u16)((u8)e->fracX | ((u16)(u8)e->fracY << 8));
    return 0;
}

static inline s32 projectScreenCoordinateWithRecip(s32 value, u32 divisor, u32 recip)
{
    u32 magnitude = value < 0 ? -(u32)value : (u32)value;
    u32 quotient = ring_umul3232H32(magnitude, recip);
    /* The reciprocal rounds down. For a 32-bit magnitude its estimate is
     * at most one below the exact quotient, including INT_MIN. */
    if (magnitude - quotient * divisor >= divisor) quotient++;
    return value < 0 ? -(s32)quotient : (s32)quotient;
}

static inline s32 projectScreenCoordinateSubpixel(s32 value, u32 divisor, u32 recip, s8* outFrac)
{
    u32 magnitude = value < 0 ? -(u32)value : (u32)value;
    u32 quotient = ring_umul3232H32(magnitude, recip);
    u32 rem = magnitude - quotient * divisor;
    u32 frac;
    if (rem >= divisor)
    {
        quotient++;
        rem -= divisor;
    }
    /* rem < divisor <= 262144, so (rem << 4) fits in 22 bits. */
    frac = ring_umul3232H32(rem << 4, recip);
    if ((rem << 4) - frac * divisor >= divisor) frac++;
    if (frac > 15) frac = 15;
    if (value < 0)
    {
        *outFrac = -(s8)frac;
        return -(s32)quotient;
    }
    *outFrac = (s8)frac;
    return (s32)quotient;
}

static void __attribute__((noinline)) ring_projectActorSubpixel(Camera* camera, Actor* actor, Vec2s16* position, s16* scale);

/* Fallback for subpixel projection or non-standard camera elevation; the
 * standard race path runs in 0-waitstate ARM IWRAM (cam_CalcProjectActor). */
void ring_projectActorSlow(Camera* camera, Actor* actor, Vec2s16* position, s16* scale)
{
    extern u8 gRingSubpixelEnabled;
    s32 x, y, z, screenX, screenY, projectedZ, depth, s, px, py;
    const Vec3s32* matrix;
    extern u8 gRingMirrorMode;
    if (gRingSubpixelEnabled)
    {
        ring_projectActorSubpixel(camera, actor, position, scale);
        return;
    }
    matrix = camera->unk5C;
    x = actor->posX - camera->unk38.x;
    y = actor->posY - camera->unk38.y;
    z = -camera->unk38.z;
    if ((u32)(x + 0x3FFFFFF) > 0x7FFFFFE ||
        (u32)(y + 0x3FFFFFF) > 0x7FFFFFE ||
        (u32)(z + 0x3FFFFFF) > 0x7FFFFFE) goto clipped;
    x /= 128; y /= 128; z /= 128;
    projectedZ = ((matrix[0].z / 16 * x) / 32) + ((matrix[1].z / 16 * y) / 32) + ((matrix[2].z / 16 * z) / 32);
    depth = camera->elevation - projectedZ;
    if (depth <= 0) goto clipped;
    if (camera->elevation == 0x1000000) s = (s16)(depth >> 16);
    else s = (s16)(depth < 0x200000 ? Div(depth * 256, camera->elevation) : Div(depth, camera->elevation / 256));
    if (s < 32 || s > 1024) goto clipped;
    screenX = ((matrix[0].x / 16 * x) / 32) + ((matrix[1].x / 16 * y) / 32);
    screenY = ((matrix[0].y / 16 * x) / 32) + ((matrix[1].y / 16 * y) / 32) + ((matrix[2].y / 16 * z) / 32);
    if (s == 256)
    {
        px = screenX / 65536;
        py = screenY / 65536;
    }
    else
    {
        u32 divisor = (u32)s * 256;
        u32 recip = ring_sProjectionReciprocal[s - 32];
        px = projectScreenCoordinateWithRecip(screenX, divisor, recip);
        py = projectScreenCoordinateWithRecip(screenY, divisor, recip);
    }
    position->x = (gRingMirrorMode ? -px : px) + camera->screenPos.x;
    position->y = py + camera->screenPos.y + camera->unk380;
    *scale = (s16)(s * 4);
    return;
clipped:
    *scale = -1;
}

static void __attribute__((noinline)) ring_projectActorSubpixel(Camera* camera, Actor* actor, Vec2s16* position, s16* scale)
{
    {
        s32 x, y, z, screenX, screenY, projectedZ, depth, s, px, py;
        const Vec3s32* matrix = camera->unk5C;
        extern u8 gRingMirrorMode;
        s8 fx, fy;
        RingSubpixelEntry* e;
        x = actor->posX - camera->unk38.x;
        y = actor->posY - camera->unk38.y;
        z = -camera->unk38.z;
        if ((u32)(x + 0x3FFFFFF) > 0x7FFFFFE ||
            (u32)(y + 0x3FFFFFF) > 0x7FFFFFE ||
            (u32)(z + 0x3FFFFFF) > 0x7FFFFFE) goto clipped;
        x /= 128; y /= 128; z /= 128;
        projectedZ = ((matrix[0].z / 16 * x) / 32) + ((matrix[1].z / 16 * y) / 32) + ((matrix[2].z / 16 * z) / 32);
        depth = camera->elevation - projectedZ;
        if (depth <= 0) goto clipped;
        if (camera->elevation == 0x1000000) s = (s16)(depth >> 16);
        else s = (s16)(depth < 0x200000 ? Div(depth * 256, camera->elevation) : Div(depth, camera->elevation / 256));
        if (s < 32 || s > 1024) goto clipped;
        screenX = ((matrix[0].x / 16 * x) / 32) + ((matrix[1].x / 16 * y) / 32);
        screenY = ((matrix[0].y / 16 * x) / 32) + ((matrix[1].y / 16 * y) / 32) + ((matrix[2].y / 16 * z) / 32);
        if (s == 256)
        {
            u32 mx = screenX < 0 ? -(u32)screenX : (u32)screenX;
            u32 my = screenY < 0 ? -(u32)screenY : (u32)screenY;
            px = screenX / 65536;
            py = screenY / 65536;
            fx = (s8)((mx >> 12) & 15);
            fy = (s8)((my >> 12) & 15);
            if (screenX < 0) fx = -fx;
            if (screenY < 0) fy = -fy;
        }
        else
        {
            u32 divisor = (u32)s * 256;
            u32 recip = ring_sProjectionReciprocal[s - 32];
            px = projectScreenCoordinateSubpixel(screenX, divisor, recip, &fx);
            py = projectScreenCoordinateSubpixel(screenY, divisor, recip, &fy);
        }
        if (gRingMirrorMode)
        {
            px = -px;
            fx = -fx;
        }
        position->x = px + camera->screenPos.x;
        position->y = py + camera->screenPos.y + camera->unk380;
        e = &sProjSubpixel[((u32)position >> 2) & 127];
        e->keyLo = (u16)(u32)position;
        e->fracX = fx;
        e->fracY = fy;
        *scale = (s16)(s * 4);
        return;
    }
clipped:
    *scale = -1;
}

/* Full actor projection fast path in 0-waitstate ARM IWRAM. Handles standard
 * non-subpixel projection (camera->elevation == 0x1000000) bit-identically to
 * stock cam_CalcProjectActor; subpixel and non-standard elevations tail-call
 * ring_projectActorSlow in ROM. */
asm_unified(
    ".section .ring_irq,\"ax\",%progbits\n"
    ".arm\n"
    ".align 2\n"
    ".global cam_CalcProjectActor\n"
    ".type cam_CalcProjectActor, %function\n"
    "cam_CalcProjectActor:\n"
    "    ldr ip, =gRingSubpixelEnabled\n"
    "    ldrb ip, [ip]\n"
    "    cmp ip, #0\n"
    "    bne .Lproj_slow\n"
    "    ldr ip, [r0, #0x10]\n"
    "    cmp ip, #0x1000000\n"
    "    bne .Lproj_slow\n"
    "    push {r4-r11, lr}\n"
    "    mov r4, r0\n"
    "    mov r5, r2\n"
    "    mov r6, r3\n"
    "    ldmia r1, {r7, r8}\n"
    "    add ip, r0, #0x38\n"
    "    ldmia ip, {r9, r10, r11}\n"
    "    sub r7, r7, r9\n"
    "    sub r8, r8, r10\n"
    "    rsb r9, r11, #0\n"
    "    mvn r10, #0xFC000000\n"
    "    mov r11, r10, lsl #1\n"
    "    add ip, r7, r10\n"
    "    cmp ip, r11\n"
    "    addls ip, r8, r10\n"
    "    cmpls ip, r11\n"
    "    addls ip, r9, r10\n"
    "    cmpls ip, r11\n"
    "    bhi .Lproj_clipped\n"
    "    cmp r7, #0\n"
    "    addlt r7, r7, #127\n"
    "    mov r7, r7, asr #7\n"
    "    cmp r8, #0\n"
    "    addlt r8, r8, #127\n"
    "    mov r8, r8, asr #7\n"
    "    cmp r9, #0\n"
    "    addlt r9, r9, #127\n"
    "    mov r9, r9, asr #7\n"
    "    ldr r0, [r4, #0x64]\n"
    "    mov r1, r7\n"
    "    bl .Lproj_term\n"
    "    mov r10, r0\n"
    "    ldr r0, [r4, #0x70]\n"
    "    mov r1, r8\n"
    "    bl .Lproj_term\n"
    "    add r10, r10, r0\n"
    "    ldr r0, [r4, #0x7c]\n"
    "    mov r1, r9\n"
    "    bl .Lproj_term\n"
    "    add r10, r10, r0\n"
    "    rsbs r10, r10, #0x1000000\n"
    "    ble .Lproj_clipped\n"
    "    mov r10, r10, asr #16\n"
    "    sub r2, r10, #32\n"
    "    cmp r2, #992\n"
    "    bhi .Lproj_clipped\n"
    "    ldr r0, [r4, #0x5c]\n"
    "    mov r1, r7\n"
    "    bl .Lproj_term\n"
    "    mov r11, r0\n"
    "    ldr r0, [r4, #0x68]\n"
    "    mov r1, r8\n"
    "    bl .Lproj_term\n"
    "    add r11, r11, r0\n"
    "    ldr r0, [r4, #0x60]\n"
    "    mov r1, r7\n"
    "    bl .Lproj_term\n"
    "    mov r7, r0\n"
    "    ldr r0, [r4, #0x6c]\n"
    "    mov r1, r8\n"
    "    bl .Lproj_term\n"
    "    add r7, r7, r0\n"
    "    ldr r0, [r4, #0x78]\n"
    "    mov r1, r9\n"
    "    bl .Lproj_term\n"
    "    add r7, r7, r0\n"
    "    ldr r3, =ring_sProjectionReciprocal\n"
    "    ldr r3, [r3, r2, lsl #2]\n"
    "    mov r2, r10, lsl #8\n"
    "    mov r0, r11\n"
    "    bl .Lproj_div\n"
    "    mov r11, r0\n"
    "    mov r0, r7\n"
    "    bl .Lproj_div\n"
    "    ldr ip, =gRingMirrorMode\n"
    "    ldrb ip, [ip]\n"
    "    cmp ip, #0\n"
    "    rsbne r11, r11, #0\n"
    "    ldr r2, [r4, #0x24]\n"
    "    ldr r3, [r4, #0x28]\n"
    "    ldr ip, [r4, #0x380]\n"
    "    add r11, r11, r2\n"
    "    add r0, r0, r3\n"
    "    add r0, r0, ip\n"
    "    strh r11, [r5, #0]\n"
    "    strh r0, [r5, #2]\n"
    "    mov r10, r10, lsl #2\n"
    ".Lproj_epilogue:\n"
    "    strh r10, [r6, #0]\n"
    "    pop {r4-r11, lr}\n"
    "    bx lr\n"
    ".Lproj_clipped:\n"
    "    mvn r10, #0\n"
    "    b .Lproj_epilogue\n"
    ".Lproj_slow:\n"
    "    ldr ip, =ring_projectActorSlow\n"
    "    bx ip\n"
    ".Lproj_term:\n"
    "    cmp r0, #0\n"
    "    addlt r0, r0, #15\n"
    "    mov r0, r0, asr #4\n"
    "    mul r0, r1, r0\n"
    "    cmp r0, #0\n"
    "    addlt r0, r0, #31\n"
    "    mov r0, r0, asr #5\n"
    "    bx lr\n"
    ".Lproj_div:\n"
    "    movs r1, r0\n"
    "    rsbmi r1, r1, #0\n"
    "    umull r8, ip, r1, r3\n"
    "    mul r8, ip, r2\n"
    "    sub r1, r1, r8\n"
    "    cmp r1, r2\n"
    "    addhs ip, ip, #1\n"
    "    cmp r0, #0\n"
    "    rsblt r0, ip, #0\n"
    "    movge r0, ip\n"
    "    bx lr\n"
    "    .ltorg\n"
    ".size cam_CalcProjectActor, .-cam_CalcProjectActor\n"
    ".thumb\n"
    ".text\n"
);
#endif
