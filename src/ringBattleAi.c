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
    if (humanCount <= 1)
        return (mode == RING_BATTLE_CPU_8P) ? 8u : 4u;
    if (mode == RING_BATTLE_CPU_4P)
        return humanCount < 4u ? 4u : humanCount;
    if (mode == RING_BATTLE_CPU_8P)
        return humanCount < 8u ? 8u : humanCount;
    return humanCount;
}

void ringBattleAi_clear(void)
{
    gRingBattleCpuMask = 0;
    sBattleAiStep = 0;
}

void ringBattleAi_setupNativeBattle(RaceState* state)
{
    u32 humanCount = state->humanCount;
    u32 target = ringBattleAi_targetCount(humanCount);
    u32 usedMask = 0;
    u32 i;

    gRingBattleCpuMask = 0;
    sBattleAiStep = 0;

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
    u8 tileIdx;
    if (x < 56 || x > 968 || y < 56 || y > 968)
        return FALSE;
    tileIdx = map->tiles[(u32)(y >> 3) * map->stride + (u32)(x >> 3)];
    return (map->mat[tileIdx] & 0x80) == 0;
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
    u32 j;
    bool32 frontBlocked;
    bool32 closeBlocked;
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

    /* Check near (24px) and mid (52px) probes straight ahead for walls/hazards. */
    closeBlocked = !isClearFast(map, px + ((math_sin(yaw) * 24) >> 15),
                                     py - ((math_cos(yaw) * 24) >> 15));
    frontBlocked = closeBlocked || !isClearFast(map, px + ((math_sin(yaw) * 52) >> 15),
                                                     py - ((math_cos(yaw) * 52) >> 15));

    /* Refresh opponent target every 4 frames (staggered per bot), or if target is eliminated. */
    cachedTgt = sBattleTarget[i & 7];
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
            /* Penalize targets behind an immediate wall so AI navigates around or picks open prey. */
            score = dist;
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
        sBattleTarget[i & 7] = bestIdx;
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
            /* Boxed into a corner: brake/reverse and spin out. */
            *heldOut = B_BUTTON | ((i & 1) ? DPAD_LEFT : DPAD_RIGHT);
            *trigOut = 0;
            return;
        }
    }

    if (dYaw > 0x0500)
        held |= DPAD_RIGHT;
    else if (dYaw < -0x0500)
        held |= DPAD_LEFT;

    /* Brake + hop on very sharp turns so the AI pivots crisply instead of wide arcs. */
    if (dYaw > 0x2400 || dYaw < -0x2400)
    {
        if (closeBlocked)
            held = (held & ~A_BUTTON) | B_BUTTON;
        else if (((step + i * 5) & 7) == 0)
        {
            held |= R_BUTTON;
            trig |= R_BUTTON;
        }
    }

    /* Fire held items when aligned with an opponent at effective range (or periodically). */
    if ((!frontBlocked && dYaw > -0x1200 && dYaw < 0x1200 && bestDist < 260 * 260 &&
         ((step + i * 3) & 15) == 0) ||
        ((step + i * 7) & 63) == 0)
    {
        held |= L_BUTTON;
        trig |= L_BUTTON;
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
    for (i = 0; i < count; i++)
    {
        u16 held = 0, trig = 0;
        if (!(gRingBattleCpuMask & (1u << i)))
            continue;
        computeBattleAction(state, &map, i, count, sBattleAiStep, &held, &trig);
        ring_sDriverInputs[i] = translateBattleInput(held, trig);
    }
}

void ringBattleAi_stepInputs(void)
{
    ringBattleAi_fillInputs(&gSceneState.raceState);
}
#endif
