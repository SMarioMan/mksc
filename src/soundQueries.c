#include "common.h"
#ifdef MKSC_RING
#include "math.h"
#include "ringSettings.h"
#include "ringMirror.h"
extern s8 gRingPendingPan;
extern u8 gRingHasPendingPan;
#endif

typedef struct { s32 x, y; } SoundPosition;
typedef struct { u8 gap0[0x14]; s16 yaw; s16 pitch; SoundPosition position; } SoundListener;

/* Native positional attenuation: fixed-point world coordinates become whole
 * pixels before squared distance is mapped to a 0..256 mixer volume. */
u16 sound_getDistanceVolume(void* state, const SoundPosition* position)
{
    SoundListener* listener;
    s32 x, y, distance;
    state = (u8*)state + 0x824;
    asm("" : "+r"(state)); /* Preserve the native address calculation. */
    listener = state;
    x = (position->x - listener->position.x) / 65536;
    y = (position->y - listener->position.y) / 65536;
    distance = x * x + y * y;
    if (distance > 0x3FFFF)
    {
#ifdef MKSC_RING
        gRingHasPendingPan = 0;
#endif
        return 0;
    }
#ifdef MKSC_RING
    if (ringSettings_stereoPanning())
    {
        /* Camera right vector in world XY from listener->yaw:
         * forward = (sin(yaw), -cos(yaw)), right = (cos(yaw), sin(yaw)) */
        s32 rightX = math_cos(listener->yaw);
        s32 rightY = math_sin(listener->yaw);
        s32 lateral = (x * rightX + y * rightY) >> 15; /* pixels right of camera */
        s32 pan = lateral >> 1; /* +-128 px -> +-64 full stereo pan */
        if (ringMirror_isRaceActive())
            pan = -pan;
        if (pan > 63) pan = 63;
        if (pan < -64) pan = -64;
        gRingPendingPan = (s8)pan;
        gRingHasPendingPan = 1;
    }
    else
    {
        gRingPendingPan = 0;
        gRingHasPendingPan = 1;
    }
#endif
    return 256 - distance / 1024;
}
