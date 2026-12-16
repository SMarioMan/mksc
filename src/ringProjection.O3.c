#include "common.h"
#ifdef MKSC_RING
#include "camera.h"
#include "ringLink.h"

void ring_stockProjectActor(Camera*, Actor*, Vec2s16*, s16*);
u32 ring_umul3232H32(u32, u32);

static const u32 sProjectionReciprocal[] = {
#include "ringProjectionReciprocal.inc"
};

typedef struct
{
    u16 keyLo;
    s8 fracX;
    s8 fracY;
} RingSubpixelEntry;

static RingSubpixelEntry sProjSubpixel[64];
u16 gRingSubpixelOam[128];
u8 gRingSubpixelWasActive;

void ring_resetSubpixel(void)
{
    CpuFastFill(0, sProjSubpixel, sizeof(sProjSubpixel));
    CpuFastFill(0, gRingSubpixelOam, sizeof(gRingSubpixelOam));
}

u16 ring_lookupSubpixel(const Vec2s16* position)
{
    u16 keyLo = (u16)(u32)position;
    const RingSubpixelEntry* e = &sProjSubpixel[((u32)position >> 2) & 63];
    if (e->keyLo == keyLo)
        return (u16)((u8)e->fracX | ((u16)(u8)e->fracY << 8));
    /* Course objects project ground position to obj+0x1C, then copy/elevate
     * to obj+0x20 via sub_804AF24 before calling oam_renderMipmapCellData. */
    e = &sProjSubpixel[(((u32)position - 4) >> 2) & 63];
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

/* Preserve the native fixed-point truncation at every matrix product. The
 * final two quotients can combine their positive divisors exactly:
 * trunc(trunc(value / scale) / 256) == trunc(value / (scale * 256)). */
void cam_CalcProjectActor(Camera* camera, Actor* actor, Vec2s16* position, s16* scale)
{
    s32 x, y, z, screenX, screenY, projectedZ, depth, s;
    const Vec3s32* matrix = camera->unk5C;
    /* The arithmetic matches the native function in every game mode, so
     * projection needs no per-actor transport-state query. */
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
    /* Native race cameras use a 256.0 focal distance. Both original divide
     * branches then reduce exactly to this shift; preserve the BIOS path
     * for other camera configurations instead of dividing for every actor. */
    if (camera->elevation == 0x1000000) s = (s16)(depth >> 16);
    else s = (s16)(depth < 0x200000 ? Div(depth * 256, camera->elevation) : Div(depth, camera->elevation / 256));
    if (s < 32 || s > 1024) goto clipped;
    screenX = ((matrix[0].x / 16 * x) / 32) + ((matrix[1].x / 16 * y) / 32);
    screenY = ((matrix[0].y / 16 * x) / 32) + ((matrix[1].y / 16 * y) / 32) + ((matrix[2].y / 16 * z) / 32);
    {
        extern u8 gRingMirrorMode;
        extern u8 gRingSubpixelEnabled;
        s32 px, py;
        if (gRingSubpixelEnabled)
        {
            s8 fx, fy;
            RingSubpixelEntry* e;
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
                u32 recip = sProjectionReciprocal[s - 32];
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
            e = &sProjSubpixel[((u32)position >> 2) & 63];
            e->keyLo = (u16)(u32)position;
            e->fracX = fx;
            e->fracY = fy;
        }
        else
        {
            if (s == 256)
            {
                px = screenX / 65536;
                py = screenY / 65536;
            }
            else
            {
                u32 divisor = (u32)s * 256;
                u32 recip = sProjectionReciprocal[s - 32];
                px = projectScreenCoordinateWithRecip(screenX, divisor, recip);
                py = projectScreenCoordinateWithRecip(screenY, divisor, recip);
            }
            position->x = (gRingMirrorMode ? -px : px) + camera->screenPos.x;
            position->y = py + camera->screenPos.y + camera->unk380;
        }
    }
    *scale = (s16)(s * 4);
    return;
clipped:
    *scale = -1;
}
#endif
