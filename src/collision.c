#include "common.h"
#include "scene.h"
#include "collision.h"
#ifdef MKSC_RING
#include <stddef.h>
#include "ringGhostWorld.h"
#endif

extern u8 col_sCpoiStartIndicesActive[128];
extern u8 col_sCpoiStartIndicesPassive[128];

#ifdef MKSC_RING
/* No callbacks run during sorting. Cache the immutable checkpoint bytes on
 * the fast system stack instead of chasing two EWRAM pointers per comparison.
 *
 * This produces the exact same permutation as the native selection sort:
 * - bucketCount[] tracks remaining occurrences of each key in keys[i..count-1],
 *   so advancing curKey yields the exact suffix minimum without scanning.
 * - firstPos[k] is a lower bound on the first index >= i+1 holding key k.
 *   When keys[i] > curKey we scan from max(firstPos[curKey], i+1) to find the
 *   exact first occurrence of curKey, swap, advance firstPos[curKey] = selected+1,
 *   and pull down firstPos[oldKey] if selected < firstPos[oldKey].
 * This eliminates the O(N^2) suffixMin recomputation on actor-heavy courses
 * like Snow Land while preserving 100% bit-exact stock collision order. */
static void ring_sortCheckpointSelection(u8* keys, Actor** actorList, int count, int maxKey)
{
    extern u32 ring_ewramScratch[128];
    u8* bucketCount = (u8*)&ring_ewramScratch[0];
    u8* firstPos = (u8*)&ring_ewramScratch[32];
    u32* bc32 = &ring_ewramScratch[0];
    u32* fp32 = &ring_ewramScratch[32];
    int words = (maxKey + 4) >> 2;
    int i, curKey;

    for (i = 0; i < words; i++)
    {
        bc32[i] = 0;
        fp32[i] = 0xFFFFFFFFu;
    }
    for (i = 0; i < count; i++)
    {
        u8 k = keys[i];
        bucketCount[k]++;
        if (firstPos[k] == 0xFFu)
            firstPos[k] = (u8)i;
    }
    curKey = 0;
    for (i = 0; i < count - 1; i++)
    {
        u8 oldKey;
        int selected;
        Actor* tempActor;
        while (bucketCount[curKey] == 0)
            curKey++;
        bucketCount[curKey]--;
        oldKey = keys[i];
        if (oldKey == curKey)
            continue;
        selected = firstPos[curKey];
        if (selected <= i)
            selected = i + 1;
        while (keys[selected] != curKey)
            selected++;
        tempActor = actorList[selected];
        keys[selected] = oldKey;
        keys[i] = (u8)curKey;
        actorList[selected] = actorList[i];
        actorList[i] = tempActor;
        firstPos[curKey] = (u8)(selected + 1);
        if ((u8)selected < firstPos[oldKey])
            firstPos[oldKey] = (u8)selected;
    }
}
#endif

static void sortByCheckpoint(Actor** actorList, int actorCount, u8* cpoiStartIndices, int nrCheckpoints)
{
    int i, j;
    int idx;
#ifdef MKSC_RING
    u8 checkpointKeys[64];
    bool32 sorted = TRUE;
    u8 prevKey = 0;
    int maxKey = 0;
    for (i = 0; i < actorCount; i++)
    {
        u8 key = actorList[i]->checkpointId;
        checkpointKeys[i] = key;
        if (key < prevKey)
            sorted = FALSE;
        if (key > maxKey)
            maxKey = key;
        prevKey = key;
    }
    if (!sorted)
        ring_sortCheckpointSelection(checkpointKeys, actorList, actorCount, maxKey);
#else
    for (i = 0; i < actorCount - 1; i++)
    {
        Actor* tempActor;
        int checkpointId = actorList[i]->checkpointId;
        idx = i;
        for (j = i + 1; j < actorCount; j++)
        {
            if (actorList[j]->checkpointId < checkpointId)
            {
                checkpointId = actorList[j]->checkpointId;
                idx = j;
            }
        }
        tempActor = actorList[idx];
        actorList[idx] = actorList[i];
        actorList[i] = tempActor;
    }
#endif
    j = 0;
    i = 0;
    idx = 0;
    for (; j < actorCount; j++)
    {
#ifdef MKSC_RING
        int checkpoint = checkpointKeys[j];
        while (i <= checkpoint)
#else
        while (i <= actorList[j]->checkpointId)
#endif
            cpoiStartIndices[i++] = idx;
        idx++;
    }
    while (i < nrCheckpoints)
        cpoiStartIndices[i++] = idx;
}

#ifdef MKSC_RING
/* Static passive obstacles (snowmen, trees, coins, item boxes) never collide
 * with one another, so a single O(N) counting sort + simultaneous prefix sum
 * for cpoiStartIndices is both much faster and preserves identical collision
 * semantics on actor-heavy courses such as Snow Land and Yoshi Desert.
 * Uses ring_ewramScratch (512 B = 128B counts + 128B writePos + 256B tmp)
 * so sp_usr stack usage stays minimal (< 100 B). */
static void sortByCheckpointPassive(Actor** actorList, int actorCount, u8* cpoiStartIndices, int nrCheckpoints)
{
    extern u32 ring_ewramScratch[128];
    u8 checkpointKeys[64];
    u8* bucketCount = (u8*)&ring_ewramScratch[0];
    u8* writePos = (u8*)&ring_ewramScratch[32];
    Actor** tmp = (Actor**)&ring_ewramScratch[64];
    u32* bc32 = &ring_ewramScratch[0];
    int words = (nrCheckpoints + 3) >> 2;
    bool32 sorted = TRUE;
    u8 prevKey = 0;
    int i, pos;

    for (i = 0; i < words; i++)
        bc32[i] = 0;
    for (i = 0; i < actorCount; i++)
    {
        u8 key = actorList[i]->checkpointId;
        checkpointKeys[i] = key;
        bucketCount[key]++;
        if (key < prevKey)
            sorted = FALSE;
        prevKey = key;
    }
    pos = 0;
    for (i = 0; i < nrCheckpoints; i++)
    {
        cpoiStartIndices[i] = (u8)pos;
        writePos[i] = (u8)pos;
        pos += bucketCount[i];
    }
    if (!sorted)
    {
        for (i = 0; i < actorCount; i++)
            tmp[writePos[checkpointKeys[i]]++] = actorList[i];
        for (i = 0; i < actorCount; i++)
            actorList[i] = tmp[i];
    }
}
#endif

static inline bool32 somethingField38(Actor* actorA, Actor* actorB)
{
    int tmp = actorA->field_38;
    if ((tmp | actorB->field_38) > 1)
        return FALSE;
    return TRUE;
}

static inline void collide(Actor* actorA, Actor* actorB)
{
    int size;

    if (actorA == actorB)
        return;

    size = (actorA->sizeX + actorB->sizeX) << 14;
    if (math_abs(actorA->posX - actorB->posX) > size)
        return;

    size = (actorA->sizeY + actorB->sizeY) << 14;
    if (math_abs(actorA->posY - actorB->posY) > size)
        return;

    size = (actorA->sizeZ + actorB->sizeZ) << 14;
    if (math_abs(actorA->posZ - actorB->posZ) > size)
        return;

    if (somethingField38(actorA, actorB))
    {
        if (actorA->collideFunc)
            actorA->collideFunc(actorA, actorB);
        if (actorB->collideFunc)
            actorB->collideFunc(actorB, actorA);
    }
}

#ifdef MKSC_RING
/* Hoist actorA's position/size into registers across the inner j-loop.
 * Reload only if a collision callback actually fires (rare). */
bool32 __attribute__((noinline, used)) collideAfterX(Actor* actorA, Actor* actorB);
bool32 __attribute__((noinline, used)) collideAfterX(Actor* actorA, Actor* actorB)
{
    int size = (actorA->sizeY + actorB->sizeY) << 14;
    if (math_abs(actorA->posY - actorB->posY) > size)
        return FALSE;

    size = (actorA->sizeZ + actorB->sizeZ) << 14;
    if (math_abs(actorA->posZ - actorB->posZ) > size)
        return FALSE;

    if (somethingField38(actorA, actorB))
    {
        if (sGhostWorld && ringGhostWorld_shouldSkipNativeCollision(actorA, actorB))
            return FALSE;
        if (actorA->collideFunc)
            actorA->collideFunc(actorA, actorB);
        if (actorB->collideFunc)
            actorB->collideFunc(actorB, actorA);
        return TRUE;
    }
    return FALSE;
}

/* Both native checkpoint-window sweeps (active/active, then active/passive)
 * in one ARM routine. It is linked directly after intr_main in ROM, so
 * irq_init()'s fixed 512-byte copy of intr_main into IWRAM also copies this
 * code; it runs from that otherwise unused IWRAM tail (see build.py).
 * The code must stay position independent: no switch tables and no address
 * of a local function; external calls are long calls through literals.
 *
 * Every native range call is reproduced in order. Ranges whose start is not
 * below their end are no-ops natively too, so the native guards are implied.
 * List counts and entries are reread from memory where the native loops
 * reread them, because collision callbacks may run between pairs. */
/* Layout facts used by the assembly below. */
typedef char ring_colCheck0[(offsetof(Actor, sizeX) == 12) ? 1 : -1];
typedef char ring_colCheck1[(offsetof(Actor, checkpointId) == 54) ? 1 : -1];
typedef char ring_colCheck2[(offsetof(CollisionList, activeList) == 4) ? 1 : -1];
typedef char ring_colCheck3[(offsetof(CollisionList, passiveList) == 100) ? 1 : -1];
typedef char ring_colCheck4[(offsetof(CollisionList, passiveCount) == 1) ? 1 : -1];

/* void ring_collideFast(const CollisionList* colList, int nrCheckpoints)
 * r4 colList, r5 nrCheckpoints, r6 list offset (0 = active/active pass,
 * 96 = active/passive pass), r7 start indices, r8 i, r9 actorA,
 * r10 start index s, r11 end index e.
 * .Lcol_range (from=r0, to=r1) is the X-rejection loop of collideRangeCached:
 * actorA's posX/sizeX stay in registers and are reloaded only after a
 * callback ran; Y/Z/field_38/callbacks stay in collideAfterX (ROM).
 * Size limit: 0x124 bytes (512-byte intr_main copy minus intr_main). */
asm_unified(
    ".section .ring_tail,\"ax\",%progbits\n"
    ".arm\n"
    ".align 2\n"
    ".global ring_collideFast\n"
    ".type ring_collideFast, %function\n"
    "ring_collideFast:\n"
    "    push {r4-r11, lr}\n"
    "    mov r4, r0\n"
    "    mov r5, r1\n"
    "    mov r6, #0\n"
    ".Lcol_pass:\n"
    "    cmp r6, #0\n"
    "    ldreq r7, =col_sCpoiStartIndicesActive\n"
    "    ldrne r7, =col_sCpoiStartIndicesPassive\n"
    "    mov r8, #0\n"
    ".Lcol_actor:\n"
    "    ldrb r0, [r4]\n"
    "    cmp r8, r0\n"
    "    bge .Lcol_pass_next\n"
    "    add r0, r4, #4\n"
    "    ldr r9, [r0, r8, lsl #2]\n"
    "    ldrb r0, [r9, #54]\n"
    "    cmp r0, #127\n"
    "    beq .Lcol_actor_next\n"
    "    subs r1, r0, #2\n"
    "    addmi r1, r1, r5\n"
    "    add r2, r0, #3\n"
    "    cmp r2, r5\n"
    "    subge r2, r2, r5\n"
    "    ldrb r10, [r7, r1]\n"
    "    ldrb r11, [r7, r2]\n"
    /* lo = pass ? 0 : i + 1; active pass: if (s < i + 1) s = i + 1.
     * In the passive pass the flags come from cmp r6 (r6 > 0): no 'lt'. */
    "    cmp r6, #0\n"
    "    movne r3, #0\n"
    "    addeq r3, r8, #1\n"
    "    cmpeq r10, r3\n"
    "    movlt r10, r3\n"
    "    cmp r10, r11\n"
    "    movlt r0, r10\n"
    "    movge r0, r3\n"
    "    mov r1, r11\n"
    "    bl .Lcol_range\n"
    "    cmp r10, r11\n"
    "    blt .Lcol_actor_next\n"
    "    mov r0, r10\n"
    /* Reread activeCount (offset 0) or passiveCount (offset 1 = 96 >> 6). */
    "    ldrb r1, [r4, r6, lsr #6]\n"
    "    bl .Lcol_range\n"
    ".Lcol_actor_next:\n"
    "    add r8, r8, #1\n"
    "    b .Lcol_actor\n"
    ".Lcol_pass_next:\n"
    "    eors r6, r6, #96\n"
    "    bne .Lcol_pass\n"
    "    pop {r4-r11, lr}\n"
    "    bx lr\n"
    /* p and endP are biased by -4 (list = colList + 4 + r6); pre-indexed
     * loads add the 4 back while the p < endP comparison is unchanged. */
    ".Lcol_range:\n"
    "    push {r4-r7, lr}\n"
    "    add r2, r4, r6\n"
    "    add r4, r2, r0, lsl #2\n"
    "    add r5, r2, r1, lsl #2\n"
    ".Lcol_reload:\n"
    "    ldr r6, [r9]\n"
    "    ldrb r7, [r9, #12]\n"
    ".Lcol_pair:\n"
    "    cmp r4, r5\n"
    "    popcs {r4-r7, pc}\n"
    "    ldr r1, [r4, #4]!\n"
    "    cmp r1, r9\n"
    "    beq .Lcol_pair\n"
    "    ldr r0, [r1]\n"
    "    subs r0, r6, r0\n"
    "    rsbmi r0, r0, #0\n"
    "    ldrb r2, [r1, #12]\n"
    "    add r2, r2, r7\n"
    "    cmp r0, r2, lsl #14\n"
    "    bgt .Lcol_pair\n"
    "    mov r0, r9\n"
    "    ldr r3, =collideAfterX\n"
    "    mov lr, pc\n"
    "    bx r3\n"
    "    cmp r0, #0\n"
    "    bne .Lcol_reload\n"
    "    b .Lcol_pair\n"
    "    .ltorg\n"
    ".size ring_collideFast, .-ring_collideFast\n"
    ".thumb\n"
    ".text\n"
);

/* IWRAM run address of ring_collideFast (defined by the ring linker script). */
extern void ring_collideFastIwram(const CollisionList* colList, int nrCheckpoints)
    __attribute__((long_call));
#endif

#ifndef MKSC_RING
static void collideActiveActiveFast(const CollisionList* colList, u8* cpoiStartIndices, int nrCheckpoints)
{
    int i, j;
    Actor* actorA;
    int checkpointId;
    int startCpoi, endCpoi;
    int startIdx, endIdx;

    for (i = 0; i < colList->activeCount; i++)
    {
        actorA = colList->activeList[i];
        checkpointId = actorA->checkpointId;
        if (checkpointId == 127)
            continue;
        startCpoi = checkpointId - 2;
        endCpoi = checkpointId + 3;
        if (startCpoi < 0)
            startCpoi += nrCheckpoints;
        if (endCpoi >= nrCheckpoints)
            endCpoi -= nrCheckpoints;
        startIdx = cpoiStartIndices[startCpoi];
        endIdx = cpoiStartIndices[endCpoi];
        if (startIdx <= i)
            startIdx = i + 1;
        if (startIdx < endIdx)
        {
            for (j = startIdx; j < endIdx; j++)
                collide(actorA, colList->activeList[j]);
        }
        else
        {
            for (j = i + 1; j < endIdx; j++)
                collide(actorA, colList->activeList[j]);
            for (j = startIdx; j < colList->activeCount; j++)
                collide(actorA, colList->activeList[j]);
        }
    }
}
#endif

#ifdef MKSC_RING
typedef struct { s32 min, max; } RingXBound;

/* 40-byte zero-waitstate ARM scanner for Battle Mode X-overlap rejection.
 * Precondition: cur < end. Returns first hitting entry or end. */
static const RingXBound* ring_scanXOverlapARM(const RingXBound* cur, const RingXBound* end, s32 minA, s32 maxA)
    __attribute__((section(".ring_irq"), target("arm"), naked, noinline));
static const RingXBound* ring_scanXOverlapARM(const RingXBound* cur, const RingXBound* end, s32 minA, s32 maxA)
{
    asm volatile(
        "push {r4, r5}\n"
        "1:\n"
        "ldmia r0!, {r4, r5}\n"
        "cmp r2, r5\n"
        "cmple r4, r3\n"
        "suble r0, r0, #8\n"
        "ble 2f\n"
        "cmp r0, r1\n"
        "bne 1b\n"
        "2:\n"
        "pop {r4, r5}\n"
        "bx lr\n"
    );
}
#endif

static void collideActiveActive(const CollisionList* colList)
{
#ifdef MKSC_RING
    extern u32 ring_ewramScratch[128];
    RingXBound* aBounds = (RingXBound*)ring_ewramScratch;
    int count = colList->activeCount;
    int i;
    for (i = 0; i < count; i++)
    {
        Actor* a = colList->activeList[i];
        s32 x = a->posX;
        s32 r = (s32)a->sizeX << 14;
        aBounds[i].min = x - r;
        aBounds[i].max = x + r;
    }
    for (i = 0; i < count; i++)
    {
        Actor* actorA = colList->activeList[i];
        s32 minA = aBounds[i].min;
        s32 maxA = aBounds[i].max;
        const RingXBound* cur = &aBounds[i + 1];
        const RingXBound* end = &aBounds[count];
        while (cur < end)
        {
            const RingXBound* hit = ring_scanXOverlapARM(cur, end, minA, maxA);
            int j;
            Actor* actorB;
            if (hit >= end)
                break;
            j = (int)(hit - aBounds);
            actorB = colList->activeList[j];
            if (actorA != actorB && collideAfterX(actorA, actorB))
            {
                int k;
                count = colList->activeCount;
                for (k = i; k < count; k++)
                {
                    Actor* a = colList->activeList[k];
                    s32 x = a->posX;
                    s32 r = (s32)a->sizeX << 14;
                    aBounds[k].min = x - r;
                    aBounds[k].max = x + r;
                }
                minA = aBounds[i].min;
                maxA = aBounds[i].max;
                end = &aBounds[count];
            }
            cur = &aBounds[j + 1];
        }
    }
#else
    int i, j;
    Actor* actorA;
    for (i = 0; i < colList->activeCount; i++)
    {
        actorA = colList->activeList[i];
        for (j = i + 1; j < colList->activeCount; j++)
            collide(actorA, colList->activeList[j]);
    }
#endif
}

#ifndef MKSC_RING
static void collideActivePassiveFast(const CollisionList* colList, u8* cpoiStartIndices, int nrCheckpoints)
{
    int i, j;
    Actor* actorA;
    Actor* actorA2;
    int checkpointId;
    int startCpoi, endCpoi;
    int startIdx, endIdx;
    for (i = 0; i < colList->activeCount; i++)
    {
        actorA = colList->activeList[i];
        checkpointId = actorA->checkpointId;
        if (checkpointId == 127)
            continue;

        startCpoi = checkpointId - 2;
        endCpoi = checkpointId + 3;
        if (startCpoi < 0)
            startCpoi += nrCheckpoints;

        if (endCpoi >= nrCheckpoints)
            endCpoi -= nrCheckpoints;

        startIdx = cpoiStartIndices[startCpoi];
        endIdx = cpoiStartIndices[endCpoi];
        if (startIdx < endIdx)
        {
            for (j = startIdx; j < endIdx; j++)
                collide(actorA, colList->passiveList[j]);
        }
        else
        {
            for (j = 0; j < endIdx; j++)
                collide(actorA, colList->passiveList[j]);

            actorA2 = actorA;
            for (j = startIdx; j < colList->passiveCount; j++)
                collide(actorA2, colList->passiveList[j]);
        }
    }
}
#endif

static void collideActivePassive(const CollisionList* colList)
{
#ifdef MKSC_RING
    extern u32 ring_ewramScratch[128];
    RingXBound* pBounds = (RingXBound*)ring_ewramScratch;
    int pCount = colList->passiveCount;
    int aCount = colList->activeCount;
    int i, j;
    for (j = 0; j < pCount; j++)
    {
        Actor* b = colList->passiveList[j];
        s32 x = b->posX;
        s32 r = (s32)b->sizeX << 14;
        pBounds[j].min = x - r;
        pBounds[j].max = x + r;
    }
    for (i = 0; i < aCount; i++)
    {
        Actor* actorA = colList->activeList[i];
        s32 ax = actorA->posX;
        s32 ar = (s32)actorA->sizeX << 14;
        s32 minA = ax - ar;
        s32 maxA = ax + ar;
        const RingXBound* cur = &pBounds[0];
        const RingXBound* end = &pBounds[pCount];
        while (cur < end)
        {
            const RingXBound* hit = ring_scanXOverlapARM(cur, end, minA, maxA);
            Actor* actorB;
            if (hit >= end)
                break;
            j = (int)(hit - pBounds);
            actorB = colList->passiveList[j];
            if (actorA != actorB && collideAfterX(actorA, actorB))
            {
                int k;
                pCount = colList->passiveCount;
                aCount = colList->activeCount;
                for (k = 0; k < pCount; k++)
                {
                    Actor* b = colList->passiveList[k];
                    s32 x = b->posX;
                    s32 r = (s32)b->sizeX << 14;
                    pBounds[k].min = x - r;
                    pBounds[k].max = x + r;
                }
                ax = actorA->posX;
                ar = (s32)actorA->sizeX << 14;
                minA = ax - ar;
                maxA = ax + ar;
                end = &pBounds[pCount];
            }
            cur = &pBounds[j + 1];
        }
    }
#else
    int i, j;
    Actor* actorA;
    for (i = 0; i < colList->activeCount; i++)
    {
        actorA = colList->activeList[i];
        for (j = 0; j < colList->passiveCount; j++)
            collide(actorA, colList->passiveList[j]);
    }
#endif
}

bool32 col_addActive(CollisionList* colList, Actor* actor)
{
    int count = colList->activeCount;
    if (count == 24)
        return FALSE;
    colList->activeList[count++] = actor;
    colList->activeCount = count;
    return TRUE;
}

bool32 col_addPassive(CollisionList* colList, Actor* actor)
{
    int count = colList->passiveCount;
    if (count == 64)
        return FALSE;
    colList->passiveList[count++] = actor;
    colList->passiveCount = count;
    return TRUE;
}

void col_clearLists(CollisionList* colList)
{
    colList->activeCount = 0;
    colList->passiveCount = 0;
}

void col_collide(CollisionList* colList)
{
    int nrCheckpoints = gSceneState.raceState.nrCheckpoints;
    if (!(gSceneState.raceState.curRaceStateUnknown & RACE_CUR_RACE_STATE_UNKNOWN_MG_MODE))
    {
        sortByCheckpoint(colList->activeList, colList->activeCount, col_sCpoiStartIndicesActive, nrCheckpoints);
#ifdef MKSC_RING
        sortByCheckpointPassive(colList->passiveList, colList->passiveCount, col_sCpoiStartIndicesPassive, nrCheckpoints);
#else
        sortByCheckpoint(colList->passiveList, colList->passiveCount, col_sCpoiStartIndicesPassive, nrCheckpoints);
#endif
#ifdef MKSC_RING
        ring_collideFastIwram(colList, nrCheckpoints);
        if (sGhostWorld)
            ringGhostWorld_collideGhosts(&gSceneState.raceState);
#else
        collideActiveActiveFast(colList, col_sCpoiStartIndicesActive, nrCheckpoints);
        collideActivePassiveFast(colList, col_sCpoiStartIndicesPassive, nrCheckpoints);
#endif
    }
    else
    {
        collideActiveActive(colList);
        collideActivePassive(colList);
    }
}
