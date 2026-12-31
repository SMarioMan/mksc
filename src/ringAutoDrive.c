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
extern s32 sub_8032C50(RaceState* raceState, s32 x, s32 y, s32 arg3);
extern u8 sub_8032990(RaceState* raceState, s16 tileX, s16 tileY, s32 arg3);

typedef struct
{
    u32 framesDriven;
    u32 wallHits;
    u32 fallOffs;
    u32 offRoadFrames;
    u16 lastLap;
    u16 finishFrames;
} RingAutoDriveStats;

RingAutoDriveStats gRingAutoDriveStats;

typedef struct
{
    const void* trackData;
    u16 nrCheckpoints;
    u8 headerTableIdx;
    u8 lastCheckpoint;
    u8 retreatCheckpoint;
    u8 recovering;
    u8 retreating;
    u8 prevDriverState;
    u32 step;
    u32 motionStep;
    s32 motionX;
    s32 motionY;
    s16 prevWallHitTimer;
    s16 prevYaw;
} AutoDriveState;

static AutoDriveState sAutoDrive;

void ringAutoDrive_reset(void)
{
    sAutoDrive.trackData = 0;
    sAutoDrive.nrCheckpoints = 0;
    sAutoDrive.motionStep = 0;
    sAutoDrive.recovering = 0;
    sAutoDrive.retreating = 0;
    sAutoDrive.prevDriverState = 0;
    sAutoDrive.prevWallHitTimer = 0;
    sAutoDrive.prevYaw = 0;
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

static s32 autoDriveAbs(s32 v)
{
    return (v < 0) ? -v : v;
}

static s32 autoDriveDist(s32 dx, s32 dy)
{
    s32 ax = autoDriveAbs(dx);
    s32 ay = autoDriveAbs(dy);
    return (ax > ay) ? (ax + ((ay * 3) >> 3)) : (ay + ((ax * 3) >> 3));
}

static u16 autoDriveAngle(s32 dx, s32 dy)
{
    /* BIOS ArcTan2(x, y) takes s16; keep deltas safely in range on wide maps. */
    while (dx > 16383 || dx < -16383 || dy > 16383 || dy < -16383)
    {
        dx >>= 1;
        dy >>= 1;
    }
    return ArcTan2((s16)(-dy), (s16)dx);
}

/* Verified MKSC jump/boost ramp tile behavior range (e.g. 0x5C on Bowser Castle 1). */
static bool32 autoDriveIsJumpRamp(RaceState* state, s32 px, s32 py)
{
    u8 tile;
    if (sub_8032C50(state, px << 16, py << 16, 0))
        return FALSE;
    tile = sub_8032990(state, (s16)px, (s16)py, 0);
    return (tile >= 0x50u && tile < 0x60u);
}

/* Classify tile at pixel (px, py): 2 = wall/pit/lava/OOB hazard, 1 = slow off-road, 0 = safe road. */
static u32 autoDriveTileDanger(RaceState* state, s32 px, s32 py)
{
    u8 tile;
    if (sub_8032C50(state, px << 16, py << 16, 0))
        return 2u;
    tile = sub_8032990(state, (s16)px, (s16)py, 0);
    if ((tile & 0x80u) != 0u || (tile >= 0x20u && tile < 0x30u))
        return 2u;
    if ((tile >= 0x10u && tile < 0x20u) || (tile >= 0x30u && tile < 0x40u))
        return 1u;
    return 0u;
}

/* Pick centerline midpoint of lane0/lane1 when safe; if lanes split around a
 * gap, obstacle, or shortcut ramp, fall back to whichever lane is safe road. */
static void autoDrivePoint(RaceState* state, const u16* points, u32 nrCheckpoints,
                           u32 idx, s32* outX, s32* outY)
{
    const u16* lane1 = points + nrCheckpoints * 4u;
    s32 x0 = (s32)points[idx * 4u] * 8;
    s32 y0 = (s32)points[idx * 4u + 1u] * 8;
    s32 x1 = (s32)lane1[idx * 4u] * 8;
    s32 y1 = (s32)lane1[idx * 4u + 1u] * 8;
    s32 mx = (x0 + x1) >> 1;
    s32 my = (y0 + y1) >> 1;
    u32 dm = autoDriveTileDanger(state, mx, my);

    if (dm == 0u)
    {
        *outX = mx;
        *outY = my;
        return;
    }
    {
        u32 d0 = autoDriveTileDanger(state, x0, y0);
        u32 d1 = autoDriveTileDanger(state, x1, y1);
        if (d0 <= d1 && d0 < dm)
        {
            *outX = x0;
            *outY = y0;
        }
        else if (d1 < dm)
        {
            *outX = x1;
            *outY = y1;
        }
        else
        {
            *outX = mx;
            *outY = my;
        }
    }
}

static u16 computeRaceKeys(RaceState* state, Driver* driver, u32 slot)
{
    const u8* track = (const u8*)state->trackData;
    u32 nrCheckpoints = state->nrCheckpoints;
    u32 routeOffset;
    const u8* header;
    const u16* points;
    u32 cp, cp1, cp2, cp3, cp4, target;
    s32 x, y, p1x, p1y, p2x, p2y, p3x, p3y, p4x, p4y;
    s32 tx = 0, ty = 0, dx = 0, dy = 0;
    s32 d1, d2, d3;
    u16 desired, ang1, ang12, ang23, ang34;
    s32 turn12, turn13, turn14;
    s16 slip, yawRate, effYaw, predYaw, err, steerErr;
    s32 absErr, demand, cap, vel, targetVel;
    s32 vx, vy, speedSum;
    u32 fwdNear, fwdMid, fwdFar, fwdVeryFar;
    s32 leftDanger, rightDanger, latBias;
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
        sAutoDrive.prevDriverState = driver->driverState;
        sAutoDrive.prevWallHitTimer = driver->wallHitTimer;
        sAutoDrive.prevYaw = driver->yaw;
        gRingAutoDriveStats.framesDriven = 0;
        gRingAutoDriveStats.wallHits = 0;
        gRingAutoDriveStats.fallOffs = 0;
        gRingAutoDriveStats.offRoadFrames = 0;
        gRingAutoDriveStats.lastLap = driver->lap;
        gRingAutoDriveStats.finishFrames = 0;
    }

    sAutoDrive.step++;
    if (!(driver->statusFlag & DRIVER_STATUS_FINISHED))
    {
        u8 dState = driver->driverState;
        gRingAutoDriveStats.framesDriven++;
        if (driver->wallHitTimer > sAutoDrive.prevWallHitTimer)
            gRingAutoDriveStats.wallHits++;
        if ((dState == DRIVER_STATE_FALLOFF || dState == DRIVER_STATE_DROWNING) &&
            sAutoDrive.prevDriverState != DRIVER_STATE_FALLOFF &&
            sAutoDrive.prevDriverState != DRIVER_STATE_DROWNING)
            gRingAutoDriveStats.fallOffs++;
        if (driver->currentTileBehavior >= 0x10u && driver->currentTileBehavior < 0x40u)
            gRingAutoDriveStats.offRoadFrames++;
        gRingAutoDriveStats.lastLap = driver->lap;
        sAutoDrive.prevDriverState = dState;
        sAutoDrive.prevWallHitTimer = driver->wallHitTimer;
    }
    else if (!gRingAutoDriveStats.finishFrames)
    {
        gRingAutoDriveStats.finishFrames = gRingAutoDriveStats.framesDriven;
        gRingAutoDriveStats.lastLap = driver->lap;
    }

    cp = driver->checkpos32 & 127u;
    while (cp >= nrCheckpoints)
        cp -= nrCheckpoints;
    x = driver->actor.posX >> 16;
    y = driver->actor.posY >> 16;

    if (!sAutoDrive.motionStep || driver->driverState != DRIVER_STATE_NORMAL)
    {
        sAutoDrive.lastCheckpoint = (u8)cp;
        sAutoDrive.motionStep = sAutoDrive.step;
        sAutoDrive.motionX = x;
        sAutoDrive.motionY = y;
        if (driver->driverState != DRIVER_STATE_NORMAL)
        {
            sAutoDrive.recovering = 0;
            sAutoDrive.retreating = 0;
        }
    }
    else if (cp != sAutoDrive.lastCheckpoint)
    {
        s32 mdx = x - sAutoDrive.motionX;
        s32 mdy = y - sAutoDrive.motionY;
        sAutoDrive.lastCheckpoint = (u8)cp;
        if (!sAutoDrive.retreating && mdx * mdx + mdy * mdy >= 144)
            sAutoDrive.recovering = 0;
    }

    if (sAutoDrive.step - sAutoDrive.motionStep >= 75)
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

    cp1 = (cp + 1u < nrCheckpoints) ? cp + 1u : 0u;
    cp2 = (cp1 + 1u < nrCheckpoints) ? cp1 + 1u : 0u;
    cp3 = (cp2 + 1u < nrCheckpoints) ? cp2 + 1u : 0u;
    cp4 = (cp3 + 1u < nrCheckpoints) ? cp3 + 1u : 0u;

    autoDrivePoint(state, points, nrCheckpoints, cp1, &p1x, &p1y);
    autoDrivePoint(state, points, nrCheckpoints, cp2, &p2x, &p2y);
    autoDrivePoint(state, points, nrCheckpoints, cp3, &p3x, &p3y);
    autoDrivePoint(state, points, nrCheckpoints, cp4, &p4x, &p4y);

    if (sAutoDrive.retreating || sAutoDrive.recovering)
    {
        target = sAutoDrive.retreating ? sAutoDrive.retreatCheckpoint : cp;
        autoDrivePoint(state, points, nrCheckpoints, target, &tx, &ty);
        dx = tx - x;
        dy = ty - y;
        if (dx * dx + dy * dy < 576)
        {
            sAutoDrive.retreating = 0;
            sAutoDrive.recovering = 0;
            sAutoDrive.motionStep = sAutoDrive.step;
            sAutoDrive.motionX = x;
            sAutoDrive.motionY = y;
        }
    }

    d1 = autoDriveDist(p1x - x, p1y - y);
    d2 = autoDriveDist(p2x - p1x, p2y - p1y);
    d3 = autoDriveDist(p3x - p2x, p3y - p2y);
    ang1 = autoDriveAngle(p1x - x, p1y - y);
    ang12 = autoDriveAngle(p2x - p1x, p2y - p1y);
    ang23 = autoDriveAngle(p3x - p2x, p3y - p2y);
    ang34 = autoDriveAngle(p4x - p3x, p4y - p3y);

    /* Cumulative heading changes across upcoming checkpoints so multi-checkpoint
     * sweeping hairpins (e.g. Rainbow Road, Sky Garden) are slowed early. */
    turn12 = autoDriveAbs((s16)(ang12 - ang1));
    turn13 = autoDriveAbs((s16)(ang23 - ang1));
    turn14 = autoDriveAbs((s16)(ang34 - ang1));

    if (!sAutoDrive.retreating && !sAutoDrive.recovering)
    {
        /* Only blend toward P2 when close to P1 AND the blended point is safe road,
         * preventing corner-cutting into lava/void/inner walls. */
        tx = p1x;
        ty = p1y;
        if (d1 < 44)
        {
            s32 blend = 44 - d1;
            s32 bx = p1x + ((p2x - p1x) * blend) / 88;
            s32 by = p1y + ((p2y - p1y) * blend) / 88;
            if (autoDriveTileDanger(state, bx, by) == 0u &&
                autoDriveTileDanger(state, (x + bx) >> 1, (y + by) >> 1) == 0u)
            {
                tx = bx;
                ty = by;
            }
        }
        dx = tx - x;
        dy = ty - y;
    }

    desired = autoDriveAngle(dx, dy);

    /* Blend actual movement heading (accounts for slide on ice/turns).
     * Damp yaw rate on straights/gentle bends to eliminate weaving, but give
     * full un-damped steering authority during sharp corners. */
    slip = (s16)(driver->movementHeading - driver->yaw);
    yawRate = (s16)(driver->yaw - sAutoDrive.prevYaw);
    if (yawRate > 1200) yawRate = 1200;
    else if (yawRate < -1200) yawRate = -1200;
    sAutoDrive.prevYaw = driver->yaw;

    effYaw = (s16)(driver->yaw + (slip >> 1));
    err = (s16)(desired - effYaw);
    absErr = autoDriveAbs(err);
    predYaw = (absErr < 2500) ? (s16)(effYaw + (yawRate * 2)) : effYaw;
    steerErr = (s16)(desired - predYaw);

    /* True road top speed cap (surfaceSpeedCap[15] is ~928..992 at 150cc). */
    cap = driver->driverStats.surfaceSpeedCap[15];
    if (cap <= 0)
        cap = 960;
    vel = driver->velocity >> 16;

    demand = absErr;
    if (!sAutoDrive.retreating && !sAutoDrive.recovering)
    {
        if (d1 < 280)
        {
            s32 prox1 = ((280 - d1) * turn12) / 240;
            if (prox1 > demand)
                demand = prox1;
        }
        if (d1 + d2 < 340)
        {
            s32 prox2 = ((340 - (d1 + d2)) * turn13) / 300;
            if (prox2 > demand)
                demand = prox2;
        }
        if (d1 + d2 + d3 < 380)
        {
            s32 prox3 = ((380 - (d1 + d2 + d3)) * turn14) / 380;
            if (prox3 > demand)
                demand = prox3;
        }
    }
    if ((driver->currentTileBehavior >= 0x10u && driver->currentTileBehavior < 0x40u) ||
        autoDriveAbs(slip) > 1400)
        demand += 1600;

    if (sAutoDrive.retreating || sAutoDrive.recovering)
    {
        targetVel = (cap * 40) / 100;
    }
    else if (demand <= 1600)
    {
        targetVel = cap + 256;
    }
    else if (demand >= 11000)
    {
        targetVel = (cap * 26) / 100;
    }
    else
    {
        s32 pct = 100 - ((demand - 1600) * 74) / 9400;
        targetVel = (cap * pct) / 100;
    }

    /* Forward & lateral tile hazard feelers along current velocity vector.
     * Detects walls (0x80+), pits/lava/void (0x20..0x2F), and OOB before impact,
     * while keeping full speed across verified 0x50..0x5F mandatory jump ramps. */
    vx = driver->velocityX;
    vy = driver->velocityY;
    speedSum = autoDriveAbs(vx) + autoDriveAbs(vy);
    if (speedSum > 96 && !(driver->kartFlags & KART_FLAG_AIRBORNE))
    {
        s32 f1x = x + ((vx * 7) >> 8);
        s32 f1y = y + ((vy * 7) >> 8);
        s32 f2x = x + ((vx * 14) >> 8);
        s32 f2y = y + ((vy * 14) >> 8);
        s32 f3x = x + ((vx * 21) >> 8);
        s32 f3y = y + ((vy * 21) >> 8);
        s32 f4x = x + ((vx * 28) >> 8);
        s32 f4y = y + ((vy * 28) >> 8);

        /* Normalized ~16px perpendicular left/right offset to sense edges early. */
        s32 rx = (-vy * 16) / speedSum;
        s32 ry = (vx * 16) / speedSum;

        bool32 onJumpRamp = (driver->currentTileBehavior >= 0x50u && driver->currentTileBehavior < 0x60u)
            || (absErr < 2800 && turn12 < 3600 &&
                (autoDriveIsJumpRamp(state, f1x, f1y) ||
                 autoDriveIsJumpRamp(state, f2x, f2y) ||
                 autoDriveIsJumpRamp(state, f3x, f3y)));

        fwdNear = autoDriveTileDanger(state, f1x, f1y);
        fwdMid = autoDriveTileDanger(state, f2x, f2y);
        fwdFar = autoDriveTileDanger(state, f3x, f3y);
        fwdVeryFar = autoDriveTileDanger(state, f4x, f4y);

        if (onJumpRamp)
        {
            targetVel = cap + 256;
        }
        else if (fwdNear >= 2u)
        {
            s32 lim = (cap * 18) / 100;
            if (targetVel > lim) targetVel = lim;
        }
        else if (fwdMid >= 2u)
        {
            s32 lim = (cap * 32) / 100;
            if (targetVel > lim) targetVel = lim;
        }
        else if (fwdFar >= 2u)
        {
            s32 lim = (cap * 48) / 100;
            if (targetVel > lim) targetVel = lim;
        }
        else if (fwdVeryFar >= 2u)
        {
            s32 lim = (cap * 64) / 100;
            if (targetVel > lim) targetVel = lim;
        }
        else if (fwdMid == 1u && targetVel > (cap * 72) / 100)
        {
            targetVel = (cap * 72) / 100;
        }

        rightDanger = (s32)autoDriveTileDanger(state, f1x + rx, f1y + ry)
                    + (s32)autoDriveTileDanger(state, f2x + rx, f2y + ry);
        leftDanger = (s32)autoDriveTileDanger(state, f1x - rx, f1y - ry)
                   + (s32)autoDriveTileDanger(state, f2x - rx, f2y - ry);

        latBias = (leftDanger - rightDanger) * ((fwdNear >= 2u || fwdMid >= 2u) ? 2000 : 1400);
        if (latBias > 4800) latBias = 4800;
        else if (latBias < -4800) latBias = -4800;
        steerErr = (s16)(steerErr + latBias);
    }

    if (driver->kartFlags & KART_FLAG_AIRBORNE)
    {
        keys = A_BUTTON;
    }
    else if (absErr > 10000 && vel > (cap * 28) / 100)
    {
        keys = B_BUTTON;
    }
    else if (vel > targetVel + 90)
    {
        keys = B_BUTTON;
    }
    else if (vel > targetVel)
    {
        keys = 0;
    }
    else
    {
        keys = A_BUTTON;
    }

    if (steerErr > 300)
        keys |= DPAD_RIGHT;
    else if (steerErr < -300)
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
