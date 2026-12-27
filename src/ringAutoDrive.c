#include "common.h"
#ifdef MKSC_RING
#include "gba/gba.h"
#include "scene.h"
#include "driver.h"
#include "ringAutoDrive.h"
#include "ringBattleAi.h"
#include "ringMirror.h"
#include "ringSettings.h"
#include "ringLink.h"
#include "sio2.h"

extern bool32 race_main(void);

typedef struct
{
    const void* trackData;
    u16 nrCheckpoints;
    u8 headerTableIdx;
    u8 lastCheckpoint;
    u8 retreatCheckpoint;
    u8 recovering;
    u8 retreating;
    u8 pad;
    u32 step;
    u32 motionStep;
    s32 motionX;
    s32 motionY;
} AutoDriveState;

static AutoDriveState sAutoDrive;

void ringAutoDrive_reset(void)
{
    sAutoDrive.trackData = 0;
    sAutoDrive.nrCheckpoints = 0;
    sAutoDrive.motionStep = 0;
    sAutoDrive.recovering = 0;
    sAutoDrive.retreating = 0;
}

static bool32 autoDriveEnabledForLocal(bool32 inRingLink, u32 localPlayerId)
{
    u8 mode = ringSettings_activeAutoDrive();
    if (mode == RING_AUTO_DRIVE_ALL)
        return TRUE;
    if (mode == RING_AUTO_DRIVE_PEERS)
        return inRingLink && localPlayerId > 0;
    return FALSE;
}

static u16 computeRaceKeys(RaceState* state, Driver* driver, u32 slot)
{
    const u8* track = (const u8*)state->trackData;
    u32 nrCheckpoints = state->nrCheckpoints;
    u32 routeOffset;
    const u8* header;
    const u16* points;
    u32 cp, target;
    s32 x, y, tx, ty, dx, dy;
    u16 desired;
    s16 err;
    u16 keys;

    if (!track || (u32)track < 0x08000000u || (u32)track >= 0x0A000000u)
        return 0;
    if (nrCheckpoints < 2 || nrCheckpoints > 128)
        return 0;

    routeOffset = *(const u32*)(track + 0xCC);
    if (!routeOffset)
        return 0;
    header = track + routeOffset;
    points = (const u16*)(header + header[3] + ((u32)header[4] << 8));

    if (sAutoDrive.trackData != track ||
        sAutoDrive.nrCheckpoints != (u16)nrCheckpoints ||
        sAutoDrive.headerTableIdx != state->headerTableIdx)
    {
        sAutoDrive.trackData = track;
        sAutoDrive.nrCheckpoints = (u16)nrCheckpoints;
        sAutoDrive.headerTableIdx = state->headerTableIdx;
        sAutoDrive.motionStep = 0;
        sAutoDrive.recovering = 0;
        sAutoDrive.retreating = 0;
    }

    sAutoDrive.step++;
    cp = driver->checkpos32 & 127u;
    while (cp >= nrCheckpoints)
        cp -= nrCheckpoints;
    x = driver->actor.posX >> 16;
    y = driver->actor.posY >> 16;

    if (!sAutoDrive.motionStep)
    {
        sAutoDrive.lastCheckpoint = (u8)cp;
        sAutoDrive.motionStep = sAutoDrive.step;
        sAutoDrive.motionX = x;
        sAutoDrive.motionY = y;
    }
    else if (cp != sAutoDrive.lastCheckpoint)
    {
        s32 mdx = x - sAutoDrive.motionX;
        s32 mdy = y - sAutoDrive.motionY;
        sAutoDrive.lastCheckpoint = (u8)cp;
        if (!sAutoDrive.retreating && mdx * mdx + mdy * mdy >= 144)
            sAutoDrive.recovering = 0;
    }

    if (sAutoDrive.step - sAutoDrive.motionStep >= 120)
    {
        s32 mdx = x - sAutoDrive.motionX;
        s32 mdy = y - sAutoDrive.motionY;
        if (mdx * mdx + mdy * mdy < 144)
        {
            if (sAutoDrive.recovering)
            {
                u32 base = sAutoDrive.retreating ? sAutoDrive.retreatCheckpoint : cp;
                sAutoDrive.retreatCheckpoint = (u8)(base ? base - 1 : nrCheckpoints - 1);
                sAutoDrive.retreating = 1;
            }
            sAutoDrive.recovering = 1;
        }
        sAutoDrive.motionStep = sAutoDrive.step;
        sAutoDrive.motionX = x;
        sAutoDrive.motionY = y;
    }

    if (sAutoDrive.retreating)
        target = sAutoDrive.retreatCheckpoint;
    else if (sAutoDrive.recovering)
        target = cp;
    else
        target = (cp + 1 < nrCheckpoints) ? cp + 1 : 0;

    {
        const u16* lane1 = points + nrCheckpoints * 4u;
        tx = (s32)(points[target * 4] + lane1[target * 4]) * 4;
        ty = (s32)(points[target * 4 + 1] + lane1[target * 4 + 1]) * 4;
        dx = tx - x;
        dy = ty - y;

        if (sAutoDrive.retreating || sAutoDrive.recovering)
        {
            if (dx * dx + dy * dy < 576)
            {
                sAutoDrive.retreating = 0;
                sAutoDrive.recovering = 0;
                sAutoDrive.motionStep = sAutoDrive.step;
                sAutoDrive.motionX = x;
                sAutoDrive.motionY = y;
                target = (cp + 1 < nrCheckpoints) ? cp + 1 : 0;
                tx = (s32)(points[target * 4] + lane1[target * 4]) * 4;
                ty = (s32)(points[target * 4 + 1] + lane1[target * 4 + 1]) * 4;
                dx = tx - x;
                dy = ty - y;
            }
        }

        /* BIOS ArcTan2(x, y) takes s16; keep deltas safely in range on wide maps. */
        while (dx > 16383 || dx < -16383 || dy > 16383 || dy < -16383)
        {
            dx >>= 1;
            dy >>= 1;
        }
        desired = ArcTan2((s16)(-dy), (s16)dx);
        err = (s16)(desired - driver->yaw);

        keys = (err > 7000 || err < -7000) ? (u16)(A_BUTTON | B_BUTTON | R_BUTTON) : (u16)A_BUTTON;
    }
    if (err > 450)
        keys |= DPAD_RIGHT;
    else if (err < -450)
        keys |= DPAD_LEFT;

    /* Stagger periodic item firing across players in GP/VS, only when straight ahead. */
    if (!(state->curRaceStateUnknown & 0x200u) &&
        ((sAutoDrive.step + slot * 17u) & 127u) == 0u && err >= -1200 && err <= 1200)
        keys |= L_BUTTON;

    return keys;
}

u16 ringAutoDrive_sampleKeys(u16 physicalKeys, bool32 inRingLink, u32 localPlayerId)
{
    RaceState* state;
    Driver* driver;
    u32 videoMode;
    u32 slot;
    u16 keys;

    /* Physical input always takes immediate priority for manual override/pause/exit. */
    if (physicalKeys != 0)
        return physicalKeys;

    if (!autoDriveEnabledForLocal(inRingLink, localPlayerId))
        return 0;

    if (inRingLink && !ring_isInRace())
    {
        sAutoDrive.nrCheckpoints = 0;
        return 0;
    }

    videoMode = REG_DISPCNT & 7u;
    if (videoMode == 3u || videoMode == 4u)
    {
        sAutoDrive.nrCheckpoints = 0;
        return 0;
    }

    if ((void*)gSceneState.sceneMainFunc != (void*)race_main)
    {
        sAutoDrive.nrCheckpoints = 0;
        return 0;
    }

    state = &gSceneState.raceState;
    /* Only drive during active unpaused gameplay (phase 3, pause bit 0x40 clear). */
    if ((state->raceOptions & 0x40u) || (state->raceOptions & 0x0Fu) != 3u)
    {
        sAutoDrive.nrCheckpoints = 0;
        return 0;
    }

    slot = state->localPlayerId;
    if (slot >= 8u || slot >= state->driverCount)
        return 0;
    driver = state->drivers[slot];
    if (!driver || !(driver->statusFlag & 0x8000u))
        return 0;

    if (state->curRaceStateUnknown & RACE_CUR_RACE_STATE_UNKNOWN_MG_MODE)
    {
        sAutoDrive.step++;
        keys = ringBattleAi_computeRawKeys(state, slot, sAutoDrive.step);
    }
    else
    {
        keys = computeRaceKeys(state, driver, slot);
    }

    /* updateKeys() applies ringMirror_swapKeys() after sampling; pre-swap so
     * Auto-Drive steers correctly in Mirror Mode too. */
    if (ringMirror_isRaceActive())
        keys = ringMirror_swapKeys(keys);

    return keys;
}

u16 ringAutoDrive_sampleSio2KeyInput(void)
{
    u16 phys = (u16)(~REG_KEYINPUT & 0x03FFu);
    u32 localId = (sio2_sMPlayerId.mPlayerId >= 0) ? (u32)sio2_sMPlayerId.mPlayerId : 0u;
    u16 active = ringAutoDrive_sampleKeys(phys, FALSE, localId);
    return (u16)(~active & 0x03FFu);
}
#endif
