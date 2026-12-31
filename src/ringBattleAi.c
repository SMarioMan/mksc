#include "common.h"
#ifdef MKSC_RING
#include "gba/gba.h"
#include "math.h"
#include "scene.h"
#include "driver.h"
#include "ringBattleAi.h"
#include "ringSettings.h"
#include "ringSessionState.h"

extern const u8 _080D8F44[]; /* native 4-row diagonal nav table */
extern const u8 _080C8738[]; /* OAM cell slot 0 */
extern const u8 _080C8740[]; /* OAM cell slot 1 */
extern const u8 _080C8748[]; /* OAM cell slot 2 */
extern const u8 _080B5C54[]; /* Mario GP LZ77 art */
extern const u8 _080B3DF0[]; /* Mario GP palette */
extern const u8 _080B4288[]; /* Time Trial LZ77 art */
extern const u8 _080B3D30[]; /* Time Trial palette */
extern const u8 _080B6074[]; /* Quick Run LZ77 art */
extern const u8 _080B3E30[]; /* Quick Run palette */
extern const u8 _080B4A9C[]; /* Battle Mode LZ77 art (official stock asset) */
extern const u8 _080B3D70[]; /* Battle Mode palette (official stock asset) */

extern int spm_menuCharIdxToCharId(int menuIdx);
extern void sub_804AE58(RaceState* state, int character, int human);
extern int sub_8032990(RaceState* state, int x, int y, int layer);
extern bool32 ring_reserveBattleActors(RaceState* state);

/* 4th diagonal OAM cell descriptor matching Mirror Mode's 4th slot layout. */
static const u16 sRing1pBattleCell[4] ALIGNED(4) = { 1, 0x00E0, 0xC1E0, 0xB6A0 };

typedef struct
{
    const void* cell;
    const void* art;
    const void* palette;
    s16 x;
    s16 y;
    s32 value;
} ModeOptionDesc;

static const ModeOptionDesc sRing1pModeDescs[4] = {
    { _080C8738, _080B5C54, _080B3DF0,  64,  64, 0 }, /* GAMEMODE_GP */
    { _080C8740, _080B4288, _080B3D30, 108,  82, 1 }, /* GAMEMODE_TIMETRIAL */
    { _080C8748, _080B6074, _080B3E30, 152, 100, 5 }, /* GAMEMODE_QUICKRUN */
    { sRing1pBattleCell, _080B4A9C, _080B3D70, 196, 118, 3 }, /* GAMEMODE_BATTLE */
};

u8 gRingBattleCpuMask;
u32 gRingBattleAiTicks;
static u32 sBattleAiStep;

void ringBattleAi_setup1pModeMenu(u32* widgetBlock)
{
    widgetBlock[3] = (u32)_080D8F44;
    widgetBlock[4] = (u32)sRing1pModeDescs;
    widgetBlock[5] = 4;
}

u32 ringBattleAi_targetCount(u32 humanCount)
{
    u8 mode = ringSettings_activeBattleCpuFill();
    if (humanCount <= 1u)
        return (mode >= RING_BATTLE_CPU_2P && mode <= RING_BATTLE_CPU_8P) ? (u32)(mode + 1u) : 4u;
    if (mode >= RING_BATTLE_CPU_2P && mode <= RING_BATTLE_CPU_8P)
    {
        u32 target = (u32)(mode + 1u);
        return humanCount < target ? target : humanCount;
    }
    return humanCount;
}

static u16 sBattleAiLastHeld[8];

void ringBattleAi_clear(void)
{
    u32 i;
    gRingBattleCpuMask = 0;
    sBattleAiStep = 0;
    for (i = 0; i < 8; i++)
        sBattleAiLastHeld[i] = 0;
}

void ringBattleAi_setupNativeBattle(RaceState* state)
{
    u32 humanCount = state->humanCount;
    u32 target = ringBattleAi_targetCount(humanCount);
    u32 usedMask = 0;
    u32 i;

    ringBattleAi_clear();

    if (target <= humanCount)
        return;

    /* Reserve extra script actors when native 1P/MP Battle has >4 karts. */
    if (target > 4)
        ring_reserveBattleActors(state);

    /* Mark characters already chosen by human drivers. */
    for (i = 0; i < humanCount && i < state->driverCount; i++)
    {
        if (state->drivers[i])
            usedMask |= (1u << (state->drivers[i]->character & 7));
    }

    for (i = humanCount; i < target; i++)
    {
        u32 menuCh = 0;
        int charId = 0;
        for (menuCh = 0; menuCh < 8; menuCh++)
        {
            charId = spm_menuCharIdxToCharId((int)menuCh);
            if (!(usedMask & (1u << (charId & 7))))
                break;
        }
        usedMask |= (1u << (charId & 7));
        ring_selectedCharacters[i] = (u8)charId;
        /* Keep human=1 (field_48 = 0x8040) so sub_803C444 handles balloon pops
         * and elimination identically to human players! */
        sub_804AE58(state, charId, 1);
        gRingBattleCpuMask |= (u8)(1u << i);
    }
}

void ringBattleAi_setupNativeVs(RaceState* state)
{
    u32 humanCount = state->humanCount;
    u32 target;
    u32 usedMask = 0;
    u32 i;

    if (humanCount < 2u || !(state->curRaceStateUnknown & 0x400u))
        return;

    target = ringBattleAi_targetCount(humanCount);
    if (target <= humanCount)
        return;

    /* Reserve extra script actors when Multi-Pak VS backfills past 4 karts. */
    if (target > 4u)
        ring_reserveBattleActors(state);

    for (i = 0; i < humanCount && i < state->driverCount; i++)
    {
        if (state->drivers[i])
            usedMask |= (1u << (state->drivers[i]->character & 7));
    }

    for (i = humanCount; i < target; i++)
    {
        u32 menuCh;
        int charId = 0;
        for (menuCh = 0; menuCh < 8u; menuCh++)
        {
            charId = spm_menuCharIdxToCharId((int)menuCh);
            if (!(usedMask & (1u << (charId & 7))))
                break;
        }
        usedMask |= (1u << (charId & 7));
        ring_selectedCharacters[i] = (u8)charId;
        sub_804AE58(state, charId, 0);
    }
}

void ringBattleAi_setupRingBattle(RaceState* state, u32 humanCount, u8* characters)
{
    u32 target = ringBattleAi_targetCount(humanCount);
    u32 usedMask = 0;
    u32 i;

    gRingBattleCpuMask = 0;
    sBattleAiStep = 0;

    if (target <= humanCount)
        return;

    for (i = 0; i < humanCount; i++)
        usedMask |= (1u << (characters[i] & 7));

    for (i = humanCount; i < target; i++)
    {
        u32 ch = 0;
        int charId;
        while (ch < 8 && (usedMask & (1u << ch)))
            ch++;
        usedMask |= (1u << (ch & 7));
        characters[i] = (u8)(ch & 7);
        charId = spm_menuCharIdxToCharId((int)(ch & 7));
        ring_selectedCharacters[i] = (u8)charId;
        sub_804AE58(state, charId, 1);
        gRingBattleCpuMask |= (u8)(1u << i);
    }
}

static inline u16 translateBattleInput(u16 held, u16 trigger)
{
    if (!(held | trigger))
        return 0;
    return ((held & 0x30) << 4) | ((held & 0x40) << 5) | ((held & 0x80) << 3)
         | ((held & 2) << 13) | ((held & 1) << 15)
         | ((held & 256) >> 4) | ((held & 512) >> 3)
         | ((trigger & 256) >> 6) | ((trigger & 512) >> 2)
         | ((trigger & 4) << 11) | ((trigger & 8) << 9);
}

static u8 sBattleTarget[8];
static u8 sStuckTimer[8];
static u8 sItemHoldTimer[8];
static u8 sLastTileX[8];
static u8 sLastTileY[8];

typedef struct
{
    u8 tx;
    u8 ty;
} BattlePoint;

static const void* sArenaTrackData;
static BattlePoint sArenaBoxes[10];
static u8 sArenaBoxCount;
static BattlePoint sArenaWps[13];
static u8 sArenaWpCount;

typedef struct
{
    const u8* tiles;
    const u8* mat;
    u32 stride;
} BattleArenaMap;

static inline void initBattleArenaMap(const RaceState* state, BattleArenaMap* map)
{
    const u8* trackData = (const u8*)state->trackData;
    map->tiles = (const u8*)0x02010400;
    map->stride = (*(const u32*)((const u8*)state + 0xE8)) << 1;
    map->mat = trackData + *(const u32*)(trackData + 0x88);
}

static inline bool32 isClearFast(const BattleArenaMap* map, s32 x, s32 y)
{
    u8 tileIdx, m;
    if (x < 56 || x > 968 || y < 56 || y > 968)
        return FALSE;
    tileIdx = map->tiles[(u32)(y >> 3) * map->stride + (u32)(x >> 3)];
    m = map->mat[tileIdx];
    /* Avoid solid walls (0x80) and pit/water/lava hazards (0x20..0x2F). */
    return (m & 0x80) == 0 && (m < 0x20 || m >= 0x30);
}

static void refreshArenaCache(const RaceState* state, const BattleArenaMap* map)
{
    static const s16 gridCoords[4] = { 160, 384, 640, 864 };
    const u8* trackData = (const u8*)state->trackData;
    u32 o94, o98, pos;
    int gx, gy, i;

    if (sArenaTrackData == state->trackData)
        return;
    sArenaTrackData = state->trackData;
    sArenaBoxCount = 0;
    sArenaWpCount = 0;

    for (i = 0; i < 8; i++)
    {
        sBattleTarget[i] = 0;
        sStuckTimer[i] = 0;
        sItemHoldTimer[i] = 0;
        sLastTileX[i] = 0;
        sLastTileY[i] = 0;
    }

    /* Parse live Item Box spawn table from track header offset 0x94 (type == 1). */
    o94 = *(const u32*)(trackData + 0x94);
    o98 = *(const u32*)(trackData + 0x98);
    if (o94 && o98 > o94 && (o98 - o94) <= 512u)
    {
        for (pos = o94; pos + 4 <= o98 && sArenaBoxCount < 10; pos += 4)
        {
            u8 type = trackData[pos];
            if (type == 0)
                break;
            if (type == 1)
            {
                u8 btx = trackData[pos + 1];
                u8 bty = trackData[pos + 2];
                if (btx >= 7 && btx <= 120 && bty >= 7 && bty <= 120)
                {
                    sArenaBoxes[sArenaBoxCount].tx = btx;
                    sArenaBoxes[sArenaBoxCount].ty = bty;
                    sArenaBoxCount++;
                }
            }
        }
    }

    /* Build clear navigation waypoints across the arena (center + 4x4 grid, max 13). */
    if (isClearFast(map, 512, 512))
    {
        sArenaWps[sArenaWpCount].tx = 64;
        sArenaWps[sArenaWpCount].ty = 64;
        sArenaWpCount++;
    }
    for (gy = 0; gy < 4 && sArenaWpCount < 13; gy++)
    {
        for (gx = 0; gx < 4 && sArenaWpCount < 13; gx++)
        {
            s32 wx = gridCoords[gx];
            s32 wy = gridCoords[gy];
            if (!isClearFast(map, wx, wy))
            {
                if (isClearFast(map, wx + 32, wy)) wx += 32;
                else if (isClearFast(map, wx - 32, wy)) wx -= 32;
                else if (isClearFast(map, wx, wy + 32)) wy += 32;
                else if (isClearFast(map, wx, wy - 32)) wy -= 32;
                else continue;
            }
            sArenaWps[sArenaWpCount].tx = (u8)(wx >> 3);
            sArenaWps[sArenaWpCount].ty = (u8)(wy >> 3);
            sArenaWpCount++;
        }
    }
}

static void computeBattleAction(const RaceState* state, const BattleArenaMap* map,
                                u32 i, u32 count, u32 step, u16* heldOut, u16* trigOut)
{
    Driver* d;
    u16 held = A_BUTTON;
    u16 trig = 0;
    s32 px, py, yaw;
    s32 tx = 512, ty = 512;
    s32 bestDist = 0x7FFFFFFF;
    s32 targetYaw, dYaw;
    u32 j, slot = i & 7;
    bool32 frontBlocked;
    bool32 closeBlocked;
    bool32 hasItem;
    bool32 seekingBox = FALSE;
    bool32 rearThreat = FALSE;
    u8 cachedTgt;

    d = state->drivers[i];
    if (!d || d->field106_0x17d == 0)
    {
        *heldOut = 0;
        *trigOut = 0;
        return;
    }

    px = d->actor.posX >> 16;
    py = d->actor.posY >> 16;
    yaw = (s32)d->yaw;
    hasItem = (d->statusFlag & 0x10000u) != 0;

    /* Stuck detector: every 32 frames check if bot moved < 2 tiles; if so reverse+turn out. */
    if (((step + slot * 4) & 31) == 0)
    {
        u8 curTx = (u8)(px >> 3);
        u8 curTy = (u8)(py >> 3);
        s32 mv = (curTx > sLastTileX[slot] ? curTx - sLastTileX[slot] : sLastTileX[slot] - curTx)
               + (curTy > sLastTileY[slot] ? curTy - sLastTileY[slot] : sLastTileY[slot] - curTy);
        if (sLastTileX[slot] != 0 && mv < 2)
            sStuckTimer[slot] = 20;
        sLastTileX[slot] = curTx;
        sLastTileY[slot] = curTy;
    }
    if (sStuckTimer[slot] > 0)
    {
        u16 turn = ((slot ^ (step >> 7)) & 1) ? DPAD_LEFT : DPAD_RIGHT;
        sStuckTimer[slot]--;
        /* MKSC has no reverse gear: A+B+turn performs an in-place AB-spin,
         * then release B to accelerate out of the corner. */
        if (sStuckTimer[slot] > 10)
            *heldOut = A_BUTTON | B_BUTTON | turn;
        else
            *heldOut = A_BUTTON | turn;
        *trigOut = 0;
        return;
    }

    /* Check near (24px) and mid (52px) probes straight ahead for walls/hazards. */
    closeBlocked = !isClearFast(map, px + ((math_sin(yaw) * 24) >> 15),
                                     py - ((math_cos(yaw) * 24) >> 15));
    frontBlocked = closeBlocked || !isClearFast(map, px + ((math_sin(yaw) * 52) >> 15),
                                                     py - ((math_cos(yaw) * 52) >> 15));

    /* Refresh opponent target every 4 frames (staggered per bot), or if target is eliminated. */
    cachedTgt = sBattleTarget[slot];
    if (cachedTgt == 0 || (u32)(cachedTgt - 1) >= count || (u32)(cachedTgt - 1) == i ||
        !state->drivers[cachedTgt - 1] || state->drivers[cachedTgt - 1]->field106_0x17d == 0 ||
        ((step + i) & 3) == 0)
    {
        u8 bestIdx = 0;
        for (j = 0; j < count; j++)
        {
            Driver* opp;
            s32 ox, oy, dx, dy, dist, score;
            if (j == i)
                continue;
            opp = state->drivers[j];
            if (!opp || opp->field106_0x17d == 0)
                continue;
            ox = opp->actor.posX >> 16;
            oy = opp->actor.posY >> 16;
            dx = ox - px;
            dy = oy - py;
            dist = dx * dx + dy * dy;
            /* Detect close pursuer behind us for defensive item drops. */
            if (dist < 140 * 140)
            {
                s32 oppAng = (s16)(ArcTan2(-dy, dx) - yaw);
                if (oppAng > 0x5C00 || oppAng < -0x5C00)
                    rearThreat = TRUE;
            }
            /* Penalize targets behind an immediate wall; slightly favor low-balloon prey. */
            score = dist + ((s32)opp->field106_0x17d * 4000);
            if (!isClearFast(map, px + (dx >> 2), py + (dy >> 2)))
                score += 180 * 180;
            if (score < bestDist)
            {
                bestDist = score;
                tx = ox;
                ty = oy;
                bestIdx = (u8)(j + 1);
            }
        }
        sBattleTarget[slot] = bestIdx;
    }
    else
    {
        Driver* opp = state->drivers[cachedTgt - 1];
        s32 dx, dy;
        tx = opp->actor.posX >> 16;
        ty = opp->actor.posY >> 16;
        dx = tx - px;
        dy = ty - py;
        bestDist = dx * dx + dy * dy;
    }

    /* If unarmed, seek the nearest reachable Item Box when within effective range. */
    if (!hasItem && sArenaBoxCount > 0)
    {
        s32 bestBoxDist = 380 * 380;
        s32 bxBest = tx, byBest = ty;
        u32 b;
        for (b = 0; b < sArenaBoxCount; b++)
        {
            s32 bx = (s32)sArenaBoxes[b].tx * 8 + 4;
            s32 by = (s32)sArenaBoxes[b].ty * 8 + 4;
            s32 dx = bx - px;
            s32 dy = by - py;
            s32 bdist = dx * dx + dy * dy;
            if (bdist < bestBoxDist)
            {
                bestBoxDist = bdist;
                bxBest = bx;
                byBest = by;
                seekingBox = TRUE;
            }
        }
        if (seekingBox)
        {
            tx = bxBest;
            ty = byBest;
        }
    }

    /* 1-hop waypoint routing when direct line-of-sight to goal is blocked by a wall. */
    if (sArenaWpCount > 0 && !isClearFast(map, (px + tx) >> 1, (py + ty) >> 1))
    {
        s32 bestWpScore = 0x7FFFFFFF;
        s32 wtx = tx, wty = ty;
        u32 w;
        for (w = 0; w < sArenaWpCount; w++)
        {
            s32 wx = (s32)sArenaWps[w].tx * 8 + 4;
            s32 wy = (s32)sArenaWps[w].ty * 8 + 4;
            s32 d1x = wx - px, d1y = wy - py;
            s32 d1 = d1x * d1x + d1y * d1y;
            if (d1 < 36 * 36)
                continue;
            if (!isClearFast(map, (px + wx) >> 1, (py + wy) >> 1))
                continue;
            {
                s32 d2x = tx - wx, d2y = ty - wy;
                s32 score = d1 + d2x * d2x + d2y * d2y;
                if (score < bestWpScore)
                {
                    bestWpScore = score;
                    wtx = wx;
                    wty = wy;
                }
            }
        }
        tx = wtx;
        ty = wty;
    }

    targetYaw = ArcTan2(-(ty - py), tx - px);
    dYaw = (s16)(targetYaw - yaw);

    if (frontBlocked)
    {
        /* Multi-whisker probe: test +/-40 deg, then +/-85 deg, pick the open side
         * closest to our desired target direction. */
        static const s16 offsets[4] = { 0x1C00, -0x1C00, 0x3C00, -0x3C00 };
        int preferRight = (dYaw >= 0) ? 0 : 1;
        int chosen = -1;
        int k;
        for (k = 0; k < 4; k++)
        {
            int idx = (k ^ preferRight);
            s32 probeYaw = (yaw + offsets[idx]) & 0xFFFF;
            if (isClearFast(map, px + ((math_sin(probeYaw) * 48) >> 15),
                                 py - ((math_cos(probeYaw) * 48) >> 15)))
            {
                chosen = idx;
                break;
            }
        }
        if (chosen >= 0)
        {
            dYaw = offsets[chosen];
        }
        else
        {
            /* Boxed into a corner: AB-spin (A+B+turn) to pivot in place. */
            *heldOut = A_BUTTON | B_BUTTON | (((slot ^ (step >> 7)) & 1) ? DPAD_LEFT : DPAD_RIGHT);
            *trigOut = 0;
            return;
        }
    }

    if (dYaw > 0x0500)
        held |= DPAD_RIGHT;
    else if (dYaw < -0x0500)
        held |= DPAD_LEFT;

    /* AB-spin or hop on very sharp turns so the AI pivots crisply instead of wide arcs. */
    if (dYaw > 0x2400 || dYaw < -0x2400)
    {
        if (closeBlocked)
            held |= B_BUTTON;
        else if (((step + i * 5) & 7) == 0)
        {
            held |= R_BUTTON;
            trig |= R_BUTTON;
        }
    }

    /* Item-aware combat & defense:
     * - Rear pursuer: drop/throw backward (L + DOWN).
     * - Lined up opponent ahead: throw forward (L + UP).
     * - Held > 80 frames (Star/Boo/Lightning/Mushroom): activate (L).
     * - Unarmed roulette spin: tap L periodically to stop roulette quickly. */
    if (hasItem)
    {
        if (sItemHoldTimer[slot] < 255)
            sItemHoldTimer[slot]++;
        if (rearThreat && ((step + slot * 3) & 7) == 0)
        {
            held |= L_BUTTON | DPAD_DOWN;
            trig |= L_BUTTON;
            sItemHoldTimer[slot] = 0;
        }
        else if (!seekingBox && !frontBlocked && dYaw > -0x1400 && dYaw < 0x1400 &&
                 bestDist < 280 * 280 && ((step + slot * 3) & 15) == 0)
        {
            held |= L_BUTTON | DPAD_UP;
            trig |= L_BUTTON;
            sItemHoldTimer[slot] = 0;
        }
        else if (sItemHoldTimer[slot] >= 80 && ((step + slot * 7) & 31) == 0)
        {
            held |= L_BUTTON;
            trig |= L_BUTTON;
            sItemHoldTimer[slot] = 0;
        }
    }
    else
    {
        sItemHoldTimer[slot] = 0;
        if (((step + slot * 7) & 31) == 0)
        {
            held |= L_BUTTON;
            trig |= L_BUTTON;
        }
    }

    *heldOut = held;
    *trigOut = trig;
}

u16 ringBattleAi_computeRawKeys(RaceState* state, u32 slot, u32 step)
{
    BattleArenaMap map;
    u32 count;
    u16 held = 0, trig = 0;
    if (!state)
        return 0;
    count = state->driverCount;
    if (count > 8)
        count = 8;
    if (slot >= count)
        return 0;
    initBattleArenaMap(state, &map);
    refreshArenaCache(state, &map);
    computeBattleAction(state, &map, slot, count, step, &held, &trig);
    return (u16)(held | trig);
}

void ringBattleAi_fillInputs(RaceState* state)
{
    BattleArenaMap map;
    u32 i, count;
    if (!gRingBattleCpuMask || !state)
        return;
    if (!(state->curRaceStateUnknown & RACE_CUR_RACE_STATE_UNKNOWN_MG_MODE))
        return;

    sBattleAiStep++;
    gRingBattleAiTicks++;
    count = state->driverCount;
    if (count > 8)
        count = 8;

    initBattleArenaMap(state, &map);
    refreshArenaCache(state, &map);
    for (i = 0; i < count; i++)
    {
        u16 held = 0, trig = 0;
        if (!(gRingBattleCpuMask & (1u << i)))
            continue;
        if (sBattleAiStep <= 4u || ((i ^ sBattleAiStep) & 3u) == 0u)
        {
            computeBattleAction(state, &map, i, count, sBattleAiStep, &held, &trig);
            sBattleAiLastHeld[i] = held;
        }
        else
        {
            held = sBattleAiLastHeld[i];
        }
        ring_sDriverInputs[i] = translateBattleInput(held, trig);
    }
}

void ringBattleAi_stepInputs(void)
{
    ringBattleAi_fillInputs(&gSceneState.raceState);
}
#endif
