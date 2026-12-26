#include "common.h"
#ifdef MKSC_RING
#include "ringSinglePak.h"
#include "ringSettings.h"

#ifdef MKSC_RING_SINGLEPAK_BOOT
/* Embedded Resident Ring Bootloader built from tools/ring/bootloader/ */
extern const u8 ring_bootloader_bin[];
extern const u8 ring_bootloader_bin_end[];
#endif

/* Embedded Single-Pak mbChild EWRAM patch payloads (tools/ring/singlepak_child/) */
extern const u8 ring_singlePakChildPatch_bin[];
extern const u8 ring_singlePakChildPatch_bin_end[];
extern const u8 ring_singlePakChildStats_bin[];
extern const u8 ring_singlePakChildStats_bin_end[];

/* Stock ROM symbols used by the Single-Pak handoff table & dynamic char bundle */
extern const void* const gTrackDefTable[];
extern const u8 courseData_bin[];
extern const u8 characterTiles_bin[];
extern const u16 characterPalettes_bin[];
extern const u32 _080EBF58[8];
extern const s16 _080EBF78[8][16];
extern const s16 _080EC078[8][6];
extern const u16 _080EC0D8[8][16];
extern const u32 _080EC6DC[8];
extern u32 sub_80324B4(u32 courseId, void* dst);
extern u32 sub_8032B94(u32 courseId, void* dst);
extern int track_getRetroTrack(int index);

u8 gSinglePakCup;
u8 gSinglePakRoster;
#ifdef MKSC_RING_SINGLEPAK_BOOT
u8 gRingMbBootedCount;
#endif

/* 5 SNES Cups x 4 courses = all 20 SNES race tracks (courseData_bin indices 0..19). */
static const u8 sCupCourses[RING_SINGLEPAK_CUP_COUNT][4] = {
    {  0,  1,  2,  3 }, /* SNES Mushroom Cup */
    {  4,  5,  6,  7 }, /* SNES Flower Cup */
    {  8,  9, 10, 11 }, /* SNES Lightning Cup */
    { 12, 13, 14, 15 }, /* SNES Star Cup */
    { 16, 17, 18, 19 }, /* SNES Special Cup */
};

static const char* const sCupNames[RING_SINGLEPAK_CUP_COUNT] = {
    "MUSHROOM CUP ",
    "FLOWER CUP   ",
    "LIGHTNING CUP",
    "STAR CUP     ",
    "SPECIAL CUP  ",
};

/* 3 presets of 4 distinct characters (characterTiles.bin / characterPalettes.bin IDs:
 * 0=Mario, 1=Luigi, 2=Bowser, 3=Toad, 4=DK, 5=Peach, 6=Wario, 7=Yoshi). */
static const u8 sRosterChars[RING_SINGLEPAK_ROSTER_COUNT][4] = {
    { 0, 1, 5, 7 }, /* Classic: Mario, Luigi, Peach, Yoshi */
    { 2, 4, 6, 3 }, /* Heavy/Mix: Bowser, DK, Wario, Toad */
    { 7, 7, 7, 7 }, /* Stock: 4 Yoshis */
};

/* 8 x 512-byte mipmap 1 (32x32, 6 angles) + mipmap 2 (16x16, 6 angles) offsets
 * inside each character's 0x16000-byte bank in data/characterTiles.bin. */
static const u32 sCharSliceOffsets[8] = {
    0x11000u, 0x11800u, 0x12200u, 0x13400u,
    0x13C00u, 0x14000u, 0x14200u, 0x14400u,
};

typedef struct {
    u32 baseSpeed;    /* +0:  _080EBF58[ch] */
    s16 accel[16];    /* +4:  _080EBF78[ch] */
    s16 surface[6];   /* +36: _080EC078[ch] */
    u16 handling[16]; /* +48: _080EC0D8[ch] */
    u32 weight;       /* +80: _080EC6DC[ch] */
} SinglePakCharStats;

extern const u8* const ring_singlePakRosterSheets[3];
extern void m4aSongNumStart(u16 songNum);

static void fillCharStats(SinglePakCharStats* dst, u32 ch)
{
    ch &= 7u;
    dst->baseSpeed = _080EBF58[ch];
    CpuCopy16(_080EBF78[ch], dst->accel, sizeof(dst->accel));
    CpuCopy16(_080EC078[ch], dst->surface, sizeof(dst->surface));
    CpuCopy16(_080EC0D8[ch], dst->handling, sizeof(dst->handling));
    dst->weight = _080EC6DC[ch];
}

/* Copy all 4 selected characters' 4 KiB (32x32 + 16x16) slices into dstBase. */
static void copyCharsTo(const u8* chars, void* dstBase)
{
    u32 p, k;
    for (p = 0; p < 4u; p++)
    {
        const u8* charBase = characterTiles_bin + (chars[p] & 7u) * 0x16000u;
        u8* dstSlice = (u8*)dstBase + p * 0x1000u;
        for (k = 0; k < 8u; k++)
            CpuCopy16(charBase + sCharSliceOffsets[k], dstSlice + k * 512u, 512u);
    }
}

/* Map ROM TrackDef.paletteAnimation (+0x0C) into mbChild's supported splash and
 * palette-animation IDs: 0x21 (water), 0x23 (Bowser Castle lava), 0x20 (none).
 * Note: mbChild shares one bundled music track (mbDef[6]=8); mbDef[3] is paletteAnimation. */
static u32 mapMbPalAnim(u32 romPalAnim)
{
    if (romPalAnim == 0x21u || romPalAnim == 0x2Au || romPalAnim == 0x2Cu)
        return 0x21u; /* Donut Plains / Koopa Beach / Vanilla Lake water splash */
    if (romPalAnim == 0x23u)
        return 0x23u; /* Bowser Castle 1/2/3 lava splash & lava palette animation */
    return 0x20u;     /* Mario Circuit / Choco Island / Ghost Valley / Rainbow Road */
}

/* Called on Host (P1) in State 32 (0x02004322, replacing LZ77UnCompVram) right
 * before race launch to restore P1's 16 KiB OBJ VRAM atlas at 0x06014000.
 * Reads the final deduplicated characters stored at 0x02000558 (MB_PICKER->selected). */
static void ringSinglePak_restoreHostKartVram(void)
{
    copyCharsTo((const u8*)0x02000558u, (void*)0x06014000u);
}

/* Host ROM callback invoked via *(fn*)0x02037854 once all players lock in their
 * distinct characters on the in-session picker. Builds the 17,088-byte Phase 0
 * bundle at 0x02037900..0x0203BBB3 (fits in one 0x4400-byte Multi-16 bulk phase):
 *   0x02037900..0x0203B8FF (16 KiB): 4 x 4 KiB uncompressed 32x32+16x16 slices
 *   0x0203B900..0x0203B97F (128B):   4 x 32-byte authentic character palettes
 *   0x0203B980..0x0203BACF (336B):   4 x 84-byte authentic character stat blocks
 *   0x0203BAD0..0x0203BAD3 (4B):     final deduplicated selectedChars[4]
 *   0x0203BAD4..0x0203BBB3 (224B):   4 x 56-byte mbTrackDef[32..35] with active cup
 *                                    bgBehavior, paletteAnimation, and surface material */
static void ringSinglePak_buildCharBundle(const u8* selectedChars, u32 playerCount)
{
    u8* dstSel = (u8*)0x02000558u;
    const u8* courses = ringSinglePak_getCupCourses(gSinglePakCup);
    u32* dstTrackDefs = (u32*)0x0203BAD4u;
    u32 usedMask = 0;
    u32 p;

    if (playerCount > 4u) playerCount = 4u;

    /* Enforce uniqueness for Mario..Toad (0..6); Yoshi (7) may be picked by any/all players */
    for (p = 0; p < 4u; p++)
    {
        u32 ch = (p < playerCount) ? (selectedChars[p] & 7u) : 7u;
        if (ch < 7u)
        {
            if (usedMask & (1u << ch))
            {
                for (ch = 0; ch < 7u; ch++)
                {
                    if (!(usedMask & (1u << ch))) break;
                }
            }
            usedMask |= 1u << ch;
        }
        dstSel[p] = (u8)ch;
    }

    copyCharsTo(dstSel, (void*)0x02037900u);
    for (p = 0; p < 4u; p++)
    {
        u32 ch = dstSel[p];
        const void* palSrc = (ch == 7u)
            ? (const void*)(0x0202A0ECu + p * 32u)
            : (const void*)(characterPalettes_bin + ch * 256u);
        CpuCopy16(palSrc, (u16*)0x0203B900u + p * 16u, 32u);
        fillCharStats((SinglePakCharStats*)0x0203B980u + p, ch);
        ((u8*)0x0203BAD0u)[p] = (u8)ch;
    }

    /* Copy mbChild's 4 local TrackDef templates (preserving mbChild EWRAM pointers)
     * and update bgBehavior (+8), paletteAnimation (+12), and surface material (+16)
     * from the active SNES cup's ROM TrackDefs so all 4 consoles share exact physics. */
    CpuCopy16((const void*)0x0202B914u, dstTrackDefs, 4u * 56u);
    for (p = 0; p < 4u; p++)
    {
        int trackIdx = track_getRetroTrack((int)courses[p]);
        const u32* romDef = (const u32*)gTrackDefTable[trackIdx];
        u32* mbDef = dstTrackDefs + p * 14u;
        mbDef[2] = romDef[2];
        mbDef[3] = mapMbPalAnim(romDef[3]);
        mbDef[4] = romDef[4];
    }
}

static void patchThumbBl(u32 siteAddr, u32 targetAddr)
{
    s32 rel = (s32)(targetAddr & ~1u) - (s32)(siteAddr + 4u);
    u16 hi = (u16)(0xF000u | (((u32)rel >> 12) & 0x7FFu));
    u16 lo = (u16)(0xF800u | (((u32)rel >> 1) & 0x7FFu));
    ((vu16*)siteAddr)[0] = hi;
    ((vu16*)siteAddr)[1] = lo;
}

const u8* ringSinglePak_getCupCourses(u32 cup)
{
    if (cup >= RING_SINGLEPAK_CUP_COUNT) cup = 0;
    return sCupCourses[cup];
}

const u8* ringSinglePak_getRosterChars(u32 roster)
{
    if (roster >= RING_SINGLEPAK_ROSTER_COUNT) roster = 0;
    return sRosterChars[roster];
}

/* Map mbChild's 4 Mushroom Cup trackDef indices (32..35) onto the active SNES cup
 * (trackDef indices 32..51 -> all 20 SNES courses). */
static u32 mapTrackIdx(u32 stockTrackIdx)
{
    if (stockTrackIdx >= 32u && stockTrackIdx < 36u && gSinglePakCup < RING_SINGLEPAK_CUP_COUNT)
        return (u32)track_getRetroTrack((int)sCupCourses[gSinglePakCup][stockTrackIdx - 32u]);
    return stockTrackIdx;
}

u32 ringSinglePak_loadCourse(u32 stockTrackIdx, void* dst)
{
    u32 trackIdx = mapTrackIdx(stockTrackIdx);
    u32 totalSize = sub_80324B4(trackIdx, dst);
    u8* out = (u8*)dst;
    s8 shared = (s8)out[0x30];

    /* 12 of the 20 SNES courses share tilesets with a parent track (header[0x30] != 0).
     * mbChild's shared-tileset branch (0x0200B0CC) reads hardcoded stock ROM 0x08258000
     * (open bus on cartless clients, wrong offset on host), corrupting VRAM on load.
     * Inline the parent's compressed tileset at the 4-byte-aligned tail of courseBuf
     * (max 17,312B <= 21,500B budget) and clear header[0x30] so every console loads
     * directly from EWRAM with zero ROM reads. */
    if (shared != 0)
    {
        int parentTrackIdx = (int)trackIdx + (int)shared;
        const u32* parentDef = (const u32*)gTrackDefTable[parentTrackIdx];
        u32 parentOff = ringSettings_getCourseOffset(parentDef[0]);
        const u8* parentRec = courseData_bin + parentOff;
        u32 pTilesOff = *(const u32*)(parentRec + 0x80);
        u32 pTilesEnd = *(const u32*)(parentRec + 0x84);
        u32 tilesSize = pTilesEnd - pTilesOff;
        u32 tailOff = (totalSize + 3u) & ~3u;

        if (tilesSize > 0u && tailOff + tilesSize <= 0x53FCu)
        {
            CpuCopy16(parentRec + pTilesOff, out + tailOff, (tilesSize + 1u) & ~1u);
            *(u32*)(out + 0x80) = tailOff;
            out[0x30] = 0;
            out[0x01] = parentRec[0x01];
            /* Bit 0 selects split vs single LZ77 tileset (parent); preserve bit 1 (tilemap). */
            out[0x03] = (u8)((out[0x03] & ~1u) | (parentRec[0x03] & 1u));
            totalSize = tailOff + tilesSize;
        }
    }

    return totalSize;
}

u32 ringSinglePak_loadSky(u32 stockTrackIdx, void* dst)
{
    return sub_8032B94(mapTrackIdx(stockTrackIdx), dst);
}

/* Draw 8x16 text on mbChild's "CHOOSE A TRACK" BG0 map (0x06001000) using the
 * native blue-outlined ASCII font already loaded at 0x06008000 (palette 15). */
static void drawCourseSelectText(u32 col, u32 row, const char* s)
{
    vu16* map = (vu16*)0x06001000u;
    while (*s)
    {
        u8 ch = (u8)*s++;
        u16 top = 0, bot = 0;
        if (ch >= 'A' && ch <= 'Z')
        {
            top = (u16)(0xF000u | ch);
            bot = (u16)(0xF000u | (ch + 0x20u));
        }
        else if (ch == ':')
        {
            top = 0xF01Au;
            bot = 0xF03Au;
        }
        map[row * 32u + col] = top;
        map[(row + 1u) * 32u + col] = bot;
        col++;
    }
}

/* Host ROM callback invoked every frame of mbChild State 24 ("CHOOSE A TRACK")
 * via *(fn*)0x02037850. Allows P1 to switch across all 5 SNES Cups live with
 * L/R or LEFT/RIGHT before every race, immediately refreshing all 4 course
 * banners, the highlighted minimap, and the on-screen cup indicator.
 * Returns r6 + 0x4B4 for mbChild's State 24 tail branch. */
static u16 sCourseSelectPrevKeys;

static u8* ringSinglePak_onCourseSelectTick(u8* r6)
{
    u16 keys = (u16)((~REG_KEYINPUT) & 0x03FFu);
    u16 trig = (u16)(keys & ~sCourseSelectPrevKeys);
    bool32 changed = FALSE;
    u32 cup = gSinglePakCup < RING_SINGLEPAK_CUP_COUNT ? gSinglePakCup : 0u;

    sCourseSelectPrevKeys = keys;

    if (trig & (R_BUTTON | DPAD_RIGHT))
    {
        cup = (cup + 1u < RING_SINGLEPAK_CUP_COUNT) ? cup + 1u : 0u;
        changed = TRUE;
    }
    else if (trig & (L_BUTTON | DPAD_LEFT))
    {
        cup = cup ? cup - 1u : (RING_SINGLEPAK_CUP_COUNT - 1u);
        changed = TRUE;
    }

    if (changed)
    {
        u32* previewPtrs = (u32*)0x0203788Cu;
        u32* overviewPtrs = (u32*)0x0203787Cu;
        u32 curSlot = *(const u32*)(r6 + 0x4A0) & 3u;
        u32 i;

        gSinglePakCup = (u8)cup;
        ringSinglePak_populateHandoff();
        for (i = 0; i < 4u; i++)
            LZ77UnCompVram((const void*)previewPtrs[i], (void*)(0x0600D000u + i * 0x400u));
        LZ77UnCompVram((const void*)overviewPtrs[curSlot], (void*)0x0600E000u);
        ((void (*)(u32))0x0201FFBDu)(50u); /* mbChild cursor SFX */
    }

    drawCourseSelectText(1u, 16u, sCupNames[cup]);
    drawCourseSelectText(1u, 18u, "L R:CHANGE   ");
    return r6 + 0x4B4;
}

void ringSinglePak_populateHandoff(void)
{
    u32* previewPtrs = (u32*)0x0203788C;
    u32* overviewPtrs = (u32*)0x0203787C;
    const u8* courses = ringSinglePak_getCupCourses(gSinglePakCup);
    u32 i;

    for (i = 0; i < 4; i++)
    {
        u32 cid = courses[i];
        int trackIdx = track_getRetroTrack((int)cid);
        const u32* trackDef = (const u32*)gTrackDefTable[trackIdx];
        u32 recOff = ringSettings_getCourseOffset(cid);
        const u8* rec = courseData_bin + recOff;
        u32 overviewOff = *(const u32*)(rec + 0xC4);

        previewPtrs[i] = trackDef[0x30 / 4];
        overviewPtrs[i] = (u32)(rec + overviewOff);
    }

    /* Hook course/sky ROM loaders, live cup switcher, and dynamic char bundle builder */
    *(u32*)0x02037850 = (u32)&ringSinglePak_onCourseSelectTick;
    *(u32*)0x02037854 = (u32)&ringSinglePak_buildCharBundle;
    *(u32*)0x020378A0 = (u32)&ringSinglePak_loadCourse;
    *(u32*)0x0203789C = (u32)&ringSinglePak_loadSky;

    *(u32*)0x0203786C = (u32)&ringSinglePak_restoreHostKartVram;
    *(u32*)0x02037870 = 0x0202A0ECu;
}

void ringSinglePak_copyRosterToStreamBuf(void)
{
    u32 rosterIdx = gSinglePakRoster < RING_SINGLEPAK_ROSTER_COUNT ? gSinglePakRoster : 0;
    CpuSet(ring_singlePakRosterSheets[rosterIdx], (void*)0x02037900, 0x1000);
}

void ringSinglePak_patchChildEwram(void)
{
    u32 patchSize = (u32)(ring_singlePakChildPatch_bin_end - ring_singlePakChildPatch_bin);
    u32 statsSize = (u32)(ring_singlePakChildStats_bin_end - ring_singlePakChildStats_bin);
    const u32* hdr;

    /* 1. Widen skyBuf (0x02037900..0x0203ABFF = 13,056B > max 12,440B sky) and
     *    shift courseBuf (0x0203AC00..0x0203FFFB = 21,500B > max 12,804B course)
     *    in the EWRAM copy of mbChild.bin at 0x02002000. */
    if (*(vu32*)0x020045B8 == 0x0203A100)
        *(vu32*)0x020045B8 = 0x0203AC00;
    if (*(vu32*)0x0200B2D4 == 0x0203A100)
        *(vu32*)0x0200B2D4 = 0x0203AC00;

    /* 2. Preserve mbChild.bin's stock 4 Yoshi palettes at 0x0202A0EC so the
     *    loading-bar Yoshi sprite on the Picker/Loading screen (0x02004690)
     *    always renders cleanly in Green/Red/Blue/Yellow Yoshi colors.
     *    Point in-race kart palette lookup (0x02010F64: 0x0202A0F2) to our
     *    per-race 4-character palette table at 0x02000380 (+6 = 0x02000386),
     *    populated in Phase 0 alongside MB_CHAR_STATS (0x02000400). */
    if (*(vu32*)0x02010F64 == 0x0202A0F2u)
        *(vu32*)0x02010F64 = 0x02000386u;
    *(u32*)0x02037870 = 0x0202A0ECu;

    /* 3. True 4-character silhouettes in 16 KiB OBJ VRAM (0x06014000..0x06017FFF):
     *    - Use mipmap 1 (32x32, 6 angles = 96 tiles) for close/mid karts and
     *      mipmap 2 (16x16, 6 angles = 24 tiles) for far karts -> 120 <= 128 tiles
     *      per character, so all 4 players get distinct authentic silhouettes!
     *    - Patch 0x0201438E..0x0201439C so Player i (0..3) indexes
     *      tile = 0x200 + i * 0x80 + tileOffset with palette = 8 + i.
     *    - Patch 0x02003290..0x020032A0 so mbChild copies 4 x 32-byte palettes
     *      (stride 32B) from *(u32*)0x02037870 into OBJ_PLTT 8..11. */
    if (*(vu16*)0x02010EA6 == 0x2000)
        *(vu16*)0x02010EA6 = 0x2001; /* movs r0, #1 (use 32x32 mipmap 1) */
    if (*(vu16*)0x02014506 == 0x21C0)
        *(vu16*)0x02014506 = 0x2100; /* mipmap 1 tile base = 0x00 within slice */
    if (*(vu16*)0x0201450E == 0x21F0)
        *(vu16*)0x0201450E = 0x2130; /* mipmap 2 tile base = 0x60 within slice */
    if (*(vu16*)0x0201438E == 0x1C38 && *(vu16*)0x0201439C == 0x80E8)
    {
        static const u16 kartAttr2Patch[8] = {
            0x1D3B, /* adds r3, r7, #4    ; r3 = 4 + playerId (4..7) */
            0x01DB, /* lsls r3, r3, #7    ; r3 = 0x200 + playerId * 0x80 */
            0x18F1, /* adds r1, r6, r3    ; r1 = tile */
            0x1D38, /* adds r0, r7, #4    ; r0 = 4 + playerId */
            0x3004, /* adds r0, #4        ; r0 = 8 + playerId */
            0x0300, /* lsls r0, r0, #12   ; r0 = (8 + playerId) << 12 */
            0x4308, /* orrs r0, r1        ; attr2 */
            0x80E8, /* strh r0, [r5, #6]  ; out->attr2 = r0 */
        };
        u32 k;
        for (k = 0; k < 8; k++)
            ((vu16*)0x0201438E)[k] = kartAttr2Patch[k];
    }
    if (*(vu16*)0x02003290 == 0x2507 && *(vu16*)0x0200329E == 0x2080)
    {
        *(vu16*)0x02003290 = 0x2503; /* 4 palettes (8..11) */
        *(vu16*)0x0200329E = 0x2020; /* movs r0, #32 (32-byte stride) */
        *(vu16*)0x020032A0 = 0x46C0; /* nop */
    }

    /* 4. Install Option B In-Session Per-Player Character Picker + Phase 0 dynamic
     *    bundle streamer + authentic per-player character stats inside mbChild.bin:
     *    - 0x020373E8..0x020377FF (<= 1048B): picker + Phase 0 unpacker + weight hook
     *    - 0x02010A58..0x02010B73 (<= 284B):  in-place per-player stat init */
    if (patchSize <= 0x418u && statsSize <= 0x11Cu)
    {
        CpuCopy16(ring_singlePakChildPatch_bin, (void*)0x020373E8u, (patchSize + 1u) & ~1u);
        CpuCopy16(ring_singlePakChildStats_bin, (void*)0x02010A58u, (statsSize + 1u) & ~1u);
        hdr = (const u32*)0x020373E8u;

        /* Skip State 28 early course/sky load (now runs after Phase 0 unpacks) */
        if (*(vu16*)0x02003E1A == 0xF000u && *(vu16*)0x02003E1C == 0xFBADu)
        {
            *(vu16*)0x02003E1A = 0x46C0u;
            *(vu16*)0x02003E1C = 0x46C0u;
        }

        /* State 30 entry: init picker UI + state (replaces bl 0x2004638) */
        if (*(vu16*)0x02003F50 == 0xF000u && *(vu16*)0x02003F52 == 0xFB72u)
            patchThumbBl(0x02003F50u, hdr[0]);

        /* State 31 substate 3 pre-sync: picker input + txBuf + readyFlag gating */
        if (*(vu16*)0x020040D4 == 0x491Cu)
        {
            *(vu16*)0x020040D4 = 0x1C30u; /* adds r0, r6, #0 */
            patchThumbBl(0x020040D6u, hdr[1]);
            *(vu16*)0x020040DA = 0xE00Au; /* b 0x020040F2 */
        }

        /* State 31 substate 3 post-sync: tie-break, draw, Phase 0 bundle/unpack */
        if (*(vu16*)0x02004118 == 0x4B0Eu)
        {
            *(vu16*)0x02004118 = 0x1C30u; /* adds r0, r6, #0 */
            patchThumbBl(0x0200411Au, hdr[2]);
            *(vu16*)0x0200411E = 0xE093u; /* b 0x02004248 */
        }

        /* 3 bulk transfer phases: 0 = CharBundle, 1 = Sky+Course0, 2 = Course1 */
        if (*(vu16*)0x0200416C == 0x2802u)
            *(vu16*)0x0200416C = 0x2803u; /* cmp r0, #3 */

        /* State 32 (Host only): call ringSinglePak_restoreHostKartVram via 0x0203786C
         * (replaces bl LZ77UnCompVram at 0x02004322 with bl _call_via_r0 = 0x0202142C) */
        if (*(vu16*)0x02004322 == 0xF01Du && *(vu16*)0x02004324 == 0xF86Bu)
            patchThumbBl(0x02004322u, 0x0202142Cu);

        /* Clamp loading bar at 100% (176 px) instead of wrapping to 0 during 3 phases */
        if (*(vu16*)0x020045DC == 0x2300u)
            *(vu16*)0x020045DC = 0x23B0u; /* movs r3, #176 */

        /* State 24 (Host Course Select): live 5-cup switching (L/R or Left/Right) */
        if (*(vu16*)0x02003B7C == 0x4909u && *(vu16*)0x02003B7E == 0x1870u)
            patchThumbBl(0x02003B7Cu, hdr[4]);

        /* Per-player kart weight (driver+0x58) from MB_CHAR_STATS[playerIdx].weight */
        if (*(vu16*)0x02010BC2 == 0x205Bu && *(vu16*)0x02010BC4 == 0x8010u)
            patchThumbBl(0x02010BC2u, hdr[3]);

        /* Drive water/lava splash palette (0x0200B2AE) and Bowser Castle lava palette
         * animation (0x0200B304) from TrackDef.paletteAnimation ([r8, #12]: 0x21 water,
         * 0x23 lava, 0x20 none) rather than slot index *(u8*)0x0203FFFC, so slot 3
         * courses like SNES Rainbow Road don't inherit Bowser Castle 1's red lava! */
        if (*(vu16*)0x0200B2AE == 0x480Eu && *(vu16*)0x0200B2B0 == 0x7800u)
        {
            *(vu16*)0x0200B2AE = 0x4640u; /* mov r0, r8 */
            *(vu16*)0x0200B2B0 = 0x68C0u; /* ldr r0, [r0, #12] */
        }
        if (*(vu16*)0x0200B304 == 0x4808u && *(vu16*)0x0200B306 == 0x7800u)
        {
            *(vu16*)0x0200B304 = 0x4640u; /* mov r0, r8 */
            *(vu16*)0x0200B306 = 0x68C0u; /* ldr r0, [r0, #12] */
        }

        /* Dispatch mbChild's sky handler (0x0200B168) from TrackDef.bgBehavior (+8)
         * instead of slot index *(u8*)0x0203FFFC (32=MC1 VOFS=70, 34=GV1 thunder),
         * so MC1/MC4 (0x04) get VOFS=70, GV1/GV2 (0x11) get thunder, and KB1/VL2/MC2/etc.
         * get the standard VOFS=38 handler. Also patch the default VOFS=38 handler
         * (0x0200C1BE) to call mbChild's track_loadSkySize (0x0200C020) instead of
         * hardcoding BG1/2/3CNT=0x0F07/0x0E07/0x0D07, so KB1/KB2 (mode 0x40) and
         * SNES Rainbow Road (mode 0x10 -> BG3 256x512 SBB 12) render cleanly. */
        if (*(vu32*)0x0200B180 == 0x0203FFFCu && *(vu16*)0x0200B170 == 0x2820u)
        {
            static const u16 skyDispatchPatch[9] = {
                0x0089u, /* lsls r1, r1, #2    ; r1 = trackIdx * 4 */
                0x5840u, /* ldr  r0, [r0, r1]  ; r0 = gTrackDefTable[trackIdx] */
                0x6880u, /* ldr  r0, [r0, #8]  ; r0 = TrackDef.bgBehavior */
                0x2804u, /* cmp  r0, #4        ; MC1 / MC4 (VOFS=70) */
                0xD005u, /* beq  0x0200B184 */
                0x2811u, /* cmp  r0, #0x11     ; GV1 / GV2 (thunder) */
                0xD00Du, /* beq  0x0200B198 */
                0xE016u, /* b    0x0200B1AC    ; default (VOFS=38) */
                0x46C0u, /* nop */
            };
            u32 k;
            for (k = 0; k < 9u; k++)
                ((vu16*)0x0200B16Eu)[k] = skyDispatchPatch[k];
            *(vu32*)0x0200B180 = 0x0202B9F4u; /* mbChild gTrackDefTable */
        }
        if (*(vu16*)0x0200C1BE == 0x481Bu)
        {
            *(vu16*)0x0200C1BE = 0xB408u; /* push {r3} */
            patchThumbBl(0x0200C1C0u, 0x0200C020u); /* bl track_loadSkySize */
            *(vu16*)0x0200C1C4 = 0xBC08u; /* pop {r3} */
            *(vu16*)0x0200C1C6 = 0xE00Cu; /* b 0x0200C1E2 */
        }
    }
}

void ringSinglePak_onLobbyInput(u16 trigger)
{
    if (trigger & R_BUTTON)
    {
        if (++gSinglePakCup >= RING_SINGLEPAK_CUP_COUNT) gSinglePakCup = 0;
        ringSinglePak_populateHandoff();
        m4aSongNumStart(0x8E);
    }
    else if (trigger & L_BUTTON)
    {
        gSinglePakCup = gSinglePakCup ? (u8)(gSinglePakCup - 1) : (u8)(RING_SINGLEPAK_CUP_COUNT - 1);
        ringSinglePak_populateHandoff();
        m4aSongNumStart(0x8E);
    }
    else if (trigger & SELECT_BUTTON)
    {
        if (++gSinglePakRoster >= RING_SINGLEPAK_ROSTER_COUNT) gSinglePakRoster = 0;
        ringSinglePak_populateHandoff();
        m4aSongNumStart(0x8E);
    }
}

#ifdef MKSC_RING_SINGLEPAK_BOOT
/* =========================================================================
 * GBA BIOS SWI 0x25 (MultiBoot) Master Driver for Ring-Screen Auto-Boot
 * ========================================================================= */

/* Nintendo SDK MultiBoot functions already linked in the ROM */
extern void sub_8011D5C(struct MultiBootParam* mp);
extern void sub_8011B0C(struct MultiBootParam* mp, const u8* srcp, int length, u8 palette_color, s8 palette_speed);
extern int sub_8011524(struct MultiBootParam* mp);

static u32 count_bits(u32 mask)
{
    u32 n = 0;
    if (mask & 2) n++;
    if (mask & 4) n++;
    if (mask & 8) n++;
    return n;
}

u32 gRingMbDiag[4];

u32 ringSinglePak_probeAndBoot(void)
{
    const u8* payload = ring_bootloader_bin;
    u32 payloadSize = (u32)(ring_bootloader_bin_end - ring_bootloader_bin);
    struct MultiBootParam mb;
    u16 savedIe;
    u32 frame;
    bool32 started = FALSE;
    u8 detectedMask = 0;

    if (payloadSize < 0x100) return 0;

    /* Mask Serial and Timer 2 IRQs so ringLink's UART ISR does not interfere
     * with Multi-16 while Nintendo's MultiBootMain drives the AGB-005 cable. */
    savedIe = REG_IE;
    REG_IE = savedIe & ~(0x0080 | 0x0020);
    REG_IF = 0x0080 | 0x0020;

    CpuFill32(0, &mb, sizeof(mb));
    mb.masterp = payload;
    mb.server_type = 0;
    sub_8011D5C(&mb);

    /* Probe for up to 35 frames; if BIOS slaves respond, continue up to 400 frames
     * for the full header + SWI 0x25 MultiBoot transfer. */
    for (frame = 0; frame < 400; frame++)
    {
        extern void ring_serviceAudio(void);
        int err;
        VBlankIntrWait();
        ring_serviceAudio();
        if (mb.probe_count == 0xD1)
        {
            extern void m4aSoundVSyncOff(void);
            extern void m4aSoundVSyncOn(void);
            u16 ime = REG_IME;
            gRingMbDiag[1] = mb.handshake_data | ((u32)mb.palette_data << 8) | ((u32)mb.client_bit << 16) | ((u32)mb.client_data[0] << 24);
            gRingMbDiag[2] = REG_SIOMULTI1 | ((u32)REG_SIOMULTI2 << 16);
            gRingMbDiag[3] = (u32)(mb.boot_endp - mb.boot_srcp);
            /* Real GBA BIOS SWI 0x25 aborts with error 1 if any DMA0..3 channel
             * has bit 15 (DMA_ENABLE) set (e.g. DirectSound DMA1/DMA2). */
            REG_IME = 0;
            m4aSoundVSyncOff();
            DmaStop(0);
            DmaStop(1);
            DmaStop(2);
            DmaStop(3);
            err = sub_8011524(&mb);
            m4aSoundVSyncOn();
            REG_IME = ime;
            if (err) gRingMbDiag[0] = (u32)err;
        }
        else
        {
            err = sub_8011524(&mb);
            if (err && !gRingMbDiag[0]) gRingMbDiag[0] = (u32)err;
        }

        if (mb.probe_count == 0xE0)
        {
            /* MultiBoot completed cleanly on all slaves! */
            u32 booted = count_bits(detectedMask ? detectedMask : mb.client_bit);
            gRingMbBootedCount = (u8)(gRingMbBootedCount + booted);
            gRingMbDiag[3] = booted;
            REG_IE = savedIe;
            return booted;
        }

        if (!started && (mb.client_bit & 0x0E) && mb.probe_count == 0 && mb.check_wait == 0)
        {
            detectedMask = (u8)(mb.client_bit & 0x0E);
            sub_8011B0C(&mb, payload + 0xC0, (int)(payloadSize - 0xC0), 4, 1);
            started = TRUE;
        }

        if (!started && ((~REG_KEYINPUT) & (START_BUTTON | B_BUTTON)))
            break;

        if (!started && frame >= 35 && !(mb.client_bit & 0x0E) && !(mb.response_bit & 0x0E))
            break;
    }

    REG_IE = savedIe;
    return 0;
}
#endif

#endif /* MKSC_RING */
