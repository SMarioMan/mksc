#include "common.h"
#ifdef MKSC_RING
#include "gba/gba.h"
#include "gba/m4a_internal.h"
#include "scene.h"
#include "sio2.h"
#include "oam.h"
#include "ringLink.h"
#include "ringSettings.h"
#include "ringTimeTrial.h"

extern u16 gKeyBuf[8];
extern u16 gKeyTriggerBuf[8];
extern void m4aMPlayAllStop(void);

/* Session best per-lap frame times for the active Time Trial track */
static u16 sBestLapFrames[3];
static u32 sLapStartFrame;
static u8 sPrevLap;
static u8 sActiveTrack;
static u8 sTrackValid;
static u8 sDebounce;

s32 gRingTtLastDelta;
u16 gRingTtDeltaTimer;
u32 gRingTtQuickRestartCount;

static u32 ttElapsedFrames(void)
{
    return *(volatile u32*)(0x03002E20 + 0x10);
}

static bool32 isSinglePlayerTimeTrial(const RaceState* state)
{
    if (ring_active() || sio2_isConnected())
        return FALSE;
    return (state->curRaceStateUnknown & 0xF00) == 0x200;
}

bool32 ringTimeTrial_tick(void* raceState)
{
    RaceState* state = (RaceState*)raceState;
    u32 elapsed;
    Driver* driver;
    u8 lap;

    if (!state || !isSinglePlayerTimeTrial(state))
    {
        gRingTtDeltaTimer = 0;
        sDebounce = 30;
        return FALSE;
    }

    elapsed = ttElapsedFrames();

    /* Reset per-run lap state at start of each Time Trial attempt */
    if (elapsed <= 2)
    {
        u8 track = state->headerTableIdx;
        if (!sTrackValid || track != sActiveTrack)
        {
            sTrackValid = 1;
            sActiveTrack = track;
            sBestLapFrames[0] = sBestLapFrames[1] = sBestLapFrames[2] = 0;
        }
        sLapStartFrame = 0;
        sPrevLap = 0;
        gRingTtDeltaTimer = 0;
        gRingTtLastDelta = 0;
    }

    if (sDebounce > 0)
        sDebounce--;

    /* 1. Instant Quick-Restart shortcut: L + R + SELECT */
    if (sDebounce == 0 && !(state->raceOptions & 0x40))
    {
        u16 held = gKeyBuf[0];
        u16 trig = gKeyTriggerBuf[0];
        if ((held & (L_BUTTON | R_BUTTON | SELECT_BUTTON)) == (L_BUTTON | R_BUTTON | SELECT_BUTTON) &&
            (trig & (L_BUTTON | R_BUTTON | SELECT_BUTTON)))
        {
            gRingTtQuickRestartCount++;
            m4aMPlayAllStop();
            state->finishState = 1; /* Native Retry dispatch (_08051E04) */
            return TRUE;
        }
    }

    /* 2. Per-lap split delta tracking */
    if (ringSettings_ttLapDeltas() && state->driverCount > 0 && state->drivers[0])
    {
        driver = state->drivers[0];
        lap = driver->lap;
        if (lap > sPrevLap && lap <= 3)
        {
            u32 lapIdx = (u32)(lap - 1);
            u32 lapTime = elapsed - sLapStartFrame;
            u16 best = sBestLapFrames[lapIdx];
            sLapStartFrame = elapsed;
            sPrevLap = lap;
            if (best == 0)
            {
                if (lapTime < 0xFFFF)
                    sBestLapFrames[lapIdx] = (u16)lapTime;
                gRingTtLastDelta = 0;
            }
            else
            {
                gRingTtLastDelta = (s32)lapTime - (s32)best;
                if (lapTime < best)
                    sBestLapFrames[lapIdx] = (u16)lapTime;
            }
            gRingTtDeltaTimer = 120;
        }
        else if (lap != sPrevLap)
        {
            sPrevLap = lap;
        }

        if (gRingTtDeltaTimer > 0)
            gRingTtDeltaTimer--;
    }

    return FALSE;
}
#endif
