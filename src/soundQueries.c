#include "common.h"
#ifdef MKSC_RING
#include "math.h"
#include "ringSettings.h"
#include "ringMirror.h"
#endif

typedef struct { s32 x, y; } SoundPosition;
typedef struct { u8 gap0[0x14]; s16 yaw; s16 pitch; SoundPosition position; } SoundListener;

#ifdef MKSC_RING
extern s8 gRingPendingPan;
extern u8 gRingHasPendingPan;
extern const void* gRingPendingState;
extern const SoundPosition* gRingPendingPos;
extern bool32 ring_active(void);

static inline bool32 ring_sfxPanEnabled(void)
{
    return ringSettings_stereoPanning() && !(ring_active() && ringSettings_activeSharedAudio());
}

static inline bool32 isTrackablePtr(const void* ptr)
{
    u32 addr = (u32)ptr;
    return (addr >= 0x02000000u && addr < 0x02040000u) ||
           (addr >= 0x03000000u && addr < 0x03007000u);
}

s8 ring_computeStereoPanFromListener(const void* state, const SoundPosition* position)
{
    const SoundListener* listener;
    s32 x, y, rightX, rightY, lateral, pan;
    if (!ring_sfxPanEnabled())
        return 0;
    listener = (const SoundListener*)((const u8*)state + 0x824);
    x = (position->x - listener->position.x) / 65536;
    y = (position->y - listener->position.y) / 65536;
    /* Camera right vector in world XY from listener->yaw:
     * forward = (sin(yaw), -cos(yaw)), right = (cos(yaw), sin(yaw)) */
    rightX = math_cos(listener->yaw);
    rightY = math_sin(listener->yaw);
    lateral = (x * rightX + y * rightY) >> 15; /* pixels right of camera */
    pan = lateral; /* +-128 px -> full hard stereo pan (-128..127) */
    if (ringMirror_isRaceActive())
        pan = -pan;
    if (pan > 127) pan = 127;
    if (pan < -128) pan = -128;
    return (s8)pan;
}
#endif

/* Native positional attenuation: fixed-point world coordinates become whole
 * pixels before squared distance is mapped to a 0..256 mixer volume. */
u16 sound_getDistanceVolume(void* state, const SoundPosition* position)
{
    SoundListener* listener;
    s32 x, y, distance;
#ifdef MKSC_RING
    const void* baseState = state;
#endif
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
        gRingPendingPos = NULL;
        gRingPendingState = NULL;
#endif
        return 0;
    }
#ifdef MKSC_RING
    if (ring_sfxPanEnabled())
    {
        s32 rightX = math_cos(listener->yaw);
        s32 rightY = math_sin(listener->yaw);
        s32 lateral = (x * rightX + y * rightY) >> 15; /* pixels right of camera */
        s32 pan = lateral; /* +-128 px -> full hard stereo pan (-128..127) */
        if (ringMirror_isRaceActive())
            pan = -pan;
        if (pan > 127) pan = 127;
        if (pan < -128) pan = -128;
        gRingPendingPan = (s8)pan;
        gRingHasPendingPan = 1;
        if (isTrackablePtr(baseState) && isTrackablePtr(position))
        {
            gRingPendingState = baseState;
            gRingPendingPos = position;
        }
        else
        {
            gRingPendingState = NULL;
            gRingPendingPos = NULL;
        }
    }
    else
    {
        gRingPendingPan = 0;
        gRingHasPendingPan = 1;
        gRingPendingState = NULL;
        gRingPendingPos = NULL;
    }
#endif
    return 256 - distance / 1024;
}
