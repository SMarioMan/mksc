#include "common.h"
#ifdef MKSC_RING
#include "gba/gba.h"
#include "gba/m4a_internal.h"
#include "main.h"
#include "scene.h"
#include "title.h"
#include "oam.h"
#include "vcount.h"
#include "mp2000/m4a.h"
#include "songs.h"
#include "ringLink.h"
#include "ringSettings.h"
#include "ringColor.h"

extern void m4aMPlayTempoControl(struct MusicPlayerInfo* mplayInfo, u16 tempo);

/* 5x7 uppercase bitmap font (A-Z, 0-9, space, /, :, -, <, >, +, .) */
static const u8 sOptFont[][7] = {
    {0x0E,0x11,0x11,0x1F,0x11,0x11,0x11}, /* A */
    {0x1E,0x11,0x11,0x1E,0x11,0x11,0x1E}, /* B */
    {0x0E,0x11,0x10,0x10,0x10,0x11,0x0E}, /* C */
    {0x1C,0x12,0x11,0x11,0x11,0x12,0x1C}, /* D */
    {0x1F,0x10,0x10,0x1E,0x10,0x10,0x1F}, /* E */
    {0x1F,0x10,0x10,0x1E,0x10,0x10,0x10}, /* F */
    {0x0E,0x11,0x10,0x17,0x11,0x11,0x0F}, /* G */
    {0x11,0x11,0x11,0x1F,0x11,0x11,0x11}, /* H */
    {0x0E,0x04,0x04,0x04,0x04,0x04,0x0E}, /* I */
    {0x07,0x02,0x02,0x02,0x02,0x12,0x0C}, /* J */
    {0x11,0x12,0x14,0x18,0x14,0x12,0x11}, /* K */
    {0x10,0x10,0x10,0x10,0x10,0x10,0x1F}, /* L */
    {0x11,0x1B,0x15,0x15,0x11,0x11,0x11}, /* M */
    {0x11,0x19,0x15,0x13,0x11,0x11,0x11}, /* N */
    {0x0E,0x11,0x11,0x11,0x11,0x11,0x0E}, /* O */
    {0x1E,0x11,0x11,0x1E,0x10,0x10,0x10}, /* P */
    {0x0E,0x11,0x11,0x11,0x15,0x12,0x0D}, /* Q */
    {0x1E,0x11,0x11,0x1E,0x14,0x12,0x11}, /* R */
    {0x0F,0x10,0x10,0x0E,0x01,0x01,0x1E}, /* S */
    {0x1F,0x04,0x04,0x04,0x04,0x04,0x04}, /* T */
    {0x11,0x11,0x11,0x11,0x11,0x11,0x0E}, /* U */
    {0x11,0x11,0x11,0x11,0x11,0x0A,0x04}, /* V */
    {0x11,0x11,0x11,0x15,0x15,0x1B,0x11}, /* W */
    {0x11,0x11,0x0A,0x04,0x0A,0x11,0x11}, /* X */
    {0x11,0x11,0x0A,0x04,0x04,0x04,0x04}, /* Y */
    {0x1F,0x01,0x02,0x04,0x08,0x10,0x1F}, /* Z */
    {0x0E,0x11,0x13,0x15,0x19,0x11,0x0E}, /* 0 */
    {0x04,0x0C,0x04,0x04,0x04,0x04,0x0E}, /* 1 */
    {0x0E,0x11,0x01,0x02,0x04,0x08,0x1F}, /* 2 */
    {0x1E,0x01,0x01,0x0E,0x01,0x01,0x1E}, /* 3 */
    {0x02,0x06,0x0A,0x12,0x1F,0x02,0x02}, /* 4 */
    {0x1F,0x10,0x1E,0x01,0x01,0x11,0x0E}, /* 5 */
    {0x0E,0x10,0x1E,0x11,0x11,0x11,0x0E}, /* 6 */
    {0x1F,0x01,0x02,0x04,0x08,0x08,0x08}, /* 7 */
    {0x0E,0x11,0x11,0x0E,0x11,0x11,0x0E}, /* 8 */
    {0x0E,0x11,0x11,0x0F,0x01,0x01,0x0E}, /* 9 */
    {0x00,0x00,0x00,0x00,0x00,0x00,0x00}, /* space */
    {0x01,0x02,0x02,0x04,0x08,0x08,0x10}, /* / */
    {0x00,0x04,0x04,0x00,0x04,0x04,0x00}, /* : */
    {0x00,0x00,0x00,0x1F,0x00,0x00,0x00}, /* - */
    {0x02,0x04,0x08,0x10,0x08,0x04,0x02}, /* < */
    {0x08,0x04,0x02,0x01,0x02,0x04,0x08}, /* > */
    {0x00,0x04,0x04,0x1F,0x04,0x04,0x00}, /* + */
    {0x00,0x00,0x00,0x00,0x00,0x0C,0x0C}, /* . */
};

static int optGlyph(char c)
{
    if (c >= 'A' && c <= 'Z') return c - 'A';
    if (c >= 'a' && c <= 'z') return c - 'a';
    if (c >= '0' && c <= '9') return 26 + (c - '0');
    if (c == '/') return 37;
    if (c == ':') return 38;
    if (c == '-') return 39;
    if (c == '<') return 40;
    if (c == '>') return 41;
    if (c == '+') return 42;
    if (c == '.') return 43;
    return 36;
}

/* Title screen "OPTIONS" OAM badge composed directly from native MKSC title-screen
 * glyphs (O, T from GHOST [2]; P from PLAYER [0]; I, N, S from SINGLE [0]) so it
 * matches the other title menu options pixel-for-pixel. */
void ringOptions_initTitleOption(void)
{
    extern const u16* off_80D8E4C[];
    /* { optionIndex, srcX, width, dstX } — letters share 1-px black outline (color 6).
     * Occupied columns 12..53 stay centered on column 32 of the 64x16 cell. */
    static const s16 slices[7][4] = {
        { 2, -32, 7, 12 }, /* O from GHOST */
        { 0,   1, 7, 18 }, /* P from PLAYER */
        { 2, -19, 7, 25 }, /* T from GHOST */
        { 0, -33, 4, 31 }, /* I from SINGLE */
        { 2, -32, 7, 34 }, /* O from GHOST */
        { 0, -30, 8, 40 }, /* N from SINGLE */
        { 0, -39, 7, 47 }, /* S from SINGLE */
    };
    extern u32 ring_ewramScratch[128];
    u16* tiles = (u16*)ring_ewramScratch;
    int i, row, col, x, offset;
    for (i = 0; i < 256; i++) tiles[i] = 0;

    for (i = 0; i < 7; i++)
    {
        for (row = 0; row < 16; row++)
        {
            for (col = 0; col < slices[i][2]; col++)
            {
                u32 pixel = ring_titlePixel(off_80D8E4C[slices[i][0]], slices[i][1] + col, row - 8);
                if (!pixel)
                    continue;
                x = slices[i][3] + col;
                offset = (x / 32) * 128 + (row / 8) * 64 + ((x % 32) / 8) * 16 + (row % 8) * 2 + (x % 8) / 4;
                {
                    u32 shift = (u32)((x % 4) * 4);
                    u32 existing = (tiles[offset] >> shift) & 15u;
                    /* Preserve interior fill (1..5) over an adjacent letter's outline (6). */
                    if (existing == 0 || existing == 6 || pixel != 6)
                        tiles[offset] = (u16)((tiles[offset] & ~(15u << shift)) | (pixel << shift));
                }
            }
        }
    }
    CpuCopy16(tiles, (void*)(OBJ_VRAM0 + 0x7C00), 256 * sizeof(u16));
}

void ringOptions_drawTitleOption(int y, bool32 selected)
{
    static const u16 cellsSelected[] = { 2, 0x40F8, 0x81E0, 0x93E0, 0x40F8, 0x8000, 0x93E8 };
    static const u16 cellsNormal[]   = { 2, 0x40F8, 0x81E0, 0xA3E0, 0x40F8, 0x8000, 0xA3E8 };
    Vec2s16 position;
    position.x = 120;
    position.y = y;
    oam_renderCellData(selected ? cellsSelected : cellsNormal, &position, 0, 0, 0, 0);
}

/* Mode 4 double-buffered MKSC-styled Options & Sound Test menu */
static volatile u8 sOptPageReady;

static void optVblank(void)
{
    if (sOptPageReady)
    {
        REG_DISPCNT ^= 0x10;
        sOptPageReady = 0;
    }
}

/* EWRAM shadow buffer covering active UI scanlines y = 6..153 (148 * 240 = 35,520 B).
 * Placed in 0x02020400..0x02028EBF (stock gGhostSlotBuffers + gTempBuffer, completely
 * idle during Options and strictly below gFlashSectorBuf at 0x02029400).
 * Byte-addressable EWRAM avoids VRAM 16-bit RMWs and 300+ per-scanline DMA stalls. */
#define OPT_SHADOW_Y0  6
#define OPT_SHADOW_H   148
#define OPT_SHADOW_FB  ((u8*)0x02020400)

static void optRect(u8* fb, int x, int y, int w, int h, u8 c)
{
    int r, col, endX;
    u32 quad = (u32)c | ((u32)c << 8) | ((u32)c << 16) | ((u32)c << 24);
    if (x < 0) { w += x; x = 0; }
    endX = x + w;
    if (endX > 240) endX = 240;
    if (x >= endX) return;
    for (r = y; r < y + h; r++)
    {
        int sr = r - OPT_SHADOW_Y0;
        u8* rowPtr;
        if ((u32)sr >= OPT_SHADOW_H) continue;
        rowPtr = fb + sr * 240;
        col = x;
        while ((col & 3) && col < endX)
            rowPtr[col++] = c;
        while (col + 3 < endX)
        {
            *(u32*)(rowPtr + col) = quad;
            col += 4;
        }
        while (col < endX)
            rowPtr[col++] = c;
    }
}

__attribute__((noinline))
static void optFrame(u8* fb, int x, int y, int w, int h, u8 fill, u8 border, u8 highlight)
{
    optRect(fb, x + 1, y + 1, w - 2, h - 2, fill);
    optRect(fb, x + 1, y, w - 2, 1, border);
    optRect(fb, x + 1, y + h - 1, w - 2, 1, border);
    optRect(fb, x, y + 1, 1, h - 2, border);
    optRect(fb, x + w - 1, y + 1, 1, h - 2, border);
    optRect(fb, x + 2, y + 1, w - 4, 1, highlight);
}

__attribute__((noinline))
static void optText(u8* fb, int x, int y, const char* s, u8 fg, u8 shadow)
{
    int sy = y - OPT_SHADOW_Y0;
    if (sy < 0 || sy + 8 > OPT_SHADOW_H) return;
    while (*s)
    {
        int g = optGlyph(*s++);
        if (g != 36 && x >= 0 && x + 6 <= 240)
        {
            const u8* glyph = sOptFont[g];
            u8* rowPtr = fb + sy * 240 + x;
            int row;
            for (row = 0; row < 7; row++, rowPtr += 240)
            {
                u8 bits = glyph[row];
                if (!bits) continue;
                if (shadow)
                {
                    if (bits & 0x10) { rowPtr[241] = shadow; rowPtr[0] = fg; }
                    if (bits & 0x08) { rowPtr[242] = shadow; rowPtr[1] = fg; }
                    if (bits & 0x04) { rowPtr[243] = shadow; rowPtr[2] = fg; }
                    if (bits & 0x02) { rowPtr[244] = shadow; rowPtr[3] = fg; }
                    if (bits & 0x01) { rowPtr[245] = shadow; rowPtr[4] = fg; }
                }
                else
                {
                    if (bits & 0x10) rowPtr[0] = fg;
                    if (bits & 0x08) rowPtr[1] = fg;
                    if (bits & 0x04) rowPtr[2] = fg;
                    if (bits & 0x02) rowPtr[3] = fg;
                    if (bits & 0x01) rowPtr[4] = fg;
                }
            }
        }
        x += 6;
    }
}

static void optInitStaticBg(void)
{
    extern u32 ring_ewramScratch[128];
    u32* lineA = &ring_ewramScratch[0];
    u32* lineB = &ring_ewramScratch[60];
    u16* page0 = (u16*)VRAM;
    u16* page1 = (u16*)(VRAM + 0xA000);
    u8* shadow = OPT_SHADOW_FB;
    int y, x;
    for (x = 0; x < 240; x += 4)
    {
        u32 a0 = ((x >> 4) & 1) ? 2u : 1u;
        u32 a1 = (((x + 1) >> 4) & 1) ? 2u : 1u;
        u32 a2 = (((x + 2) >> 4) & 1) ? 2u : 1u;
        u32 a3 = (((x + 3) >> 4) & 1) ? 2u : 1u;
        lineA[x >> 2] = a0 | (a1 << 8) | (a2 << 16) | (a3 << 24);
        lineB[x >> 2] = (3u - a0) | ((3u - a1) << 8) | ((3u - a2) << 16) | ((3u - a3) << 24);
    }
    for (y = 0; y < 160; y++)
    {
        const u32* src = ((y >> 4) & 1) ? lineB : lineA;
        DmaCopy32(3, src, page0 + y * 120, 240);
        DmaCopy32(3, src, page1 + y * 120, 240);
        if (y >= OPT_SHADOW_Y0 && y < OPT_SHADOW_Y0 + OPT_SHADOW_H)
            DmaCopy32(3, src, shadow + (y - OPT_SHADOW_Y0) * 240, 240);
    }
}

/* Sound Test BGM catalog (all non-dummy BGM/jingle tracks) */
typedef struct
{
    u16 id;
    const char* name;
} SoundTestEntry;

static const SoundTestEntry sBgmList[] = {
    { SONG_TITLE_INTRO,       "TITLE SCREEN" },
    { SONG_TITLE_INTRO_NIGHT, "TITLE NIGHT" },
    { SONG_MENU,              "MAIN MENU" },
    { SONG_LINK,              "LINK LOBBY" },
    { SONG_COURSE_CIRCUIT,    "PEACH/MARIO/LUIGI CIRCUIT" },
    { SONG_COURSE_BEACH,      "SHY GUY BEACH" },
    { SONG_COURSE_RIVER,      "RIVERSIDE PARK" },
    { SONG_COURSE_CASTLE,     "BOWSER CASTLE" },
    { SONG_COURSE_HAUNTED,    "BOO LAKE / BROKEN PIER" },
    { SONG_COURSE_CHEESE,     "CHEESE LAND" },
    { SONG_COURSE_SKY,        "SKY GARDEN" },
    { SONG_COURSE_SUNSET,     "SUNSET WILDS" },
    { SONG_COURSE_SNOW,       "SNOW LAND" },
    { SONG_COURSE_RIBBON,     "RIBBON ROAD" },
    { SONG_COURSE_DESERT,     "YOSHI DESERT" },
    { SONG_COURSE_LAKE,       "LAKESIDE PARK" },
    { SONG_COURSE_RAINBOW_INTRO, "RAINBOW ROAD INTRO" },
    { SONG_COURSE_RAINBOW,    "RAINBOW ROAD" },
    { SONG_COURSE_SMK_CIRCUIT,"SNES MARIO CIRCUIT" },
    { SONG_COURSE_SMK_DONUT,  "SNES DONUT PLAINS" },
    { SONG_COURSE_SMK_CHOCO,  "SNES CHOCO ISLAND" },
    { SONG_COURSE_SMK_VANILLA,"SNES VANILLA LAKE" },
    { SONG_COURSE_SMK_GHOST,  "SNES GHOST VALLEY" },
    { SONG_COURSE_SMK_CASTLE, "SNES BOWSER CASTLE" },
    { SONG_COURSE_SMK_BEACH,  "SNES KOOPA BEACH" },
    { SONG_COURSE_SMK_RAINBOW,"SNES RAINBOW ROAD" },
    { SONG_BATTLE,            "BATTLE MODE" },
    { 10,                     "STAR POWER" },
    { 12,                     "LIGHTNING" },
    { 19,                     "FINAL LAP FANFARE" },
    { SONG_GP_INTRO,          "GP START FANFARE" },
    { 4,                      "VS START FANFARE" },
    { 5,                      "FINISH 1ST PLACE" },
    { 6,                      "FINISH 2ND-4TH" },
    { 7,                      "FINISH 5TH-8TH" },
    { 14,                     "GP RESULTS" },
    { 17,                     "VS/BATTLE RESULTS" },
    { 54,                     "STAFF ROLL CREDITS" },
};
#define BGM_LIST_COUNT ((int)(sizeof(sBgmList) / sizeof(sBgmList[0])))

#define OPT_VISIBLE_ROWS 10

static const u16 sOptPalette[16] = {
    0x0000, /* 0: black */
    0x48C2, /* 1: MKSC royal blue checker dark */
    0x5524, /* 2: MKSC royal blue checker light */
    0x2841, /* 3: deep navy panel fill */
    0x1000, /* 4: dark outline / shadow */
    0x6185, /* 5: active row / tab highlight blue */
    0x7FFF, /* 6: crisp white */
    0x5294, /* 7: mid grey */
    0x03DF, /* 8: MKSC gold / yellow accent */
    0x7F14, /* 9: light sky blue */
    0x27C8, /* 10: emerald green (ON) */
    0x56B5, /* 11: muted slate (OFF / inactive) */
    0x71E8, /* 12: bevel highlight blue */
    0x001F, /* 13: red */
    0x7FFF, /* 14: white */
    0x7FFF, /* 15: white */
};

enum {
    /* Host-authoritative link options */
#ifdef MKSC_RING_JP_BC2
    OPT_ROW_BC2 = 0,
    OPT_ROW_BATTLE_CPU,
#else
    OPT_ROW_BATTLE_CPU = 0,
#endif
    OPT_ROW_LINK_SCORING,
    OPT_ROW_SHARED_AUDIO,
    OPT_ROW_AUTO_DRIVE,
    /* Audio options */
    OPT_ROW_AUDIO,
    OPT_ROW_STEREO,
#ifdef MKSC_RING_N64_VOICES
    OPT_ROW_VOICES,
#endif
    OPT_ROW_CON9_AUDIO,
    /* HUD & visual options */
    OPT_ROW_BALLOONS,
    OPT_ROW_PLAYER_MARKERS,
    OPT_ROW_MINIMAP_MARKERS,
    OPT_ROW_COLOR,
    OPT_ROW_SPRITE_LOD,
    OPT_ROW_SUNSET,
    /* Time Trial options */
    OPT_ROW_TT_DELTAS,
    OPT_ROW_TT_QUICK_RESET,
    /* Hardware & system options */
    OPT_ROW_RUMBLE,
    OPT_ROW_RING_BOOT,
    OPT_ROW_UNLOCK_ALL,
    OPT_ROW_COUNT
};

typedef struct
{
    const char* name;
    bool8 isHost;
    const char* desc;
} OptRowMeta;

static const OptRowMeta sOptMeta[OPT_ROW_COUNT] = {
    /* Host-authoritative link options */
#ifdef MKSC_RING_JP_BC2
    { "BATTLE COURSE 2", TRUE,  "JP OR US TRACK LAYOUT" },
#endif
    { "CPU FILL",        TRUE,  "ADD CPUS TO VS AND BATTLE" },
    { "LINK SCORING",    TRUE,  "MODERN POINTS OR 1 PER WIN" },
    { "SHARED AUDIO",    TRUE,  "ONLY P1 PLAYS MUSIC IN LINK" },
    { "AUTO-DRIVE",      TRUE,  "AUTOPILOT FOR ENDURANCE TEST" },
    /* Audio options */
    { "MUSIC",           FALSE, "ORIGINAL ENHANCED OR OFF" },
    { "STEREO",          FALSE, "MONO OR STEREO SOUND" },
#ifdef MKSC_RING_N64_VOICES
    { "VOICES",          FALSE, "ORIGINAL N64 US OR N64 JP" },
#endif
    { "SPECTATOR AUDIO", FALSE, "SOUND FOR VIEWER CONSOLES" },
    /* HUD & visual options */
    { "BATTLE BALLOONS", FALSE, "COLORED OR RED BALLOONS" },
    { "PLAYER MARKERS",  FALSE, "P1-P8 TAGS OVER KARTS" },
    { "MINIMAP MARKERS", FALSE, "COLORED OR ORIGINAL MAP DOTS" },
    { "COLOR PROFILE",   FALSE, "DISPLAY COLOR CORRECTION" },
    { "SPRITE DETAIL",   FALSE, "FULL-RES SPRITES IN EMULATOR" },
    { "SUNSET WILDS",    FALSE, "JP OR US COURSE ART" },
    /* Time Trial options */
    { "TT SPLITS",       FALSE, "+/- TIME IN TIME TRIAL" },
    { "TT QUICK RESET",  FALSE, "L+R+SEL RESTARTS TIME TRIAL" },
    /* Hardware & system options */
    { "RUMBLE",          FALSE, "AUTO GBP CART OR OFF" },
    { "RING LINK BOOT",  FALSE, "BOOT DIRECTLY TO RING LINK" },
    { "UNLOCK ALL",      FALSE, "UNLOCK ALL WITHOUT SAVING" },
};

static void optCopyStr(char* dst, const char* src)
{
    while (*src) *dst++ = *src++;
    *dst = 0;
}

static void optValueText(int row, char* out, u8* colorOut)
{
    u8 c = 6; /* default white */
    switch (row)
    {
#ifdef MKSC_RING_JP_BC2
    case OPT_ROW_BC2:
        if (ringSettings_getFlag(RING_OPT_JP_BC2)) { optCopyStr(out, "JP"); c = 6; }
        else { optCopyStr(out, "US"); c = 9; }
        break;
#endif
    case OPT_ROW_BATTLE_CPU:
        {
            u8 fill = ringSettings_getBattleCpuFill();
            if (fill >= RING_BATTLE_CPU_2P && fill <= RING_BATTLE_CPU_8P)
            {
                optCopyStr(out, "FILL TO 2");
                out[8] = (char)('1' + fill);
                c = 10;
            }
            else { optCopyStr(out, "NONE"); c = 11; }
        }
        break;
    case OPT_ROW_SHARED_AUDIO:
        if (ringSettings_getFlag(RING_OPT_SHARED_AUDIO)) { optCopyStr(out, "ON"); c = 10; }
        else { optCopyStr(out, "OFF"); c = 11; }
        break;
    case OPT_ROW_LINK_SCORING:
        if (ringSettings_getFlag(RING_OPT_MODERN_SCORING)) { optCopyStr(out, "MODERN"); c = 10; }
        else { optCopyStr(out, "ORIGINAL"); c = 9; }
        break;
    case OPT_ROW_AUTO_DRIVE:
        {
            u8 ad = ringSettings_getAutoDrive();
            if (ad == RING_AUTO_DRIVE_ALL) { optCopyStr(out, "ALL"); c = 10; }
            else if (ad == RING_AUTO_DRIVE_PEERS) { optCopyStr(out, "P2-P8"); c = 9; }
            else { optCopyStr(out, "OFF"); c = 11; }
        }
        break;
    case OPT_ROW_AUDIO:
        {
            u8 mm = ringSettings_getMusicMode();
            if (mm == RING_MUSIC_OFF) { optCopyStr(out, "OFF"); c = 11; }
            else if (mm == RING_MUSIC_ENHANCED) { optCopyStr(out, "ENHANCED"); c = 10; }
            else { optCopyStr(out, "ORIGINAL"); c = 9; }
        }
        break;
    case OPT_ROW_STEREO:
        if (ringSettings_getFlag(RING_OPT_STEREO_PANNING)) { optCopyStr(out, "ON"); c = 10; }
        else { optCopyStr(out, "OFF"); c = 11; }
        break;
    case OPT_ROW_SUNSET:
        if (ringSettings_getFlag(RING_OPT_JP_SUNSET)) { optCopyStr(out, "JP"); c = 6; }
        else { optCopyStr(out, "US"); c = 9; }
        break;
    case OPT_ROW_COLOR:
        {
            u8 cp = ringSettings_getColorProfile();
            if (cp == RING_COLOR_OPT_GBA) { optCopyStr(out, "GBA"); c = 9; }
            else if (cp == RING_COLOR_OPT_DS) { optCopyStr(out, "DS"); c = 6; }
            else if (cp == RING_COLOR_OPT_GBP) { optCopyStr(out, "GBP"); c = 6; }
            else { optCopyStr(out, "AUTO"); c = 10; }
        }
        break;
    case OPT_ROW_BALLOONS:
        if (ringSettings_getFlag(RING_OPT_BALLOON_COLORS)) { optCopyStr(out, "COLORED"); c = 10; }
        else { optCopyStr(out, "ORIGINAL"); c = 9; }
        break;
    case OPT_ROW_PLAYER_MARKERS:
        if (ringSettings_getFlag(RING_OPT_PLAYER_MARKERS)) { optCopyStr(out, "ON"); c = 10; }
        else { optCopyStr(out, "OFF"); c = 11; }
        break;
    case OPT_ROW_MINIMAP_MARKERS:
        if (ringSettings_getFlag(RING_OPT_MINIMAP_COLORS)) { optCopyStr(out, "COLORED"); c = 10; }
        else { optCopyStr(out, "ORIGINAL"); c = 9; }
        break;
    case OPT_ROW_RING_BOOT:
        if (ringSettings_getFlag(RING_OPT_RING_BOOT)) { optCopyStr(out, "ON"); c = 10; }
        else { optCopyStr(out, "OFF"); c = 11; }
        break;
    case OPT_ROW_UNLOCK_ALL:
        if (ringSettings_getFlag(RING_OPT_UNLOCK_ALL)) { optCopyStr(out, "ON"); c = 10; }
        else { optCopyStr(out, "OFF"); c = 11; }
        break;
    case OPT_ROW_TT_DELTAS:
        if (ringSettings_getFlag(RING_OPT_TT_LAP_DELTAS)) { optCopyStr(out, "ON"); c = 10; }
        else { optCopyStr(out, "OFF"); c = 11; }
        break;
    case OPT_ROW_TT_QUICK_RESET:
        if (ringSettings_getFlag(RING_OPT_TT_QUICK_RESET)) { optCopyStr(out, "ON"); c = 10; }
        else { optCopyStr(out, "OFF"); c = 11; }
        break;
    case OPT_ROW_CON9_AUDIO:
        if (ringSettings_getFlag(RING_OPT_DIRECTOR_AUDIO)) { optCopyStr(out, "ON"); c = 10; }
        else { optCopyStr(out, "OFF"); c = 11; }
        break;
    case OPT_ROW_SPRITE_LOD:
        {
            u8 lod = ringSettings_getSpriteLod();
            if (lod == RING_SPRITE_LOD_FULL) { optCopyStr(out, "FORCED"); c = 8; }
            else if (lod == RING_SPRITE_LOD_STOCK) { optCopyStr(out, "OFF"); c = 11; }
            else { optCopyStr(out, "AUTO"); c = 10; }
        }
        break;
    case OPT_ROW_RUMBLE:
        {
            u8 rm = ringSettings_getRumbleMode();
            if (rm == 1) { optCopyStr(out, "GBP"); c = 8; }
            else if (rm == 2) { optCopyStr(out, "CART"); c = 8; }
            else if (rm == 3) { optCopyStr(out, "OFF"); c = 11; }
            else { optCopyStr(out, "AUTO"); c = 10; }
        }
        break;
#ifdef MKSC_RING_N64_VOICES
    case OPT_ROW_VOICES:
        {
            u8 vm = ringSettings_getVoiceMode();
            if (vm == RING_VOICE_N64_US) { optCopyStr(out, "N64 US"); c = 10; }
            else if (vm == RING_VOICE_N64_JP) { optCopyStr(out, "N64 JP"); c = 8; }
            else { optCopyStr(out, "ORIGINAL"); c = 9; }
        }
        break;
#endif
    default:
        out[0] = 0;
        break;
    }
    *colorOut = c;
}

static __attribute__((noinline)) void optFormatNum(char* out, int val)
{
    int p = 0, d;
    if (val >= 100)
    {
        d = 0;
        while (val >= 100) { val -= 100; d++; }
        out[p++] = (char)('0' + d);
        d = 0;
        while (val >= 10) { val -= 10; d++; }
        out[p++] = (char)('0' + d);
    }
    else if (val >= 10)
    {
        d = 0;
        while (val >= 10) { val -= 10; d++; }
        out[p++] = (char)('0' + d);
    }
    out[p++] = (char)('0' + val);
    out[p] = 0;
}

static void optToggleRow(int row, int dir, int playingId, bool32 fastTempo)
{
    switch (row)
    {
#ifdef MKSC_RING_JP_BC2
    case OPT_ROW_BC2:
        ringSettings_setFlag(RING_OPT_JP_BC2, !ringSettings_getFlag(RING_OPT_JP_BC2));
        break;
#endif
    case OPT_ROW_BATTLE_CPU:
        {
            int cur = (int)ringSettings_getBattleCpuFill() + dir;
            if (cur < 0) cur = (int)RING_BATTLE_CPU_8P;
            if (cur > (int)RING_BATTLE_CPU_8P) cur = 0;
            ringSettings_setBattleCpuFill((u8)cur);
        }
        break;
    case OPT_ROW_SHARED_AUDIO:
        ringSettings_setFlag(RING_OPT_SHARED_AUDIO, !ringSettings_getFlag(RING_OPT_SHARED_AUDIO));
        break;
    case OPT_ROW_LINK_SCORING:
        ringSettings_setFlag(RING_OPT_MODERN_SCORING, !ringSettings_getFlag(RING_OPT_MODERN_SCORING));
        break;
    case OPT_ROW_AUTO_DRIVE:
        {
            int cur = (int)ringSettings_getAutoDrive() + dir;
            if (cur < 0) cur = (int)RING_AUTO_DRIVE_PEERS;
            if (cur > (int)RING_AUTO_DRIVE_PEERS) cur = (int)RING_AUTO_DRIVE_OFF;
            ringSettings_setAutoDrive((u8)cur);
        }
        break;
    case OPT_ROW_AUDIO:
        {
            int cur = (int)ringSettings_getMusicMode() + dir;
#ifdef MKSC_RING_MUSIC_RESTORE
            if (cur < (int)RING_MUSIC_ORIGINAL) cur = (int)RING_MUSIC_OFF;
            if (cur > (int)RING_MUSIC_OFF) cur = (int)RING_MUSIC_ORIGINAL;
#else
            cur = (ringSettings_getMusicMode() == RING_MUSIC_OFF)
                ? (int)RING_MUSIC_ORIGINAL
                : (int)RING_MUSIC_OFF;
#endif
            ringSettings_setMusicMode((u8)cur);
            m4aMPlayAllStop();
            ringSettings_applyAudioMode();
            if (playingId >= 0 && !ringSettings_musicOff())
            {
                m4aSongNumStart((u16)playingId);
                m4aMPlayTempoControl(gMPlayTable[gSongTable[playingId].ms].info, fastTempo ? 320 : 256);
            }
        }
        break;
    case OPT_ROW_STEREO:
        /* SoundMainRAM reads gRingStereoEnabled every audio frame; keep playing
         * Sound Test track running continuously without stopping or restarting. */
        ringSettings_setFlag(RING_OPT_STEREO_PANNING, !ringSettings_getFlag(RING_OPT_STEREO_PANNING));
        break;
    case OPT_ROW_SUNSET:
        ringSettings_setFlag(RING_OPT_JP_SUNSET, !ringSettings_getFlag(RING_OPT_JP_SUNSET));
        break;
    case OPT_ROW_COLOR:
        {
            int cur = (int)ringSettings_getColorProfile() + dir;
            if (cur < 0) cur = (int)RING_COLOR_OPT_GBP;
            if (cur > (int)RING_COLOR_OPT_GBP) cur = (int)RING_COLOR_OPT_AUTO;
            ringSettings_setColorProfile((u8)cur);
            ring_transformPalette(sOptPalette, (u16*)PLTT, 16);
        }
        break;
    case OPT_ROW_BALLOONS:
        ringSettings_setFlag(RING_OPT_BALLOON_COLORS, !ringSettings_getFlag(RING_OPT_BALLOON_COLORS));
        break;
    case OPT_ROW_PLAYER_MARKERS:
        ringSettings_setFlag(RING_OPT_PLAYER_MARKERS, !ringSettings_getFlag(RING_OPT_PLAYER_MARKERS));
        break;
    case OPT_ROW_MINIMAP_MARKERS:
        ringSettings_setFlag(RING_OPT_MINIMAP_COLORS, !ringSettings_getFlag(RING_OPT_MINIMAP_COLORS));
        break;
    case OPT_ROW_RING_BOOT:
        ringSettings_setFlag(RING_OPT_RING_BOOT, !ringSettings_getFlag(RING_OPT_RING_BOOT));
        break;
    case OPT_ROW_UNLOCK_ALL:
        ringSettings_setFlag(RING_OPT_UNLOCK_ALL, !ringSettings_getFlag(RING_OPT_UNLOCK_ALL));
        break;
    case OPT_ROW_TT_DELTAS:
        ringSettings_setFlag(RING_OPT_TT_LAP_DELTAS, !ringSettings_getFlag(RING_OPT_TT_LAP_DELTAS));
        break;
    case OPT_ROW_TT_QUICK_RESET:
        ringSettings_setFlag(RING_OPT_TT_QUICK_RESET, !ringSettings_getFlag(RING_OPT_TT_QUICK_RESET));
        break;
    case OPT_ROW_CON9_AUDIO:
        ringSettings_setFlag(RING_OPT_DIRECTOR_AUDIO, !ringSettings_getFlag(RING_OPT_DIRECTOR_AUDIO));
        break;
    case OPT_ROW_SPRITE_LOD:
        {
            int cur = (int)ringSettings_getSpriteLod() + dir;
            if (cur < 0) cur = 2;
            if (cur > 2) cur = 0;
            ringSettings_setSpriteLod((u8)cur);
        }
        break;
    case OPT_ROW_RUMBLE:
        {
            extern void ringRumble_testPulse(void);
            extern void ringRumble_stop(void);
            int cur = (int)ringSettings_getRumbleMode() + dir;
            if (cur < 0) cur = 3;
            if (cur > 3) cur = 0;
            ringSettings_setRumbleMode((u8)cur);
            if (cur == 3) ringRumble_stop();
            else ringRumble_testPulse();
        }
        break;
#ifdef MKSC_RING_N64_VOICES
    case OPT_ROW_VOICES:
        {
            int cur = (int)ringSettings_getVoiceMode() + dir;
            if (cur < 0) cur = 2;
            if (cur > 2) cur = 0;
            ringSettings_setVoiceMode((u8)cur);
        }
        break;
#endif
    }
}

static void optDrawOptionRow(u8* fb, int visIdx, int row, bool32 sel, bool32 clearBg)
{
    int ry = 29 + visIdx * 10;
    char val[16];
    u8 vc = 6;
    if (sel)
    {
        optRect(fb, 11, ry - 1, 214, 9, 5);
        if (clearBg)
            optRect(fb, 11, ry + 8, 214, 1, 3);
    }
    else if (clearBg)
    {
        optRect(fb, 11, ry - 1, 214, 10, 3);
    }
    optText(fb, sel ? 20 : 15, ry, sOptMeta[row].name, 6, 4);
    if (sel)
        optText(fb, 12, ry, ">", 8, 4);
    optValueText(row, val, &vc);
    optText(fb, 156, ry, val, vc, 4);
    if (sel)
    {
        optText(fb, 148, ry, "<", 8, 4);
        optText(fb, 216, ry, ">", 8, 4);
    }
}

static void optDrawOptionFooter(u8* fb, int cursor)
{
    const char* tag = sOptMeta[cursor].isHost ? "HOST:" : "LOCAL:";
    u8 tagColor = sOptMeta[cursor].isHost ? 8 : 9;
    int descX = sOptMeta[cursor].isHost ? 48 : 54;
    optFrame(fb, 8, 136, 224, 18, 3, 4, 12);
    optText(fb, 14, 142, tag, tagColor, 4);
    optText(fb, descX, 142, sOptMeta[cursor].desc, 6, 4);
}

#define OPT_DIRTY_FOOTER (1u << 10)
#define OPT_DIRTY_FULL   (1u << 11)
#define OPT_DIRTY_TABS   (1u << 12)

static void optBlitBand(u16* dstPage, int y0, int h)
{
    DmaCopy32(3, OPT_SHADOW_FB + (y0 - OPT_SHADOW_Y0) * 240, dstPage + y0 * 120, (u32)(h * 240));
}

static void optDrawFrame(int tab, int cursor, int optScroll, int bgmIdx, int sfxId, int stMode,
                         bool32 fastTempo, int playingId, u32 dirtyNow, u32 pageDirty[2])
{
    u8* fb = OPT_SHADOW_FB;
    int backPage = (REG_DISPCNT & 0x10) ? 0 : 1;
    u16* dst = (u16*)(backPage ? (VRAM + 0xA000) : VRAM);
    u32 blitMask;
    int i;

    if (dirtyNow & OPT_DIRTY_TABS)
    {
        /* Top tab bar */
        optFrame(fb, 8, 6, 108, 16, tab == 0 ? 5 : 3, 4, tab == 0 ? 8 : 12);
        optFrame(fb, 124, 6, 108, 16, tab == 1 ? 5 : 3, 4, tab == 1 ? 8 : 12);
        optText(fb, 34, 11, "OPTIONS", tab == 0 ? 8 : 11, 4);
        optText(fb, 142, 11, "SOUND TEST", tab == 1 ? 8 : 11, 4);
    }

    if (tab == 0)
    {
        int visible = OPT_ROW_COUNT < OPT_VISIBLE_ROWS ? OPT_ROW_COUNT : OPT_VISIBLE_ROWS;
        if (dirtyNow & OPT_DIRTY_FULL)
        {
            optFrame(fb, 8, 25, 224, 108, 3, 4, 12);
            for (i = 0; i < visible; i++)
                optDrawOptionRow(fb, i, optScroll + i, (optScroll + i) == cursor, FALSE);
            if (OPT_ROW_COUNT > OPT_VISIBLE_ROWS)
            {
                int trackH = 98;
                int thumbH = (trackH * OPT_VISIBLE_ROWS) / OPT_ROW_COUNT;
                int maxScroll = OPT_ROW_COUNT - OPT_VISIBLE_ROWS;
                int thumbY = 29 + (optScroll * (trackH - thumbH)) / maxScroll;
                optRect(fb, 227, 29, 2, trackH, 4);
                optRect(fb, 227, thumbY, 2, thumbH, 12);
            }
            optDrawOptionFooter(fb, cursor);
        }
        else
        {
            for (i = 0; i < visible; i++)
            {
                if (dirtyNow & (1u << i))
                    optDrawOptionRow(fb, i, optScroll + i, (optScroll + i) == cursor, TRUE);
            }
            if (dirtyNow & OPT_DIRTY_FOOTER)
                optDrawOptionFooter(fb, cursor);
        }
    }
    else
    {
        /* Sound Test / Jukebox UI */
        char num[8];
        optFrame(fb, 8, 25, 224, 108, 3, 4, 12);
        optText(fb, 16, 32, stMode == 0 ? "> BGM JUKEBOX" : "  BGM JUKEBOX", stMode == 0 ? 8 : 11, 4);
        optText(fb, 132, 32, stMode == 1 ? "> SFX / VOICE" : "  SFX / VOICE", stMode == 1 ? 8 : 11, 4);
        optRect(fb, 14, 43, 212, 1, 12);

        if (stMode == 0)
        {
            int start = bgmIdx - 3;
            if (start < 0) start = 0;
            if (start > BGM_LIST_COUNT - 7) start = BGM_LIST_COUNT - 7;
            for (i = 0; i < 7 && start + i < BGM_LIST_COUNT; i++)
            {
                int idx = start + i;
                int ry = 48 + i * 11;
                bool32 sel = (idx == bgmIdx);
                if (sel)
                    optRect(fb, 11, ry - 1, 218, 10, 5);
                optFormatNum(num, sBgmList[idx].id);
                optText(fb, 16, ry, num, sel ? 8 : 11, 4);
                optText(fb, 40, ry, sBgmList[idx].name, sel ? 6 : 9, 4);
                if (playingId == sBgmList[idx].id)
                    optText(fb, 216, ry, "+", 10, 4);
            }
        }
        else
        {
            optText(fb, 24, 58, "SFX / VOICE ID:", 6, 4);
            optFormatNum(num, sfxId);
            optFrame(fb, 124, 53, 56, 17, 5, 4, 8);
            optText(fb, 130, 58, "<", 8, 4);
            optText(fb, 144, 58, num, 6, 4);
            optText(fb, 168, 58, ">", 8, 4);
            optText(fb, 24, 84, "LEFT/RIGHT: +/-1", 6, 4);
            optText(fb, 24, 96, "UP/DOWN: +/-10", 6, 4);
            optText(fb, 24, 108, "A: PLAY  B: STOP", 6, 4);
        }

        /* Footer legend + tempo badge */
        optFrame(fb, 8, 136, 224, 18, 3, 4, 12);
        optText(fb, 12, 142, stMode == 0 ? "A:PLAY B:STOP SEL:TMP ST:SFX" : "A:PLAY B:STOP SEL:TMP ST:BGM", 6, 4);
        optText(fb, 198, 142, fastTempo ? "FAST" : "NORM", fastTempo ? 8 : 10, 4);
    }

    pageDirty[0] |= dirtyNow;
    pageDirty[1] |= dirtyNow;
    blitMask = pageDirty[backPage];
    if (blitMask & OPT_DIRTY_TABS)
    {
        optBlitBand(dst, OPT_SHADOW_Y0, OPT_SHADOW_H);
    }
    else if (blitMask & OPT_DIRTY_FULL)
    {
        optBlitBand(dst, 25, 129);
    }
    else
    {
        for (i = 0; i < OPT_VISIBLE_ROWS; i++)
        {
            if (blitMask & (1u << i))
                optBlitBand(dst, 28 + i * 10, 10);
        }
        if (blitMask & OPT_DIRTY_FOOTER)
            optBlitBand(dst, 136, 18);
    }
    pageDirty[backPage] = 0;
    sOptPageReady = 1;
}

static void optStopSfxPlayers(void)
{
    u32 i, count = (u32)gNumMusicPlayers;
    for (i = 1; i < count; i++)
        m4aMPlayStop(gMPlayTable[i].info);
}

static bool32 optAnyAudioPlaying(void)
{
    u32 i, count = (u32)gNumMusicPlayers;
    for (i = 0; i < count; i++)
    {
        struct MusicPlayerInfo* info = gMPlayTable[i].info;
        if ((info->status & MUSICPLAYER_STATUS_TRACK) &&
            !(info->status & MUSICPLAYER_STATUS_PAUSE))
            return TRUE;
    }
    return FALSE;
}

bool32 ringOptions_main(void)
{
    extern u16 gKeyTriggerBuf[8], gKeyRepeatTriggerBuf[8];
    int tab = 0;
    int cursor = 0;
    int optScroll = 0;
    int bgmIdx = 2; /* MAIN MENU */
    int sfxId = 141;
    int stMode = 0; /* 0 = BGM, 1 = SFX */
    int playingId = SONG_MENU;
    bool32 fastTempo = FALSE;
    bool32 dirty = FALSE;
    u32 dirtyMask = 0;
    u32 pageDirty[2] = { 0, 0 };

    ringSettings_ensureInit();
    scene_setVBlankFunc(0);
    DmaStop(0);
    vcount_reset();
    oam_init();
    REG_DISPCNT = DISPCNT_FORCED_BLANK;
    REG_BLDCNT = 0;
    REG_BLDY = 0;
    REG_BG2PA = 0x100;
    REG_BG2PB = 0;
    REG_BG2PC = 0;
    REG_BG2PD = 0x100;
    REG_BG2X = 0;
    REG_BG2Y = 0;
    ring_transformPalette(sOptPalette, (u16*)PLTT, 16);
    optInitStaticBg();
    sOptPageReady = 0;
    REG_DISPCNT = DISPCNT_FORCED_BLANK | DISPCNT_MODE_4 | DISPCNT_BG2_ON;
    /* Render initial frame into back buffer (page 1) while display is still blanked,
     * then wait for VBlank before unblanking onto page 1 so Title VRAM never flashes. */
    optDrawFrame(tab, cursor, optScroll, bgmIdx, sfxId, stMode, fastTempo, playingId,
                 OPT_DIRTY_TABS | OPT_DIRTY_FULL, pageDirty);
    /* Mirror initial full screen onto page 0 as well so incremental updates work immediately on both pages. */
    optBlitBand((u16*)VRAM, OPT_SHADOW_Y0, OPT_SHADOW_H);
    pageDirty[0] = 0;
    pageDirty[1] = 0;
    sOptPageReady = 0;
    VBlankIntrWait();
    REG_DISPCNT = DISPCNT_MODE_4 | DISPCNT_BG2_ON | 0x10;
    scene_setVBlankFunc(optVblank);
    m4aSongNumStartOrChange(SONG_MENU);

    while (1)
    {
        u16 trig, rep;
        if (dirtyMask)
        {
            optDrawFrame(tab, cursor, optScroll, bgmIdx, sfxId, stMode, fastTempo, playingId,
                         dirtyMask, pageDirty);
            dirtyMask = 0;
        }
        main_frameProc();
        trig = gKeyTriggerBuf[0];
        rep = gKeyRepeatTriggerBuf[0];

        if (trig & (L_BUTTON | R_BUTTON))
        {
            tab ^= 1;
            dirtyMask |= OPT_DIRTY_TABS | OPT_DIRTY_FULL;
            m4aSongNumStart(0x93);
        }
        else if (tab == 0)
        {
            if (rep & (DPAD_UP | DPAD_DOWN))
            {
                int prevCursor = cursor;
                int prevScroll = optScroll;
                if (rep & DPAD_UP)
                    cursor = (cursor > 0) ? cursor - 1 : OPT_ROW_COUNT - 1;
                else
                    cursor = (cursor + 1 < OPT_ROW_COUNT) ? cursor + 1 : 0;
                if (cursor < optScroll)
                    optScroll = cursor;
                else if (cursor >= optScroll + OPT_VISIBLE_ROWS)
                    optScroll = cursor - OPT_VISIBLE_ROWS + 1;
                if (optScroll != prevScroll)
                    dirtyMask |= OPT_DIRTY_FULL;
                else
                    dirtyMask |= (1u << (prevCursor - optScroll)) | (1u << (cursor - optScroll)) | OPT_DIRTY_FOOTER;
                m4aSongNumStart(SONG_141);
            }
            else if (trig & (DPAD_LEFT | DPAD_RIGHT | A_BUTTON))
            {
                int dir = (trig & DPAD_LEFT) ? -1 : 1;
                optToggleRow(cursor, dir, playingId, fastTempo);
                dirty = TRUE;
                dirtyMask |= (1u << (cursor - optScroll));
                m4aSongNumStart(SONG_142);
            }
            else if (trig & B_BUTTON)
            {
                m4aSongNumStart(0x90);
                break;
            }
        }
        else
        {
            if (trig & START_BUTTON)
            {
                stMode ^= 1;
                dirtyMask |= OPT_DIRTY_FULL;
                m4aSongNumStart(SONG_141);
            }
            else if (trig & SELECT_BUTTON)
            {
                fastTempo = !fastTempo;
                dirtyMask |= OPT_DIRTY_FULL;
                if (playingId >= 0)
                    m4aMPlayTempoControl(gMPlayTable[gSongTable[playingId].ms].info, fastTempo ? 320 : 256);
                else
                    m4aMPlayTempoControl(gMPlayTable[0].info, fastTempo ? 320 : 256);
                m4aSongNumStart(SONG_141);
            }
            else if (stMode == 0)
            {
                if (rep & DPAD_UP)
                {
                    bgmIdx = (bgmIdx > 0) ? bgmIdx - 1 : BGM_LIST_COUNT - 1;
                    dirtyMask |= OPT_DIRTY_FULL;
                    m4aSongNumStart(SONG_141);
                }
                else if (rep & DPAD_DOWN)
                {
                    bgmIdx = (bgmIdx + 1 < BGM_LIST_COUNT) ? bgmIdx + 1 : 0;
                    dirtyMask |= OPT_DIRTY_FULL;
                    m4aSongNumStart(SONG_141);
                }
                else if (rep & DPAD_LEFT)
                {
                    bgmIdx -= 5;
                    if (bgmIdx < 0) bgmIdx += BGM_LIST_COUNT;
                    dirtyMask |= OPT_DIRTY_FULL;
                    m4aSongNumStart(SONG_141);
                }
                else if (rep & DPAD_RIGHT)
                {
                    bgmIdx += 5;
                    if (bgmIdx >= BGM_LIST_COUNT) bgmIdx -= BGM_LIST_COUNT;
                    dirtyMask |= OPT_DIRTY_FULL;
                    m4aSongNumStart(SONG_141);
                }
                else if (trig & A_BUTTON)
                {
                    playingId = sBgmList[bgmIdx].id;
                    dirtyMask |= OPT_DIRTY_FULL;
                    m4aMPlayAllStop();
                    m4aSongNumStart((u16)playingId);
                    m4aMPlayTempoControl(gMPlayTable[gSongTable[playingId].ms].info, fastTempo ? 320 : 256);
                }
                else if (trig & B_BUTTON)
                {
                    if (optAnyAudioPlaying())
                    {
                        m4aMPlayAllStop();
                        playingId = -1;
                        dirtyMask |= OPT_DIRTY_FULL;
                    }
                    else
                    {
                        m4aSongNumStart(0x90);
                        break;
                    }
                }
            }
            else
            {
                if (rep & DPAD_LEFT) { sfxId = (sfxId > 70) ? sfxId - 1 : 402; dirtyMask |= OPT_DIRTY_FULL; }
                else if (rep & DPAD_RIGHT) { sfxId = (sfxId < 402) ? sfxId + 1 : 70; dirtyMask |= OPT_DIRTY_FULL; }
                else if (rep & DPAD_UP) { sfxId = (sfxId + 10 <= 402) ? sfxId + 10 : 70; dirtyMask |= OPT_DIRTY_FULL; }
                else if (rep & DPAD_DOWN) { sfxId = (sfxId - 10 >= 70) ? sfxId - 10 : 402; dirtyMask |= OPT_DIRTY_FULL; }
                else if (trig & A_BUTTON)
                {
                    optStopSfxPlayers();
                    m4aSongNumStart((u16)sfxId);
                }
                else if (trig & B_BUTTON)
                {
                    if (optAnyAudioPlaying())
                    {
                        m4aMPlayAllStop();
                        playingId = -1;
                        dirtyMask |= OPT_DIRTY_FULL;
                    }
                    else
                    {
                        m4aSongNumStart(0x90);
                        break;
                    }
                }
            }
        }
    }

    {
        int fade;
        m4aMPlayTempoControl(gMPlayTable[0].info, 256);
        REG_BLDCNT = 0x00FF; /* fade all layers + backdrop to black */
        for (fade = 0; fade <= 16; fade++)
        {
            REG_BLDY = fade;
            main_frameProc();
        }
    }
    m4aMPlayAllStop();
    if (dirty)
        ringSettings_save();
    scene_setVBlankFunc(0);
    REG_DISPCNT = DISPCNT_FORCED_BLANK;
    REG_BLDCNT = 0;
    REG_BLDY = 0;
    CpuFastFill(0, (void*)VRAM, 0x14000);
    m4aSoundMain();
    scene_setMainFunc(title_main);
    return TRUE;
}
#endif
