#include "common.h"
#ifdef MKSC_RING
#include "gba/gba.h"
#include "gba/m4a_internal.h"
#include "scene.h"
#include "driver.h"
#include "sio2.h"
#include "oam.h"
#include "palette.h"
#include "ringLink.h"
#include "ringSettings.h"
#include "ringTimeTrial.h"

extern u16 gKeyBuf[8];
extern u16 gKeyTriggerBuf[8];
extern void m4aMPlayAllStop(void);
extern void oam_renderCellData(const u16* cellData, Vec2s16* position, int scaleX, int scaleY, int rotation, struc_6* a6);

/* Session best per-lap frame times for the active Time Trial track */
static u16 sBestLapFrames[3];
static u32 sLapStartFrame;
static u8 sPrevLap;
static u8 sActiveTrack;
static u8 sTrackValid;
static u8 sDebounce;
static u8 sHudDirty;

s32 gRingTtLastDelta;
u16 gRingTtDeltaTimer;
u32 gRingTtQuickRestartCount;
u32 gRingTtHudRenderedCount;

/* Compact 5x7 glyphs for 0-9, +, -, . (indices 0..12) */
static const u8 sTtGlyphs[13][7] = {
    {0x0E,0x11,0x13,0x15,0x19,0x11,0x0E}, /* 0 */
    {0x04,0x0C,0x04,0x04,0x04,0x04,0x0E}, /* 1 */
    {0x0E,0x11,0x01,0x06,0x08,0x10,0x1F}, /* 2 */
    {0x1F,0x02,0x04,0x02,0x01,0x11,0x0E}, /* 3 */
    {0x02,0x06,0x0A,0x12,0x1F,0x02,0x02}, /* 4 */
    {0x1F,0x10,0x1E,0x01,0x01,0x11,0x0E}, /* 5 */
    {0x06,0x08,0x10,0x1E,0x11,0x11,0x0E}, /* 6 */
    {0x1F,0x01,0x02,0x04,0x08,0x08,0x08}, /* 7 */
    {0x0E,0x11,0x11,0x0E,0x11,0x11,0x0E}, /* 8 */
    {0x0E,0x11,0x11,0x0F,0x01,0x02,0x0C}, /* 9 */
    {0x00,0x04,0x04,0x1F,0x04,0x04,0x00}, /* + */
    {0x00,0x00,0x00,0x1F,0x00,0x00,0x00}, /* - */
    {0x00,0x00,0x00,0x00,0x00,0x0C,0x0C}, /* . */
};

static int ttGlyphIdx(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c == '+') return 10;
    if (c == '-') return 11;
    if (c == '.') return 12;
    return -1;
}

static void uploadSplitHudSprite(s32 deltaFrames)
{
    extern u32 ring_ewramScratch[128];
    u16* tiles = (u16*)ring_ewramScratch;
    char text[8];
    s32 absFrames = deltaFrames < 0 ? -deltaFrames : deltaFrames;
    u32 cs;
    u32 sec = 0, sec10 = 0, frac10 = 0, len = 0, i;
    u16 fillIdx;
    u16* objPltt;

    if (absFrames > 6000) absFrames = 6000;
    /* 100/60 = 1.66667 ~= 6827 / 4096 */
    cs = (((u32)absFrames * 6827u) + 2048u) >> 12;
    if (cs > 9999u) cs = 9999u;
    while (cs >= 100u) { cs -= 100u; sec++; }
    while (sec >= 10u) { sec -= 10u; sec10++; }
    while (cs >= 10u) { cs -= 10u; frac10++; }

    if (deltaFrames < 0)
        text[len++] = '-';
    else if (deltaFrames > 0)
        text[len++] = '+';
    if (sec10 > 0u)
        text[len++] = (char)('0' + sec10);
    text[len++] = (char)('0' + sec);
    text[len++] = '.';
    text[len++] = (char)('0' + frac10);
    text[len++] = (char)('0' + cs);
    text[len] = 0;

    fillIdx = (deltaFrames < 0) ? 2u : (deltaFrames > 0 ? 3u : 4u);

    for (i = 0; i < 256; i++) tiles[i] = 0;

    /* 1px black outline (color index 1) + interior fill across 64x16 (2x 32x16 cells) */
    for (i = 0; i < len; i++)
    {
        int g = ttGlyphIdx(text[i]);
        int bx = 4 + (int)i * 7;
        int by = 4;
        int row, col;
        if (g < 0) continue;
        for (row = 0; row < 7; row++)
        {
            for (col = 0; col < 5; col++)
            {
                if (sTtGlyphs[g][row] & (0x10 >> col))
                {
                    int dy, dx;
                    for (dy = -1; dy <= 1; dy++)
                    {
                        for (dx = -1; dx <= 1; dx++)
                        {
                            int x = bx + col + dx;
                            int y = by + row + dy;
                            int off;
                            if (x < 0 || x >= 64 || y < 0 || y >= 16) continue;
                            off = (x / 32) * 128 + (y / 8) * 64 + ((x % 32) / 8) * 16 + (y % 8) * 2 + (x % 8) / 4;
                            tiles[off] = (u16)((tiles[off] & ~(15u << ((x % 4) * 4))) | (1u << ((x % 4) * 4)));
                        }
                    }
                }
            }
        }
    }
    for (i = 0; i < len; i++)
    {
        int g = ttGlyphIdx(text[i]);
        int bx = 4 + (int)i * 7;
        int by = 4;
        int row, col;
        if (g < 0) continue;
        for (row = 0; row < 7; row++)
        {
            for (col = 0; col < 5; col++)
            {
                if (sTtGlyphs[g][row] & (0x10 >> col))
                {
                    int x = bx + col;
                    int y = by + row;
                    int off = (x / 32) * 128 + (y / 8) * 64 + ((x % 32) / 8) * 16 + (y % 8) * 2 + (x % 8) / 4;
                    tiles[off] = (u16)((tiles[off] & ~(15u << ((x % 4) * 4))) | (fillIdx << ((x % 4) * 4)));
                }
            }
        }
    }

    /* Use unused driver slot 6 (tiles 0x380..0x38F, OBJ_VRAM0 + 0x7000) so we
     * never collide with Player 1 (0x200..0x23F), Ghost (0x240..0x27F), or the
     * 64x64 affine speedometer needle (0x3C0..0x3FF). */
    CpuCopy16(tiles, (void*)(OBJ_VRAM0 + 0x7000), 256 * sizeof(u16));

    /* Use OBJ palette 15 (Player 8 slot, unused in 1P Time Trial; palette 8 is Player 1's kart). */
    objPltt = pltt_getBuffer(PLTT_BUFFER_OBJ);
    objPltt[15 * 16 + 1] = 0x0000; /* black outline */
    objPltt[15 * 16 + 2] = 0x1FE0; /* bright green (- faster) */
    objPltt[15 * 16 + 3] = 0x10BF; /* bright red (+ slower) */
    objPltt[15 * 16 + 4] = 0x7FFF; /* white (0.00 even) */
    pltt_setDirtyFlag(TRUE);
}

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

static void seedGhostLapSplits(u8 track)
{
    const u8* ghost = (const u8*)0x02020400;
    u16 totalFrames = (u16)(ghost[0x0A] | ((u16)ghost[0x0B] << 8));
    if (totalFrames != 0 && ghost[0x11] == track)
    {
        u16 avgLap = (u16)(((u32)totalFrames * 21845u) >> 16);
        if (sBestLapFrames[0] == 0) sBestLapFrames[0] = avgLap;
        if (sBestLapFrames[1] == 0) sBestLapFrames[1] = avgLap;
        if (sBestLapFrames[2] == 0) sBestLapFrames[2] = (u16)(totalFrames - avgLap * 2u);
    }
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
        seedGhostLapSplits(track);
        sLapStartFrame = 0;
        sPrevLap = 0;
        gRingTtDeltaTimer = 0;
        gRingTtLastDelta = 0;
        sHudDirty = 0;
    }

    if (sDebounce > 0)
        sDebounce--;

    /* 1. Instant Quick-Restart shortcut: L + R + SELECT */
    if (ringSettings_ttQuickReset() && sDebounce == 0 && !(state->raceOptions & 0x40))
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
        /* MKSC biases driver->lap by 128 (127=grid, 128=Lap 1, 129=Lap 2, 130=Lap 3, 131=Finish). */
        lap = (driver->lap >= 128) ? (u8)(driver->lap - 128) : 0;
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
            sHudDirty = 1;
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

void ringTimeTrial_renderHud(void)
{
    static const u16 splitCells[] = {
        2,
        0x40F8, 0x81E0, 0xF380, /* left 32x16, palette 15, tile 0x380 */
        0x40F8, 0x8000, 0xF388  /* right 32x16, palette 15, tile 0x388 */
    };
    Vec2s16 pos;
    if (!gRingTtDeltaTimer || !ringSettings_ttLapDeltas())
        return;
    if (!isSinglePlayerTimeTrial(&gSceneState.raceState))
        return;
    if (sHudDirty)
    {
        uploadSplitHudSprite(gRingTtLastDelta);
        sHudDirty = 0;
    }
    pos.x = 64;
    pos.y = 27;
    oam_renderCellData(splitCells, &pos, 0, 0, 0, 0);
    gRingTtHudRenderedCount++;
}
#endif
