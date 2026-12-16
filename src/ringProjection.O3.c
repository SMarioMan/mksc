#include "common.h"
#ifdef MKSC_RING
#include "camera.h"
#include "ringLink.h"

void ring_stockProjectActor(Camera*, Actor*, Vec2s16*, s16*);
u32 umul3232H32(u32, u32);

static const u32 sProjectionReciprocal[] = {
#include "ringProjectionReciprocal.inc"
};

static inline s32 projectScreenCoordinateWithRecip(s32 value, u32 divisor, u32 recip)
{
    u32 magnitude = value < 0 ? -(u32)value : (u32)value;
    u32 quotient = umul3232H32(magnitude, recip);
    /* The reciprocal rounds down. For a 32-bit magnitude its estimate is
     * at most one below the exact quotient, including INT_MIN. */
    if (magnitude - quotient * divisor >= divisor) quotient++;
    return value < 0 ? -(s32)quotient : (s32)quotient;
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
    if (camera->elevation == 0x1000000) s = depth >> 16;
    else s = depth < 0x200000 ? Div(depth * 256, camera->elevation) : Div(depth, camera->elevation / 256);
    if (s < 32 || s > 1024) goto clipped;
    screenX = ((matrix[0].x / 16 * x) / 32) + ((matrix[1].x / 16 * y) / 32);
    screenY = ((matrix[0].y / 16 * x) / 32) + ((matrix[1].y / 16 * y) / 32) + ((matrix[2].y / 16 * z) / 32);
    {
        extern u8 gRingMirrorMode;
        s32 px, py;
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
    *scale = (s16)(s * 4);
    return;
clipped:
    *scale = -1;
}
#endif
