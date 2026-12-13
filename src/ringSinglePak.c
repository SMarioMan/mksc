#include "common.h"
#ifdef MKSC_RING
#include "ringSinglePak.h"
#include "ringSettings.h"

/* Embedded Resident Ring Bootloader built from src/ringBootloader/ */
extern const u8 ring_bootloader_bin[];
extern const u8 ring_bootloader_bin_end[];

/* Stock ROM symbols used by the Single-Pak handoff table */
extern const void* const gTrackDefTable[];
extern const u8 courseData_bin[];
extern const u16 characterPalettes_bin[];
extern u32 sub_80324B4(u32 courseId, void* dst);
extern u32 sub_8032B94(u32 courseId, void* dst);
extern int track_getRetroTrack(int index);

u8 gSinglePakCup;
u8 gSinglePakRoster;
u8 gRingMbBootedCount;

/* 7 sets x 4 courses = 28 128x128 courses (20 SNES + 4 SNES Battle + 4 GBA Battle).
 * Course IDs match courseData_bin indices:
 *   0..19  = SNES Mushroom, Flower, Lightning, Star, Special Cups
 *   20..23 = Restored SNES Battle Courses 1..4
 *   44..47 = Original GBA Battle Courses 1..4
 */
static const u8 sCupCourses[RING_SINGLEPAK_CUP_COUNT][4] = {
    {  0,  1,  2,  3 }, /* SNES Mushroom Cup */
    {  4,  5,  6,  7 }, /* SNES Flower Cup */
    {  8,  9, 10, 11 }, /* SNES Lightning Cup */
    { 12, 13, 14, 15 }, /* SNES Star Cup */
    { 16, 17, 18, 19 }, /* SNES Special Cup */
    { 20, 21, 22, 23 }, /* SNES Battle Courses 1-4 */
    { 44, 45, 46, 47 }, /* GBA Battle Courses 1-4 */
};

/* 3 presets of 4 distinct characters (character IDs 0..7:
 * 0=Mario, 1=Luigi, 2=Peach, 3=Toad, 4=Yoshi, 5=DK, 6=Wario, 7=Bowser). */
static const u8 sRosterChars[RING_SINGLEPAK_ROSTER_COUNT][4] = {
    { 0, 1, 2, 4 }, /* Classic: Mario, Luigi, Peach, Yoshi */
    { 7, 5, 6, 3 }, /* Heavy/Mix: Bowser, DK, Wario, Toad */
    { 4, 4, 4, 4 }, /* Stock: 4 Yoshis */
};

extern const u8* const ring_singlePakCharSheets[8];

/* Single-Pak scratch buffer (128B) right below the 0x02037850 handoff table */
#define SINGLEPAK_PALETTE_SCRATCH ((u16*)0x020377C0)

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

/* Map stock Single-Pak Mushroom Cup course ID (0..3) to active cup's course ID. */
static u32 mapCourseId(u32 stockCourseId)
{
    if (stockCourseId < 4 && gSinglePakCup < RING_SINGLEPAK_CUP_COUNT)
        return sCupCourses[gSinglePakCup][stockCourseId];
    return stockCourseId;
}

u32 ringSinglePak_loadCourse(u32 stockSlotCourseId, void* dst)
{
    return sub_80324B4(mapCourseId(stockSlotCourseId), dst);
}

u32 ringSinglePak_loadSky(u32 stockSlotCourseId, void* dst)
{
    return sub_8032B94(mapCourseId(stockSlotCourseId), dst);
}

void ringSinglePak_populateHandoff(void)
{
    u32* previewPtrs = (u32*)0x0203788C;
    u32* overviewPtrs = (u32*)0x0203787C;
    const u8* courses = ringSinglePak_getCupCourses(gSinglePakCup);
    const u8* chars = ringSinglePak_getRosterChars(gSinglePakRoster);
    const u32* courseTable = (const u32*)courseData_bin;
    u32 i;

    for (i = 0; i < 4; i++)
    {
        u32 cid = courses[i];
        /* For SNES tracks 0..19, use their native TrackDef preview; for battle
         * courses, fall back to the stock retro track preview slot safely. */
        int trackIdx = (cid < 20) ? track_getRetroTrack((int)cid) : track_getRetroTrack((int)i);
        const u32* trackDef = (const u32*)gTrackDefTable[trackIdx];
        u32 recOff = ringSettings_getCourseOffset(cid);
        const u8* rec = courseData_bin + recOff;
        u32 overviewOff = *(const u32*)(rec + 0xC4);

        previewPtrs[i] = trackDef[0x30 / 4];
        overviewPtrs[i] = (u32)(rec + overviewOff);
    }

    /* Hook course/sky ROM loaders in handoff table */
    *(u32*)0x020378A0 = (u32)&ringSinglePak_loadCourse;
    *(u32*)0x0203789C = (u32)&ringSinglePak_loadSky;

    /* 0x0203786C = LZ77-compressed 16 KiB kart sprite sheet streamed to 0x06014000.
     * 0x02037870 = characterPalettes_bin (4 x 16-color OBJ palettes).
     * Roster 0 = Mario sprites + Mario/Luigi/Peach/Yoshi palettes;
     * Roster 1 = Bowser sprites + Bowser/DK/Wario/Toad palettes;
     * Roster 2 = Yoshi sprites + stock Yoshi palettes. */
    if (gSinglePakRoster < 2)
    {
        u32 leadChar = chars[0] & 7;
        for (i = 0; i < 4; i++)
        {
            u32 ch = chars[i] & 7;
            CpuCopy16(characterPalettes_bin + ch * 16, SINGLEPAK_PALETTE_SCRATCH + i * 16, 32);
        }
        *(u32*)0x0203786C = (u32)ring_singlePakCharSheets[leadChar];
        *(u32*)0x02037870 = (u32)SINGLEPAK_PALETTE_SCRATCH;
    }
    else
    {
        *(u32*)0x0203786C = (u32)ring_singlePakCharSheets[7]; /* Yoshi */
        *(u32*)0x02037870 = (u32)characterPalettes_bin;
    }
}

void ringSinglePak_patchChildEwram(void)
{
    /* Widen skyBuf (0x02037900..0x0203ABFF = 13,056B > max 12,440B sky) and
     * shift courseBuf (0x0203AC00..0x0203FFFB = 21,500B > max 12,804B course)
     * in the EWRAM copy of mbChild.bin at 0x02002000. */
    if (*(vu32*)0x020045B8 == 0x0203A100)
        *(vu32*)0x020045B8 = 0x0203AC00;
    if (*(vu32*)0x0200B2D4 == 0x0203A100)
        *(vu32*)0x0200B2D4 = 0x0203AC00;
}

void ringSinglePak_onLobbyInput(u16 trigger)
{
    if (trigger & R_BUTTON)
    {
        if (++gSinglePakCup >= RING_SINGLEPAK_CUP_COUNT) gSinglePakCup = 0;
        ringSinglePak_populateHandoff();
    }
    else if (trigger & L_BUTTON)
    {
        gSinglePakCup = gSinglePakCup ? (u8)(gSinglePakCup - 1) : (u8)(RING_SINGLEPAK_CUP_COUNT - 1);
        ringSinglePak_populateHandoff();
    }
    else if (trigger & SELECT_BUTTON)
    {
        if (++gSinglePakRoster >= RING_SINGLEPAK_ROSTER_COUNT) gSinglePakRoster = 0;
        ringSinglePak_populateHandoff();
    }
}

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

    /* Mask Serial IRQ so ringLink's Normal-32 ISR does not interfere with Multi-16
     * while Nintendo's MultiBootMain drives the conventional AGB-005 cable. */
    savedIe = REG_IE;
    REG_IE = savedIe & ~0x0080;

    CpuFill32(0, &mb, sizeof(mb));
    mb.masterp = payload;
    mb.server_type = 0;
    sub_8011D5C(&mb);

    /* Probe for up to 35 frames; if BIOS slaves respond, continue up to 400 frames
     * for the full header + SWI 0x25 MultiBoot transfer. */
    for (frame = 0; frame < 400; frame++)
    {
        int err;
        VBlankIntrWait();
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

#endif /* MKSC_RING */
