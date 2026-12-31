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

typedef struct {
    u32 baseSpeed;    /* +0:  _080EBF58[ch] */
    s16 accel[16];    /* +4:  _080EBF78[ch] */
    s16 surface[6];   /* +36: _080EC078[ch] */
    u16 handling[16]; /* +48: _080EC0D8[ch] */
    u32 weight;       /* +80: _080EC6DC[ch] */
} SinglePakCharStats;

extern const u8* const ring_singlePakFrameSheets[8];
extern const u32 ring_singlePakFrameSizes[8];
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

/* Host ROM callback invoked via *(fn*)0x02037854 once all players lock in their
 * characters and P1 locks a track. Builds the Phase 0 bundle at 0x02037900:
 *   0x02037900..0x0203797F (128B):  4 x 32-byte authentic character palettes
 *   0x02037980..0x02037ACF (336B):  4 x 84-byte authentic character stat blocks
 *   0x02037AD0..0x02037AD3 (4B):    final deduplicated selectedChars[4]
 *   0x02037AD4..0x02037BB3 (224B):  4 x 56-byte mbTrackDef[32..35]
 *   0x02037BB4..0x02037BC3 (16B):   charSizes[4] (per-frame LZ77 archive byte sizes)
 *   0x02037BC4..0x02037BC7 (4B):    voiceInfo (reserved for voice clips)
 *   0x02037BC8..          (<=15KB): P0 + P1 per-frame LZ77 full-res sprite archives */
static void ringSinglePak_buildCharBundle(const u8* selectedChars, u32 playerCount)
{
    u8* dstSel = (u8*)0x02000558u;
    const u8* courses = ringSinglePak_getCupCourses(gSinglePakCup);
    u32* dstTrackDefs = (u32*)0x02037AD4u;
    u32* dstSizes = (u32*)0x02037BB4u;
    u8* dstFrames = (u8*)0x02037BC8u;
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

    for (p = 0; p < 4u; p++)
    {
        u32 ch = dstSel[p];
        const void* palSrc = (ch == 7u)
            ? (const void*)(0x0202A0ECu + p * 32u)
            : (const void*)(characterPalettes_bin + ch * 256u);
        CpuCopy16(palSrc, (u16*)0x02037900u + p * 16u, 32u);
        fillCharStats((SinglePakCharStats*)0x02037980u + p, ch);
        ((u8*)0x02037AD0u)[p] = (u8)ch;
        dstSizes[p] = ring_singlePakFrameSizes[ch];
    }
    *(u32*)0x02037BC4u = 0u;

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

    /* Pack P0 + P1 per-frame full-res LZ77 sprite archives into Phase 0 tail */
    for (p = 0; p < 2u; p++)
    {
        u32 ch = dstSel[p] & 7u;
        u32 sz = ring_singlePakFrameSizes[ch];
        CpuCopy32(ring_singlePakFrameSheets[ch], dstFrames, sz);
        dstFrames += sz;
    }
}

/* Host ROM callback invoked via *(fn*)0x02037858 after Phase 0 unpacks.
 * Packs P2 + P3 per-frame LZ77 full-res sprite archives into Phase 1 (0x02037900). */
static void ringSinglePak_buildPhase1Bundle(const u8* selectedChars)
{
    u8* dstFrames = (u8*)0x02037900u;
    u32 p;
    for (p = 2u; p < 4u; p++)
    {
        u32 ch = selectedChars[p] & 7u;
        u32 sz = ring_singlePakFrameSizes[ch];
        CpuCopy32(ring_singlePakFrameSheets[ch], dstFrames, sz);
        dstFrames += sz;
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

typedef struct {
    u16 type;
    u16 stat;
    u32 freq;
    u32 loopStart;
    u32 size;
    s8  data[1];
} SinglePakWaveData;

/* bank_013 signature cheer voice slot per character:
 * 0=Mario(V1), 1=Luigi(V6), 2=Bowser(V35), 3=Peach(V11),
 * 4=DK(V30), 5=Wario(V21), 6=Toad(V16), 7=Yoshi(V26). */
static const u8 sCharVoiceSlot[8] = { 1u, 6u, 35u, 11u, 30u, 21u, 16u, 26u };

/* Pack 4 x 832-byte WaveData voice clips (16B header + 816B 8-bit signed PCM)
 * into Phase 3 tail (0x0203F000..0x0203FCFF, safely past max 17,312B SNES course
 * at 0x0203AC00..0x0203EF9F). Uses ringSettings_remapToneBank(bank_013) so the
 * host's active Original / N64 US / N64 JP voice setting carries over cleanly! */
static void packSinglePakVoices(void)
{
    extern const u8 bank_013[];
    const u8* bank = (const u8*)ringSettings_remapToneBank(bank_013);
    const u8* sel = (const u8*)0x02000558u;
    u32 p;

    for (p = 0; p < 4u; p++)
    {
        u32 ch = sel[p] & 7u;
        u32 slot = sCharVoiceSlot[ch];
        const SinglePakWaveData* src = *(const SinglePakWaveData* const*)(bank + slot * 12u + 4u);
        SinglePakWaveData* dst = (SinglePakWaveData*)(0x0203F000u + p * 832u);
        u32 srcLen = src->size;
        u32 start = 0;
        u32 activeLen, targetHz, i;

        /* Trim leading near-silence so the 816-sample clip starts immediately with punch */
        while (start + 816u < srcLen)
        {
            s32 s = src->data[start];
            if (s < -6 || s > 6) break;
            start++;
        }
        activeLen = (srcLen > start) ? (srcLen - start) : 1u;

        /* Compute resampled playback rate (clamped 4000..6500 Hz) so the clip plays at
         * authentic pitch and fits cleanly inside 816 samples (~0.15-0.20s). */
        targetHz = (src->freq >> 10);
        if (activeLen > 816u)
            targetHz = (targetHz * 816u) / activeLen;
        if (targetHz < 4000u) targetHz = 4000u;
        if (targetHz > 6500u) targetHz = 6500u;

        dst->type = 0u;
        dst->stat = 0u;
        dst->freq = targetHz << 10;
        dst->loopStart = 0u;
        dst->size = 816u;

        /* Step through source samples at ratio = (srcHz / targetHz) in 16.16 fixed point */
        {
            u32 srcHz = src->freq >> 10;
            u32 step = (srcHz << 16) / targetHz;
            u32 pos = 0;
            for (i = 0; i < 816u; i++)
            {
                u32 idx = start + (pos >> 16);
                dst->data[i] = (idx < srcLen) ? src->data[idx] : 0;
                pos += step;
            }
        }
    }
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

    packSinglePakVoices();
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

static u8* ringSinglePak_onCourseSelectTick(u8* r6, u32* pState)
{
    u16 keys = (u16)((~REG_KEYINPUT) & 0x03FFu);
    u16 trig = (u16)(keys & ~sCourseSelectPrevKeys);
    bool32 changed = FALSE;
    u32 cup = gSinglePakCup < RING_SINGLEPAK_CUP_COUNT ? gSinglePakCup : 0u;
    u8* tx = r6 + 0x4B4;
    u8 hostChar = *(const u8*)0x0200055Cu & 7u;

    sCourseSelectPrevKeys = keys;

    /* Keep broadcasting P1's locked character to P2-P4 while P1 browses tracks! */
    tx[0] = 0x5Au;
    tx[1] = (u8)(hostChar | 0x80u);
    tx[2] = 0u; /* hostTrackLocked = 0 until P1 confirms track */
    tx[5] = 0u;
    tx[0x2C] = 0u;

    if (trig & B_BUTTON)
    {
        /* Back out to Character Select (State 28) while keeping Multi-16 alive! */
        *(vu8*)0x02000555u = 3u; /* MB_PICKER->hostPhase = 3 (backFromTrackSelect) */
        ((void (*)(u32))0x0201FFBDu)(49u); /* mbChild cancel SFX */
        pState[0] = 28u;
        pState[1] = 0u;
        return tx;
    }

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
    drawCourseSelectText(1u, 18u, "L R:CUP  B:BK");
    return tx;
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

    /* Hook course/sky ROM loaders, live cup switcher, and Phase 0/1 dynamic bundle builders */
    *(u32*)0x02037850 = (u32)&ringSinglePak_onCourseSelectTick;
    *(u32*)0x02037854 = (u32)&ringSinglePak_buildCharBundle;
    *(u32*)0x02037858 = (u32)&ringSinglePak_buildPhase1Bundle;
    *(u32*)0x020378A0 = (u32)&ringSinglePak_loadCourse;
    *(u32*)0x0203789C = (u32)&ringSinglePak_loadSky;

    *(u32*)0x0203786C = 0u;
    *(u32*)0x02037870 = 0x0202A0ECu;
}

void ringSinglePak_copyRosterToStreamBuf(void)
{
    /* Legacy pre-picker stub (all 4 characters are now streamed dynamically in Phases 0 & 1). */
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

    /* 3. Patch 0x02003290..0x020032A0 so mbChild copies 4 x 32-byte palettes
     *    (stride 32B) from *(u32*)0x02037870 into OBJ_PLTT 8..11.
     *    Keep stock 0x02010EA6 (mipmap 0 = 64x64!) and 0x02014506/0x0201450E
     *    intact so all 4 karts render at full native 64x64 / 32x32 / 16x16! */
    if (*(vu16*)0x02003290 == 0x2507 && *(vu16*)0x0200329E == 0x2080)
    {
        *(vu16*)0x02003290 = 0x2503; /* 4 palettes (8..11) */
        *(vu16*)0x0200329E = 0x2020; /* movs r0, #32 (32-byte stride) */
        *(vu16*)0x020032A0 = 0x46C0; /* nop */
    }

    /* 4. Install Character-First Picker + Option B Full-Res Sprite Streamer + Authentic Stats
     *    inside mbChild.bin:
     *    - 0x020300DC..0x020308FF (<= 2084B): reclaimed song 68 wave -> picker/streamer/voices
     *    - 0x02030900..0x02030CAB (940B):     Bucket 5 for compressed sprite frames
     *    - 0x02010A58..0x02010B73 (<= 284B):  in-place per-player stat init */
    if (patchSize <= 0x8D4u && statsSize <= 0x11Cu)
    {
        CpuCopy16(ring_singlePakChildPatch_bin, (void*)0x020300DCu, (patchSize + 1u) & ~1u);
        CpuCopy16(ring_singlePakChildStats_bin, (void*)0x02010A58u, (statsSize + 1u) & ~1u);
        hdr = (const u32*)0x020300DCu;

        /* Option B Full-Res Kart OAM hook at 0x0201438E (replaces fixed tile/pal calc):
         * Local player angles 0..3 resident in 0x06014000..0x06015FFF (zero CPU!),
         * local angles 4..5 cached in 0x06016000, 3 rivals cached in 0x06016800..0x06017FFF! */
        if (*(vu16*)0x0201438E == 0x1C38 && *(vu16*)0x0201439C == 0x80E8)
        {
            patchThumbBl(0x0201438Eu, hdr[5]);
            *(vu16*)0x02014392 = 0xE004u; /* b 0x0201439E */
        }

        /* Hook track_loadSky call at 0x0200B2AA so after sky loads to BG VRAM, all consoles
         * relocate OBJ-VRAM-staged compressed frames into freed skyBuf + courseBuf tail and
         * decompress the local player's 4 primary 64x64 driving angles into OBJ VRAM! */
        if (*(vu16*)0x0200B2AA == 0xF7FFu && *(vu16*)0x0200B2AC == 0xFF5Du)
            patchThumbBl(0x0200B2AAu, hdr[6]);

        /* Silence stock song 68 boot chime (0x02004742) whose wave buffer now holds our patch */
        if (*(vu16*)0x02004742 == 0xF01Bu && *(vu16*)0x02004744 == 0xFC3Bu)
        {
            *(vu16*)0x02004742 = 0x46C0u;
            *(vu16*)0x02004744 = 0x46C0u;
        }

        /* Start Host in State 28 (Character Select) simultaneously with P2-P4 instead of State 22 */
        if (*(vu16*)0x02003552 == 0x2416u)
            *(vu16*)0x02003552 = 0x241Cu; /* movs r4, #28 */

        /* Preserve live Multi-16 SIO and REG_IE (Serial/Timer3 IRQs) when Host transitions
         * between State 31 (Char Select) and State 22 (Track Select) / State 30 (Return),
         * and make State 23 / State 29 fades 1-frame instant so P2-P4 never time out! */
        if (*(vu16*)0x0200387C == 0xF01Du && *(vu16*)0x0200387E == 0xFF04u)
        {
            *(vu16*)0x0200387C = 0x46C0u; /* nop (skip IntrDisable(-2) in State 22) */
            *(vu16*)0x0200387E = 0x46C0u;
        }
        if (*(vu16*)0x02003886 == 0xF01Du && *(vu16*)0x02003888 == 0xFEFFu)
        {
            *(vu16*)0x02003886 = 0x46C0u; /* nop (preserve Timer3/Serial bits in REG_IE) */
            *(vu16*)0x02003888 = 0x46C0u;
        }
        if (*(vu16*)0x0200388A == 0x4A68u)
            *(vu16*)0x0200388A = 0xE033u; /* b 0x020038F4 (skip REG_IE=1 & SioInit in State 22) */
        if (*(vu16*)0x02003F60 == 0x8010u)
            *(vu16*)0x02003F60 = 0x46C0u; /* nop (skip REG_IE=1 wipe in State 30) */
        if (*(vu16*)0x020039CC == 0xDC5Au)
            *(vu16*)0x020039CC = 0xE05Au; /* b 0x02003A84 (instant State 23 -> 24) */
        if (*(vu16*)0x02003E82 == 0xDC4Fu)
            *(vu16*)0x02003E82 = 0xE04Fu; /* b 0x02003F24 (instant State 29 -> 30) */

        /* Skip State 28 early course/sky load (now runs after Phase 1 unpacks) */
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

        /* State 31 substate 3 post-sync: tie-break, draw, Phase 0/1 bundle/unpack */
        if (*(vu16*)0x02004118 == 0x4B0Eu)
        {
            *(vu16*)0x02004118 = 0x1C30u; /* adds r0, r6, #0 */
            patchThumbBl(0x0200411Au, hdr[2]);
            *(vu16*)0x0200411E = 0xE093u; /* b 0x02004248 */
        }

        /* 4 bulk transfer phases: 0 = Meta+P0+P1, 1 = P2+P3+Voices, 2 = Sky+Course0, 3 = Course1 */
        if (*(vu16*)0x0200416C == 0x2802u)
            *(vu16*)0x0200416C = 0x2804u; /* cmp r0, #4 */

        /* State 32 (Host only): NOP stock Yoshi LZ77UnCompVram (0x02004322) since
         * mb_afterSkyLoad sets up OBJ VRAM identically on Host and Clients! */
        if (*(vu16*)0x02004322 == 0xF01Du && *(vu16*)0x02004324 == 0xF86Bu)
        {
            *(vu16*)0x02004322 = 0x46C0u;
            *(vu16*)0x02004324 = 0x46C0u;
        }

        /* Clamp loading bar at 100% (176 px) instead of wrapping to 0 during 3 phases */
        if (*(vu16*)0x020045DC == 0x2300u)
            *(vu16*)0x020045DC = 0x23B0u; /* movs r3, #176 */

        /* State 24 (Host Course Select): live 5-cup switching (L/R or Left/Right) */
        if (*(vu16*)0x02003B7C == 0x4909u && *(vu16*)0x02003B7E == 0x1870u)
            patchThumbBl(0x02003B7Cu, hdr[4]);

        /* Per-player kart weight (driver+0x58) from MB_CHAR_STATS[playerIdx].weight */
        if (*(vu16*)0x02010BC2 == 0x205Bu && *(vu16*)0x02010BC4 == 0x8010u)
            patchThumbBl(0x02010BC2u, hdr[3]);

        /* Per-character voice clips on local boost/cheer (0x0201B6F2) & win (0x0201B73A) */
        if (*(vu16*)0x0201B6F2 == 0xF004u && *(vu16*)0x0201B6F4 == 0xFC63u)
            patchThumbBl(0x0201B6F2u, hdr[7]);
        if (*(vu16*)0x0201B73A == 0xF004u && *(vu16*)0x0201B73C == 0xFC3Fu)
            patchThumbBl(0x0201B73Au, hdr[7]);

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

    /* Mask Serial and Timer 2 IRQs with REG_IME=0 so ringLink's UART ISR does
     * not interfere with Multi-16 while Nintendo's MultiBootMain drives AGB-005. */
    {
        u16 ime = REG_IME;
        REG_IME = 0;
        savedIe = REG_IE;
        REG_IE = savedIe & ~(0x0080 | 0x0020);
        REG_IF = 0x0080 | 0x0020;
        REG_IME = ime;
    }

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
            u16 ime = REG_IME;
            gRingMbBootedCount = (u8)(gRingMbBootedCount + booted);
            gRingMbDiag[3] = booted;
            REG_IME = 0;
            REG_IE = savedIe;
            REG_IME = ime;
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

    {
        u16 ime = REG_IME;
        REG_IME = 0;
        REG_IE = savedIe;
        REG_IME = ime;
    }
    return 0;
}
#endif

#endif /* MKSC_RING */
