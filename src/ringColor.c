#include "common.h"
#ifdef MKSC_RING
#include "libunk/irq.h"
#include "ringColor.h"

/* Stored in normal EWRAM/BSS via ringColor.o; zero IWRAM cost. */
u8 ring_colorProfile;

/* DS / DS Lite backlit LCD tables: gamma 2.55 -> 2.20, Q8 linear input (0..256). */
static const u16 sLinDS[32] = {
    0, 0, 0, 1, 1, 2, 4, 6,
    8, 11, 14, 18, 23, 28, 34, 40,
    47, 55, 64, 73, 84, 95, 107, 120,
    133, 148, 163, 180, 197, 216, 235, 256,
};
static const u8 sEncDS[257] = {
    0, 2, 3, 4, 5, 5, 6, 6, 6, 7, 7, 7, 8, 8, 8, 9,
    9, 9, 9, 10, 10, 10, 10, 10, 11, 11, 11, 11, 11, 12, 12, 12,
    12, 12, 12, 13, 13, 13, 13, 13, 13, 13, 14, 14, 14, 14, 14, 14,
    14, 15, 15, 15, 15, 15, 15, 15, 16, 16, 16, 16, 16, 16, 16, 16,
    17, 17, 17, 17, 17, 17, 17, 17, 17, 18, 18, 18, 18, 18, 18, 18,
    18, 18, 18, 19, 19, 19, 19, 19, 19, 19, 19, 19, 19, 20, 20, 20,
    20, 20, 20, 20, 20, 20, 20, 20, 21, 21, 21, 21, 21, 21, 21, 21,
    21, 21, 21, 22, 22, 22, 22, 22, 22, 22, 22, 22, 22, 22, 22, 23,
    23, 23, 23, 23, 23, 23, 23, 23, 23, 23, 23, 23, 24, 24, 24, 24,
    24, 24, 24, 24, 24, 24, 24, 24, 24, 25, 25, 25, 25, 25, 25, 25,
    25, 25, 25, 25, 25, 25, 25, 26, 26, 26, 26, 26, 26, 26, 26, 26,
    26, 26, 26, 26, 26, 26, 27, 27, 27, 27, 27, 27, 27, 27, 27, 27,
    27, 27, 27, 27, 27, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28,
    28, 28, 28, 28, 28, 29, 29, 29, 29, 29, 29, 29, 29, 29, 29, 29,
    29, 29, 29, 29, 29, 29, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30,
    30, 30, 30, 30, 30, 30, 30, 30, 31, 31, 31, 31, 31, 31, 31, 31,
    31,
};

/* Game Boy Player / sRGB monitor tables: gamma 2.75 -> 2.20, Q8 linear input (0..256). */
static const u16 sLinGBP[32] = {
    0, 0, 0, 0, 1, 2, 3, 4,
    6, 8, 11, 15, 18, 23, 28, 34,
    41, 48, 56, 65, 75, 86, 98, 110,
    124, 139, 155, 172, 190, 209, 229, 251,
};
static const u8 sEncGBP[257] = {
    0, 2, 3, 4, 5, 5, 6, 6, 6, 7, 7, 7, 8, 8, 8, 9,
    9, 9, 9, 10, 10, 10, 10, 10, 11, 11, 11, 11, 11, 12, 12, 12,
    12, 12, 12, 13, 13, 13, 13, 13, 13, 13, 14, 14, 14, 14, 14, 14,
    14, 15, 15, 15, 15, 15, 15, 15, 16, 16, 16, 16, 16, 16, 16, 16,
    17, 17, 17, 17, 17, 17, 17, 17, 17, 18, 18, 18, 18, 18, 18, 18,
    18, 18, 18, 19, 19, 19, 19, 19, 19, 19, 19, 19, 19, 20, 20, 20,
    20, 20, 20, 20, 20, 20, 20, 20, 21, 21, 21, 21, 21, 21, 21, 21,
    21, 21, 21, 22, 22, 22, 22, 22, 22, 22, 22, 22, 22, 22, 22, 23,
    23, 23, 23, 23, 23, 23, 23, 23, 23, 23, 23, 23, 24, 24, 24, 24,
    24, 24, 24, 24, 24, 24, 24, 24, 24, 25, 25, 25, 25, 25, 25, 25,
    25, 25, 25, 25, 25, 25, 25, 26, 26, 26, 26, 26, 26, 26, 26, 26,
    26, 26, 26, 26, 26, 26, 27, 27, 27, 27, 27, 27, 27, 27, 27, 27,
    27, 27, 27, 27, 27, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28,
    28, 28, 28, 28, 28, 29, 29, 29, 29, 29, 29, 29, 29, 29, 29, 29,
    29, 29, 29, 29, 29, 29, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30,
    30, 30, 30, 30, 30, 30, 30, 30, 31, 31, 31, 31, 31, 31, 31, 31,
    31,
};

/* Official Game Boy Player recognition palette (128 bytes at 0x05000000). */
static const u8 sGbpLogoPalette[128] = {
    0xDF, 0xFF, 0x0C, 0x64, 0x0C, 0xE4, 0x2D, 0xE4, 0x4E, 0x64, 0x4E, 0xE4, 0x6E, 0xE4, 0xAF, 0x68,
    0xB0, 0xE8, 0xD0, 0x68, 0xF0, 0x68, 0x11, 0x69, 0x11, 0xE9, 0x32, 0x6D, 0x32, 0xED, 0x73, 0xED,
    0x93, 0x6D, 0x94, 0xED, 0xB4, 0x6D, 0xD5, 0xF1, 0xF5, 0x71, 0xF6, 0xF1, 0x16, 0x72, 0x57, 0x72,
    0x57, 0xF6, 0x78, 0x76, 0x78, 0xF6, 0x99, 0xF6, 0xB9, 0xF6, 0xD9, 0x76, 0xDA, 0xF6, 0x1B, 0x7B,
    0x1B, 0xFB, 0x3C, 0xFB, 0x5C, 0x7B, 0x7D, 0x7B, 0x7D, 0xFF, 0x9D, 0x7F, 0xBE, 0x7F, 0xFF, 0x7F,
    0x2D, 0x64, 0x8E, 0x64, 0x8F, 0xE8, 0xF1, 0xE8, 0x52, 0x6D, 0x73, 0x6D, 0xB4, 0xF1, 0x16, 0xF2,
    0x37, 0x72, 0x98, 0x76, 0xFA, 0x7A, 0xFA, 0xFA, 0x5C, 0xFB, 0xBE, 0xFF, 0xDE, 0x7F, 0xFF, 0xFF,
    0xFF, 0xFF, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00
};

/* SWI 0x0D (GetBiosChecksum): returns 0xBAAE187F on GBA/SP/Micro/GBP and
 * 0xBAAE1880 on Nintendo DS / DS Lite GBA mode. */
static u32 ring_getBiosChecksum(void)
{
    register u32 r0 asm("r0");
    asm volatile("swi 0x0D0000" : "=r"(r0) : : "r1", "r2", "r3", "lr");
    return r0;
}

void ring_detectHardwareColorProfile(void)
{
    u32 i;
    bool32 gbp = FALSE;
    u16 savedDispcnt = REG_DISPCNT;
    u16 savedIme = REG_IME;
    u16 savedIe = REG_IE;
    u16 savedDispstat = REG_DISPSTAT;

    REG_DISPCNT = DISPCNT_FORCED_BLANK;
    REG_IME = 0;
    REG_DISPSTAT |= DISPSTAT_VBLANK_INTR;
    REG_IE |= IRQ_MASK_VBLANK;
    REG_IME = 1;

    /* Populate the GBP detection signature in BG palette + VRAM 0x06008000..0x0600BFFF
     * (uint16_t vram[0x4000], 0x4000 bytes). The trailing word 0xC588E3DC produces the
     * exact MurmurHash3 0xEEDA6963 checked by mGBA GBASIOPlayerCheckScreen. */
    CpuFastFill(0, (void*)(VRAM + 0x8000), 0x4000);
    *(vu32*)(VRAM + 0xBFFC) = 0xC588E3DC;
    CpuCopy16(sGbpLogoPalette, (void*)PLTT, sizeof(sGbpLogoPalette));

    for (i = 0; i < 6; i++)
    {
        VBlankIntrWait();
        if (((~REG_KEYINPUT) & 0x00F0) == 0x00F0)
        {
            gbp = TRUE;
            break;
        }
    }

    /* Clear signature immediately so GBP releases its temporary key callback
     * on the next VBlank before any title input is sampled. */
    CpuFastFill(0, (void*)(VRAM + 0x8000), 0x4000);
    CpuFastFill(0, (void*)PLTT, sizeof(sGbpLogoPalette));
    VBlankIntrWait();

    REG_IME = 0;
    REG_DISPSTAT = savedDispstat;
    REG_IE = savedIe;
    REG_DISPCNT = savedDispcnt;
    REG_IME = savedIme;

    if (gbp)
        ring_colorProfile = RING_COLOR_GBP;
    else if (ring_getBiosChecksum() == 0xBAAE1880)
        ring_colorProfile = RING_COLOR_DS;
    else
        ring_colorProfile = RING_COLOR_AGB;
}

/* Non-negative row-sum-1 shift-add matrices guarantee 0 <= ro, go, bo <= 256
 * with zero clamping and zero multiply instructions in ARM mode. */
static inline u16 mapGBP(u16 c)
{
    u32 r, g, b, ro, go, bo;
    if (!c) return 0;
    r = sLinGBP[c & 31];
    g = sLinGBP[(c >> 5) & 31];
    b = sLinGBP[(c >> 10) & 31];
    /* R = (27*r + 5*g + 16) >> 5; G = (5*r + 54*g + 5*b + 32) >> 6; B = (5*r + 9*g + 50*b + 32) >> 6 */
    ro = ((r << 5) - (r << 2) - r + (g << 2) + g + 16) >> 5;
    go = ((r << 2) + r + (g << 6) - (g << 3) - (g << 1) + (b << 2) + b + 32) >> 6;
    bo = ((r << 2) + r + (g << 3) + g + (b << 6) - (b << 4) + (b << 1) + 32) >> 6;
    return (u16)(sEncGBP[ro] | (sEncGBP[go] << 5) | (sEncGBP[bo] << 10));
}

static inline u16 mapDS(u16 c)
{
    u32 r, g, b, ro, go, bo;
    if (!c) return 0;
    r = sLinDS[c & 31];
    g = sLinDS[(c >> 5) & 31];
    b = sLinDS[(c >> 10) & 31];
    /* R = (28*r + 4*g + 16) >> 5; G = (2*r + 30*g + 16) >> 5; B = (2*r + 4*g + 26*b + 16) >> 5 */
    ro = ((r << 5) - (r << 2) + (g << 2) + 16) >> 5;
    go = ((r << 1) + (g << 5) - (g << 1) + 16) >> 5;
    bo = ((r << 1) + (g << 2) + (b << 5) - (b << 2) - (b << 1) + 16) >> 5;
    return (u16)(sEncDS[ro] | (sEncDS[go] << 5) | (sEncDS[bo] << 10));
}

u16 ring_mapColor(u16 rgb555)
{
    if (ring_colorProfile == RING_COLOR_GBP)
        return mapGBP(rgb555);
    if (ring_colorProfile == RING_COLOR_DS)
        return mapDS(rgb555);
    return rgb555;
}

void ring_transformPalette(const u16* src, u16* dst, u32 count)
{
    u32 i;
    if (ring_colorProfile == RING_COLOR_GBP)
    {
        for (i = 0; i < count; i++) dst[i] = mapGBP(src[i]);
    }
    else if (ring_colorProfile == RING_COLOR_DS)
    {
        for (i = 0; i < count; i++) dst[i] = mapDS(src[i]);
    }
    else
    {
        CpuFastCopy(src, dst, count * sizeof(u16));
    }
}

static u16 sHwPalette[512];
static bool8 sHwPaletteReady;

void ring_preparePaletteHw(const u16* src, u32 bytes)
{
    if (ring_colorProfile == RING_COLOR_AGB)
    {
        sHwPaletteReady = FALSE;
        return;
    }
    ring_transformPalette(src, sHwPalette, bytes >> 1);
    sHwPaletteReady = TRUE;
}

void ring_copyPaletteToHw(const u16* src, u32 bytes)
{
    if (ring_colorProfile == RING_COLOR_AGB)
    {
        DmaCopy16(0, src, PLTT, bytes);
        return;
    }
    if (!sHwPaletteReady)
        ring_transformPalette(src, sHwPalette, bytes >> 1);
    DmaCopy16(0, sHwPalette, PLTT, bytes);
    sHwPaletteReady = FALSE;
}
#endif
