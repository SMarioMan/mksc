#include "common.h"
#ifdef MKSC_RING
#include "gba/gba.h"
#include "scene.h"
#include "driver.h"
#include "oam.h"
#include "palette.h"
#include "vcount.h"
#include "map.h"

extern const u16 ring_playerColors[8];
extern bool32 ring_isMapDisplay(void);
extern void vcount_804AF74(void);
extern void race_main(void);
int sub_8032D0C(RaceState* state);

static u16* sMapCourseTiles;
static bool32 sMapCaptureFailed;
static u16 sMapCoursePalette[16] ALIGNED(4);
static u16 sMapDotTiles[8][16] ALIGNED(4);
static bool32 sMapDotsBuilt;
static bool32 sMapVramLoaded;

/* 9th-console 3D Broadcast / Director Mode state (100% local to Console 9+;
 * never mutates lockstep RaceState beyond the render-only camera swap). */
u8 gRingDirector3D;
u8 gRingDirectorTarget;
u8 gRingDirectorAuto;
static u16 sDirectorPrevKeys;
static u16 sDirectorAutoTimer;
static void (*sSaved3dVBlank)(void);
static u32* sSavedSkyTiles;
static u32* sSavedSkyMap;
static bool32 sSkyBackedUp;
static Driver* sSavedPlayerDriver;
static u8 sSavedLocalPlayerId;
static u8 sDirectorSwapped;

/* Build clean 8x8 colored circular dots (black 1px outline, player color fill)
 * without player number text markers, avoiding sprite Z-order clutter. */
static void buildMapDotTiles(void)
{
    static const u8 sDotMask[8] = {
        0x00, /* ........ */
        0x3C, /* ..OOOO.. */
        0x7E, /* .OFFFFO. */
        0x7E, /* .OFFFFO. */
        0x7E, /* .OFFFFO. */
        0x7E, /* .OFFFFO. */
        0x3C, /* ..OOOO.. */
        0x00, /* ........ */
    };
    static const u8 sDotFill[8] = {
        0x00,
        0x00,
        0x3C,
        0x3C,
        0x3C,
        0x3C,
        0x00,
        0x00,
    };
    u32 p, y, x;
    if (sMapDotsBuilt)
        return;
    for (p = 0; p < 8; p++)
    {
        u32 colorIdx = p + 1; /* palette 15 entries 1..8 */
        u32 outlineIdx = 9;   /* palette 15 entry 9 = black */
        for (y = 0; y < 8; y++)
        {
            u32 row = 0;
            for (x = 0; x < 8; x++)
            {
                u32 bit = 1u << (7 - x);
                u32 px = 0;
                if (sDotFill[y] & bit)
                    px = colorIdx;
                else if (sDotMask[y] & bit)
                    px = outlineIdx;
                row |= (px << (x * 4));
            }
            sMapDotTiles[p][y * 2] = (u16)(row & 0xFFFF);
            sMapDotTiles[p][y * 2 + 1] = (u16)(row >> 16);
        }
    }
    sMapDotsBuilt = TRUE;
}

void ring_resetMapGraphics(void)
{
    sMapCourseTiles = 0;
    sMapCaptureFailed = FALSE;
    sSaved3dVBlank = 0;
    sSavedSkyTiles = 0;
    sSavedSkyMap = 0;
    sSkyBackedUp = FALSE;
    sMapVramLoaded = FALSE;
    sDirectorSwapped = 0;
    sDirectorAutoTimer = 0;
    sDirectorPrevKeys = 0;
    gRingDirector3D = 0;
    gRingDirectorTarget = 0;
    gRingDirectorAuto = 0;
}

bool32 ringDirector_is3D(void)
{
    return ring_isMapDisplay() && gRingDirector3D != 0;
}

static void restore3dDisplay(void)
{
    extern void ring_pollUartInVblank(void);
    u32 i;
    REG_IME = 0;
    REG_IF = IRQ_MASK_VCOUNT;
    sMapVramLoaded = FALSE;
    if (sSkyBackedUp)
    {
        if (sSavedSkyTiles)
        {
            for (i = 0; i < 65 * 64; i += 256)
            {
                u32 chunk = (65 * 64 - i) < 256 ? (65 * 64 - i) : 256;
                DmaCopy32(3, (const u8*)sSavedSkyTiles + i, (void*)(0x06004000 + i), chunk);
                ring_pollUartInVblank();
            }
        }
        if (sSavedSkyMap)
        {
            DmaCopy32(3, sSavedSkyMap, (void*)0x0600B000, 256);
            ring_pollUartInVblank();
        }
    }
    vcount_reset();
    vcount_register(0x48, vcount_804AF74);
    if (sSaved3dVBlank)
        scene_setVBlankFunc(sSaved3dVBlank);
    irq_updateMask(IRQ_UPDATE_MODE_OR, IRQ_MASK_VCOUNT);
    REG_IME = 1;
}

static u8 pickNextTarget(RaceState* state, u8 current, s32 dir)
{
    u32 count = state->driverCount;
    u32 tries;
    bool32 isBattle = (state->curRaceStateUnknown & RACE_CUR_RACE_STATE_UNKNOWN_MG_MODE) != 0;
    if (count == 0)
        return 0;
    if (count > 8)
        count = 8;
    for (tries = 0; tries < count; tries++)
    {
        s32 next = (s32)current + dir;
        if (next < 0) next = (s32)count - 1;
        if (next >= (s32)count) next = 0;
        current = (u8)next;
        if (!state->drivers[current])
            continue;
        if (isBattle && state->drivers[current]->field106_0x17d == 0)
            continue;
        return current;
    }
    return current;
}

static u8 pickAutoDirectorTarget(RaceState* state)
{
    u32 i, count = state->driverCount;
    bool32 isBattle = (state->curRaceStateUnknown & RACE_CUR_RACE_STATE_UNKNOWN_MG_MODE) != 0;
    u8 best = gRingDirectorTarget;
    if (count == 0)
        return 0;
    if (count > 8)
        count = 8;
    if (isBattle)
    {
        u32 bestBalloons = 0;
        for (i = 0; i < count; i++)
        {
            Driver* d = state->drivers[i];
            if (d && (u8)d->field106_0x17d > bestBalloons)
            {
                bestBalloons = (u8)d->field106_0x17d;
                best = (u8)i;
            }
        }
        return best;
    }
    else
    {
        u32 bestScore = 0;
        for (i = 0; i < count; i++)
        {
            Driver* d = state->drivers[i];
            u32 score;
            if (!d) continue;
            score = ((u32)((d->field79_0xc6 >> 8) & 0x7F) << 8) | (u32)(d->checkpos32 & 0x7F);
            if (score > bestScore)
            {
                bestScore = score;
                best = (u8)i;
            }
        }
        return best;
    }
}

void ringDirector_pollLocalControls(void)
{
    RaceState* state = &gSceneState.raceState;
    u16 held, trig;
    if (!ring_isMapDisplay() || (void*)gSceneState.sceneMainFunc != (void*)race_main)
        return;
    held = (u16)(~REG_KEYINPUT & 0x3FF);
    trig = (u16)(held & ~sDirectorPrevKeys);
    sDirectorPrevKeys = held;

    if (trig & SELECT_BUTTON)
    {
        gRingDirector3D ^= 1;
        if (gRingDirector3D)
        {
            if (gRingDirectorTarget >= state->driverCount)
                gRingDirectorTarget = 0;
            restore3dDisplay();
        }
    }

    if (!gRingDirector3D)
        return;

    if (trig & L_BUTTON)
    {
        gRingDirectorAuto = 0;
        gRingDirectorTarget = pickNextTarget(state, gRingDirectorTarget, -1);
    }
    else if (trig & R_BUTTON)
    {
        gRingDirectorAuto = 0;
        gRingDirectorTarget = pickNextTarget(state, gRingDirectorTarget, 1);
    }
    else if (trig & A_BUTTON)
    {
        gRingDirectorAuto ^= 1;
        sDirectorAutoTimer = 0;
        if (gRingDirectorAuto)
            gRingDirectorTarget = pickAutoDirectorTarget(state);
    }

    if (gRingDirectorAuto)
    {
        if (++sDirectorAutoTimer >= 180)
        {
            sDirectorAutoTimer = 0;
            gRingDirectorTarget = pickAutoDirectorTarget(state);
        }
    }
}

void ringDirector_beginRender(void)
{
    RaceState* state = &gSceneState.raceState;
    sDirectorSwapped = 0;
    if (!ring_isMapDisplay())
        return;
    ringDirector_pollLocalControls();
    if (!gRingDirector3D || !state->driverCount)
        return;
    if (gRingDirectorTarget >= state->driverCount || !state->drivers[gRingDirectorTarget])
        gRingDirectorTarget = 0;
    if (!state->drivers[gRingDirectorTarget])
        return;
    sSavedPlayerDriver = state->playerDriver;
    sSavedLocalPlayerId = state->localPlayerId;
    state->playerDriver = state->drivers[gRingDirectorTarget];
    state->localPlayerId = gRingDirectorTarget;
    sDirectorSwapped = 1;
}

void ringDirector_endRender(void)
{
    extern void ringTimeTrial_renderHud(void);
    RaceState* state = &gSceneState.raceState;
    ringTimeTrial_renderHud();
    if (!sDirectorSwapped)
        return;
    state->playerDriver = sSavedPlayerDriver;
    state->localPlayerId = sSavedLocalPlayerId;
    sDirectorSwapped = 0;
}

/* Perspective road tiles are a moving cache, rather than a complete course.
 * Preserve the native 64x64 overview before results graphics reuse its VRAM. */
static bool32 cacheCourseOverview(RaceState* state)
{
    const vu16* source = (const vu16*)0x06002000;
    u32 i;
    sMapCourseTiles = frmheap_calloc(&state->frameHeap, 65, 64);
    if (!sMapCourseTiles) return FALSE;
    for (i = 0; i < 1024; i++)
    {
        u32 packed = source[i], a = packed & 15, b = (packed >> 4) & 15;
        u32 c = (packed >> 8) & 15, d = packed >> 12;
        sMapCourseTiles[i * 2] = (a ? 176 + a : 0) | ((b ? 176 + b : 0) << 8);
        sMapCourseTiles[i * 2 + 1] = (c ? 176 + c : 0) | ((d ? 176 + d : 0) << 8);
    }
    /* Native frmheap_calloc clears only part of a reused allocation. The
     * padding tile must stay transparent even on later courses. */
    for (i = 2048; i < 2080; i++) sMapCourseTiles[i] = 0;
    CpuCopy16(pltt_getBuffer(0) + 176, sMapCoursePalette, sizeof(sMapCoursePalette));
    return TRUE;
}

static u32 reverseNibbles(u32 w)
{
    u32 r = 0, i;
    for (i = 0; i < 8; i++)
        r = (r << 4) | ((w >> (i * 4)) & 0xF);
    return r;
}

static void mirrorMapOverviewTiles(void)
{
    vu32* base = (vu32*)0x06002000;
    u32 ty, tx, row;
    for (ty = 0; ty < 8; ty++)
    {
        for (tx = 0; tx < 4; tx++)
        {
            vu32* left = base + (ty * 8 + tx) * 8;
            vu32* right = base + (ty * 8 + (7 - tx)) * 8;
            for (row = 0; row < 8; row++)
            {
                u32 w0 = left[row];
                u32 w1 = right[row];
                left[row] = reverseNibbles(w1);
                right[row] = reverseNibbles(w0);
            }
        }
    }
}

/* Called immediately after the stock HUD loader decompresses this course's
 * overview. A prior course's HUD cells survive heap resets, so they cannot
 * serve as evidence that the next overview has reached VRAM. */
void ring_captureMapOverview(void)
{
    extern u8 gRingMirrorMode;
    if (ring_isMapDisplay())
    {
        if (!sMapCourseTiles && !cacheCourseOverview(&gSceneState.raceState))
            sMapCaptureFailed = TRUE;
    }
    if (gRingMirrorMode)
        mirrorMapOverviewTiles();
}

/* Display the complete native course overview with one north-up affine
 * transform. A 114/256 source step enlarges 64 pixels to almost 144 pixels. */
static void mapDisplayVblank(void)
{
    vu8* map = (vu8*)0x0600B000;
    u32 i;
    if (!sMapCourseTiles) return;
    DmaStop(0);
    REG_DISPSTAT_STRUCT->vcountIrq = FALSE;
    REG_IF = IRQ_MASK_VCOUNT;
    REG_BG2CNT = 0x1687;
    {
        extern u8 gRingMirrorMode;
        if (gRingMirrorMode)
        {
            REG_BG2PA = (u16)(s16)-114;
            REG_BG2X = (64 << 8) + (48 * 114);
        }
        else
        {
            REG_BG2PA = 114;
            REG_BG2X = -(48 * 114);
        }
    }
    REG_BG2PB = 0;
    REG_BG2PC = 0;
    REG_BG2PD = 114;
    REG_BG2Y = -(8 * 114);
    REG_BLDCNT = 0;
    REG_WININ = REG_WINOUT = 0x3F3F;
    REG_DISPCNT = 0x1441;
    if (!sMapVramLoaded)
    {
        extern void ring_pollUartInVblank(void);
        for (i = 0; i < 65 * 64; i += 256)
        {
            u32 chunk = (65 * 64 - i) < 256 ? (65 * 64 - i) : 256;
            DmaCopy32(3, (const u8*)sMapCourseTiles + i, (void*)(0x06004000 + i), chunk);
            ring_pollUartInVblank();
        }
        /* Native result rows reuse this palette as well as the overview tiles. */
        DmaCopy16(3, sMapCoursePalette, (void*)0x05000160, sizeof(sMapCoursePalette));
        /* VRAM byte writes duplicate onto both lanes, so construct paired
         * affine map entries and write halfwords. Tile 64 is transparent. */
        for (i = 0; i < 256; i += 2)
        {
            u32 row = i / 16, column = i & 15;
            u32 tile = row < 8 && column < 8 ? row * 8 + column : 64;
            u32 next = row < 8 && column + 1 < 8 ? row * 8 + column + 1 : 64;
            *(vu16*)(map + i) = tile | (next << 8);
        }
        ring_pollUartInVblank();
        *(vu16*)PLTT = 0;
        /* Upload clean 8x8 colored player dots (pre-built outside VBlank IRQ). */
        DmaCopy32(3, sMapDotTiles, (void*)(OBJ_VRAM0 + 0x7C00), sizeof(sMapDotTiles));
        ring_pollUartInVblank();
        sMapVramLoaded = TRUE;
    }
}

bool32 ring_prepareMapGraphics(void)
{
    extern void ring_pollUartInVblank(void);
    RaceState* state = &gSceneState.raceState;
    u16* palette = pltt_getBuffer(1);
    u32 i, minimapShift;
    if (!state->trackData || !state->driverCount) return TRUE;
    if (sMapCaptureFailed) return FALSE;
    if (!sMapCourseTiles) return TRUE;
    buildMapDotTiles();
    if (gSceneState.vBlankFunc && gSceneState.vBlankFunc != mapDisplayVblank)
        sSaved3dVBlank = gSceneState.vBlankFunc;
    if (!sSkyBackedUp)
    {
        sSavedSkyTiles = frmheap_calloc(&state->frameHeap, 65, 64);
        sSavedSkyMap = frmheap_calloc(&state->frameHeap, 1, 256);
        if (sSavedSkyTiles)
        {
            for (i = 0; i < 65 * 64; i += 256)
            {
                u32 chunk = (65 * 64 - i) < 256 ? (65 * 64 - i) : 256;
                DmaCopy32(3, (const u8*)0x06004000 + i, (u8*)sSavedSkyTiles + i, chunk);
                ring_pollUartInVblank();
            }
        }
        if (sSavedSkyMap)
        {
            DmaCopy32(3, (const void*)0x0600B000, sSavedSkyMap, 256);
            ring_pollUartInVblank();
        }
        sSkyBackedUp = TRUE;
    }
    /* Retire the perspective callback before resetting its list. Merely
     * clearing DISPSTAT leaves a pending VCOUNT IRQ able to call a null
     * list entry after VBlank. Keep the library's interrupt mask in sync. */
    REG_IME = 0;
    REG_IF = IRQ_MASK_VCOUNT;
    vcount_reset();
    irq_updateMask(IRQ_UPDATE_MODE_AND, ~IRQ_MASK_VCOUNT);
    minimapShift = 19 + sub_8032D0C(state);
    oam_update();
    oam_reset();
    for (i = 0; i < state->driverCount; i++)
    {
        extern u8 gRingMirrorMode;
        extern u8 gRingMinimapColors;
        Driver* driver = state->drivers[i];
        u16 cell[4];
        Vec2s16 position;
        if (!driver) continue;
        position.x = 48 + Div(driver->actor.posX >> (minimapShift - 8), 114) - 4;
        if (gRingMirrorMode)
            position.x = 240 - 8 - position.x;
        position.y = 8 + Div(driver->actor.posY >> (minimapShift - 8), 114) - 4;
        cell[0] = 1;
        cell[1] = 0;
        cell[2] = 0x0000; /* 8x8 dot only, no player number text */
        cell[3] = 0xF3E0 + i;
        oam_renderCellData(cell, &position, 0, 0, 0, 0);
        if (gRingMinimapColors)
            palette[15 * 16 + i + 1] = ring_playerColors[i];
        else
            palette[15 * 16 + i + 1] = (driver->statusFlag & DRIVER_STATUS_AI_CONTROLLED) ? 0x03FFu : 0x7FFFu;
    }
    palette[15 * 16 + 9] = 0;
    pltt_setDirtyFlag(TRUE);
    oam_update();
    scene_setVBlankFunc(mapDisplayVblank);
    return TRUE;
}
#endif
