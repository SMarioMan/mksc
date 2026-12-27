#include "common.h"
#ifdef MKSC_RING
#include "main.h"
#include "scene.h"
#include "driver.h"
#include "ringGhostArchive.h"
#include "ringGhostWorld.h"

extern void sub_8032798(RaceState* state, s32 x, s32 y, u8 tile);
extern void* sub_8048C2C(Driver* driver);
extern void* sub_8058BA8(Driver* driver);

#define GHOST_WORLD_MAX_BROKEN_TILES 512
#define GHOST_WORLD_MAX_ACTORS       16
#define GHOST_WORLD_MAX_DRIVERS      3
#define GHOST_WORLD_BLOOM_WORDS      32 /* 1024-bit Bloom filter */

#define ACTOR_TYPE_BROKEN_PIER_BOO   0x1008u
#define ACTOR_TYPE_SAND_PIRANHA      0x1009u
#define ACTOR_TYPE_SNOWMAN           0x1012u
#define ACTOR_TYPE_SHY_GUY_TENT      0x1018u

typedef struct
{
    u16 mapOffset;
    u8 origTile;
    u8 brokenMask;
} GhostBrokenTile;

typedef struct
{
    s32 origX;
    s32 origY;
    s32 curZ;
    u32 booPhase;
    u16 typeFlags;
    u8 sizeZ;
    u8 checkpointId;
    u8 state[GHOST_WORLD_MAX_DRIVERS];
    u8 piranhaCollidable[GHOST_WORLD_MAX_DRIVERS];
    u8 piranhaTimer[GHOST_WORLD_MAX_DRIVERS];
    u8 piranhaPhase[GHOST_WORLD_MAX_DRIVERS];
} GhostWorldActor;

struct GhostWorldState
{
    u8 replaceTile;
    u8 actorCount;
    u16 pad;
    u32 brokenBloom[GHOST_WORLD_BLOOM_WORDS];
    GhostBrokenTile brokenTiles[GHOST_WORLD_MAX_BROKEN_TILES];
    GhostWorldActor actors[GHOST_WORLD_MAX_ACTORS];
};

/* Permanent .bss footprint: 9 bytes total. */
GhostWorldState* sGhostWorld;
u16 sGhostWorldBrokenCount;
u8 sGhostWorldCurDriver;
static u8 sGhostRunProblematic;

static inline bool32 isMutableCourseActor(u16 typeFlags)
{
    return typeFlags == ACTOR_TYPE_BROKEN_PIER_BOO ||
           typeFlags == ACTOR_TYPE_SAND_PIRANHA ||
           typeFlags == ACTOR_TYPE_SNOWMAN ||
           typeFlags == ACTOR_TYPE_SHY_GUY_TENT;
}

static inline u32 bloomBitIndex(u32 mapOffset)
{
    return (mapOffset ^ (mapOffset >> 6)) & 1023u;
}

static inline u32 tilemapOffsetFromCoords(const RaceState* state, s32 x, s32 y)
{
    s32 tx = (x < 0) ? ((x + 7) >> 3) : (x >> 3);
    s32 ty = (y < 0) ? ((y + 7) >> 3) : (y >> 3);
    u32 strideHalf = *(const u32*)((const u8*)state + 0xE8);
    return (u32)((ty << 1) * (s32)strideHalf + tx);
}

static inline u32 findDriverIndex(const RaceState* state, const Driver* driver)
{
    u32 count = state->driverCount;
    u32 i;
    if (count > GHOST_WORLD_MAX_DRIVERS)
        count = GHOST_WORLD_MAX_DRIVERS;
    for (i = 0; i < count; i++)
    {
        if (state->drivers[i] == driver)
            return i;
    }
    return 0;
}

void ringGhostWorld_reset(void)
{
    sGhostWorld = NULL;
    sGhostWorldBrokenCount = 0;
    sGhostWorldCurDriver = 0;
    sGhostRunProblematic = 0;
}

void ringGhostWorld_markProblematic(const Driver* driver)
{
    if (driver != NULL && driver == gSceneState.raceState.playerDriver)
        sGhostRunProblematic = 1;
}

void ringGhostWorld_stampHeader(u8* recBuf)
{
    u8 flags = 0;
    if (!recBuf)
        return;
    if (sGhostRunProblematic)
        flags |= RING_GHOST_HDR_FLAG_PROBLEMATIC;
    if (recBuf[0x11] >= 32u)
        flags |= RING_GHOST_HDR_FLAG_RETRO;
    recBuf[0x08 + RING_GHOST_HDR_FLAGS_OFF] = flags;
}

void ringGhostWorld_seedRng(const RaceState* state)
{
    /* Only Time Trial (0x0200) and Time Trial Replay (0x8200).
     * Leaves GP (0x0100), GP Demo (0x8100), VS (0x0400), Battle (0x0800) intact. */
    if ((state->curRaceStateUnknown & 0x0F00u) == 0x0200u)
    {
        main_seedRandom((s16)(0x1357 + state->headerTableIdx));
    }
}

void ringGhostWorld_init(RaceState* state)
{
    GhostWorldState* gw;
    Actor* actor;
    u32 i;

    ringGhostWorld_reset();

    /* Only needed when racing against 1 or 2 Ghosts in Time Trial. */
    if ((state->curRaceStateUnknown & 0x2200u) != 0x2200u || state->driverCount <= 1)
        return;

    gw = (GhostWorldState*)frmheap_calloc(&state->frameHeap, 1, sizeof(GhostWorldState));
    if (!gw)
        return;

    gw->replaceTile = (track_getRaceMaterial(state) == 8) ? 8 : 0;

    /* Walk raceState courseObjects active list (RaceState + 0x6EC + 8 = 0x6F4). */
    actor = *(Actor**)((u8*)state + 0x6F4);
    while (actor != NULL && gw->actorCount < GHOST_WORLD_MAX_ACTORS)
    {
        u16 typeFlags = actor->typeFlags;
        if (isMutableCourseActor(typeFlags))
        {
            GhostWorldActor* slot = &gw->actors[gw->actorCount++];
            slot->origX = actor->posX;
            slot->origY = actor->posY;
            slot->curZ = actor->posZ;
            slot->typeFlags = typeFlags;
            slot->sizeZ = actor->sizeZ;
            slot->checkpointId = actor->checkpointId;
            if (typeFlags == ACTOR_TYPE_BROKEN_PIER_BOO)
                slot->booPhase = *(const u32*)((const u8*)actor + 0x64);
            if (typeFlags == ACTOR_TYPE_SAND_PIRANHA)
            {
                for (i = 0; i < GHOST_WORLD_MAX_DRIVERS; i++)
                    slot->piranhaCollidable[i] = 1;
            }
        }
        actor = actor->next;
    }

    sGhostWorld = gw;
}

u8 ringGhostWorld_lookupTile(u32 mapOffset, u8 nativeTile)
{
    const GhostWorldState* gw = sGhostWorld;
    u32 bit, i, count;
    u8 driverMask;

    if (!gw || mapOffset >= 0x10000u)
        return nativeTile;

    bit = bloomBitIndex(mapOffset);
    if ((gw->brokenBloom[bit >> 5] & (1u << (bit & 31u))) == 0)
        return nativeTile;

    count = sGhostWorldBrokenCount;
    driverMask = (u8)(1u << sGhostWorldCurDriver);
    for (i = 0; i < count; i++)
    {
        if (gw->brokenTiles[i].mapOffset == (u16)mapOffset)
            return (gw->brokenTiles[i].brokenMask & driverMask) ? gw->replaceTile : gw->brokenTiles[i].origTile;
    }

    return nativeTile;
}

void ringGhostWorld_onBreakTile(RaceState* state, Driver* driver, s32 x, s32 y)
{
    GhostWorldState* gw = sGhostWorld;
    u8 replaceTile = (track_getRaceMaterial(state) == 8) ? 8 : 0;
    u32 dIdx = 0;

    ringGhostWorld_markProblematic(driver);

    if (gw != NULL)
    {
        u32 mapOffset = tilemapOffsetFromCoords(state, x, y);
        dIdx = findDriverIndex(state, driver);
        if (mapOffset < 0x10000u)
        {
            u8 driverMask = (u8)(1u << dIdx);
            u32 bit = bloomBitIndex(mapOffset);
            u32 count = sGhostWorldBrokenCount;
            u32 i;
            bool32 found = FALSE;

            if (gw->brokenBloom[bit >> 5] & (1u << (bit & 31u)))
            {
                for (i = 0; i < count; i++)
                {
                    if (gw->brokenTiles[i].mapOffset == (u16)mapOffset)
                    {
                        gw->brokenTiles[i].brokenMask |= driverMask;
                        found = TRUE;
                        break;
                    }
                }
            }

            if (!found && count < GHOST_WORLD_MAX_BROKEN_TILES)
            {
                const u8* tilemap = (const u8*)0x02010400;
                gw->brokenTiles[count].mapOffset = (u16)mapOffset;
                gw->brokenTiles[count].origTile = tilemap[mapOffset];
                gw->brokenTiles[count].brokenMask = driverMask;
                gw->brokenBloom[bit >> 5] |= (1u << (bit & 31u));
                sGhostWorldBrokenCount = (u16)(count + 1);
            }
        }
    }

    /* Mutate the shared EWRAM tilemap & BG2 VRAM only for Player 1 (or Solo TT / Replay). */
    if (gw == NULL || dIdx == 0)
        sub_8032798(state, x, y, replaceTile);
}

bool32 ringGhostWorld_shouldSkipNativeCollision(const Actor* actorA, const Actor* actorB)
{
    const Actor* player;
    if (!sGhostWorld)
        return FALSE;

    player = (const Actor*)gSceneState.raceState.playerDriver;
    if (actorA != player && (actorA->typeFlags & 0xF000u) == 0x2000u && isMutableCourseActor(actorB->typeFlags))
        return TRUE;
    if (actorB != player && (actorB->typeFlags & 0xF000u) == 0x2000u && isMutableCourseActor(actorA->typeFlags))
        return TRUE;
    return FALSE;
}

static inline bool32 isGhostActorCollidable(const GhostWorldActor* slot, u32 dIdx)
{
    switch (slot->typeFlags)
    {
    case ACTOR_TYPE_SNOWMAN:
        return slot->state[dIdx] < 2;
    case ACTOR_TYPE_SHY_GUY_TENT:
    case ACTOR_TYPE_BROKEN_PIER_BOO:
        return slot->state[dIdx] == 0;
    case ACTOR_TYPE_SAND_PIRANHA:
        return slot->piranhaCollidable[dIdx] != 0;
    default:
        return FALSE;
    }
}

void ringGhostWorld_collideGhosts(RaceState* state)
{
    GhostWorldState* gw = sGhostWorld;
    u32 dCount, dIdx, aIdx;

    if (!gw || gw->actorCount == 0)
        return;

    dCount = state->driverCount;
    if (dCount > GHOST_WORLD_MAX_DRIVERS)
        dCount = GHOST_WORLD_MAX_DRIVERS;

    for (dIdx = 1; dIdx < dCount; dIdx++)
    {
        Driver* drv = state->drivers[dIdx];
        Actor* da;

        if (!drv)
            continue;
        da = &drv->actor;
        if ((da->flags & 2u) == 0 || da->checkpointId == 127 || da->field_38 > 1)
            continue;

        for (aIdx = 0; aIdx < gw->actorCount; aIdx++)
        {
            GhostWorldActor* slot = &gw->actors[aIdx];
            s32 size;
            Actor proxy;

            if (da->field_38 > 1)
                break;
            if (!isGhostActorCollidable(slot, dIdx))
                continue;

            size = ((s32)da->sizeX + 8) << 14;
            if (math_abs(da->posX - slot->origX) > size)
                continue;

            size = ((s32)da->sizeY + 8) << 14;
            if (math_abs(da->posY - slot->origY) > size)
                continue;

            size = ((s32)da->sizeZ + (s32)slot->sizeZ) << 14;
            if (math_abs(da->posZ - slot->curZ) > size)
                continue;

            /* Build a clean stack proxy with the actor's unmutated coordinates
             * and type so sub_8040128 applies identical driver bounce/hit state. */
            proxy.posX = slot->origX;
            proxy.posY = slot->origY;
            proxy.posZ = slot->curZ;
            proxy.sizeX = 8;
            proxy.sizeY = 8;
            proxy.sizeZ = slot->sizeZ;
            proxy.typeFlags = slot->typeFlags;
            proxy.updateFunc = 0;
            proxy.collideFunc = NULL;
            proxy.flags = 3;
            proxy.checkpointId = slot->checkpointId;
            proxy.field_38 = 0;
            proxy.next = NULL;
            proxy.prev = NULL;

            if (da->collideFunc)
                da->collideFunc(da, &proxy);

            /* Match native callbacks: only transition actor state if booTimer == 0. */
            if (drv->driverHitTimer == 0)
            {
                switch (slot->typeFlags)
                {
                case ACTOR_TYPE_SNOWMAN:
                    /* Native sub_8058098: 0x10->0x20 (still solid), 0x20->0x30 (non-solid). */
                    if (slot->state[dIdx] < 2)
                        slot->state[dIdx]++;
                    break;
                case ACTOR_TYPE_SHY_GUY_TENT:
                    /* Native sub_8058B4C sets 0xE0; sub_8058AB0 calls sub_8058BA8 in Step 6. */
                    slot->state[dIdx] = 1;
                    break;
                case ACTOR_TYPE_BROKEN_PIER_BOO:
                    /* Native sub_8059FAC clears collidability and immediately calls sub_8048C2C. */
                    slot->state[dIdx] = 1;
                    sub_8048C2C(drv);
                    break;
                case ACTOR_TYPE_SAND_PIRANHA:
                    /* Native sub_8057228 sets state 0x10; sub_80570B8 runs chomp lockout in Step 6. */
                    slot->state[dIdx] = 0x10;
                    break;
                default:
                    break;
                }
            }
        }
    }
}

void ringGhostWorld_stepActors(RaceState* state)
{
    GhostWorldState* gw = sGhostWorld;
    u32 dCount, dIdx, aIdx;

    if (!gw || gw->actorCount == 0)
        return;

    dCount = state->driverCount;
    if (dCount > GHOST_WORLD_MAX_DRIVERS)
        dCount = GHOST_WORLD_MAX_DRIVERS;

    for (aIdx = 0; aIdx < gw->actorCount; aIdx++)
    {
        GhostWorldActor* slot = &gw->actors[aIdx];

        if (slot->typeFlags == ACTOR_TYPE_BROKEN_PIER_BOO)
        {
            /* Exact bit-for-bit match of sub_8059F04 vertical bobbing so Ghost
             * Boos keep moving even if Player 1 already consumed the native Boo. */
            s32 phase = (s32)slot->booPhase;
            s32 p = (s16)phase;
            u32 idx;
            if (p < 0)
                p += 0x3F;
            idx = ((u32)(u16)p) >> 6;
            slot->curZ = gSinTable[idx] * 3 + 0x80000;
            slot->booPhase = (u32)(phase + 0x400);
        }
        else if (slot->typeFlags == ACTOR_TYPE_SHY_GUY_TENT)
        {
            for (dIdx = 1; dIdx < dCount; dIdx++)
            {
                if (slot->state[dIdx] == 1)
                {
                    slot->state[dIdx] = 2;
                    if (state->drivers[dIdx])
                        sub_8058BA8(state->drivers[dIdx]);
                }
            }
        }
        else if (slot->typeFlags == ACTOR_TYPE_SAND_PIRANHA)
        {
            /* Exact frame-for-frame match of sub_80570B8 chomp lockout state machine,
             * including same-frame 0x10->0x11 timer decrement fallthrough and
             * 1-frame state 0->1 re-arming. */
            for (dIdx = 1; dIdx < dCount; dIdx++)
            {
                u8 st = slot->state[dIdx];
                if (st == 0)
                {
                    slot->state[dIdx] = 1;
                    slot->piranhaCollidable[dIdx] = 1;
                }
                else if (st == 0x10 || st == 0x11)
                {
                    if (st == 0x10)
                    {
                        slot->state[dIdx] = 0x11;
                        slot->piranhaTimer[dIdx] = 4;
                        slot->piranhaPhase[dIdx] = 0;
                        slot->piranhaCollidable[dIdx] = 0;
                    }
                    if (slot->piranhaTimer[dIdx] > 0)
                    {
                        slot->piranhaTimer[dIdx]--;
                    }
                    else
                    {
                        u8 ph = (u8)(slot->piranhaPhase[dIdx] + 1);
                        slot->piranhaPhase[dIdx] = ph;
                        switch (ph)
                        {
                        case 1:
                            slot->piranhaTimer[dIdx] = 3;
                            break;
                        case 2:
                            slot->piranhaTimer[dIdx] = 6;
                            break;
                        case 3:
                            slot->piranhaTimer[dIdx] = 4;
                            break;
                        case 4:
                            slot->piranhaTimer[dIdx] = 2;
                            break;
                        default:
                            slot->state[dIdx] = 0;
                            break;
                        }
                    }
                }
            }
        }
    }
}

#endif /* MKSC_RING */
