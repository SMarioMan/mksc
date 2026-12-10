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

#include "ringGbpLogo.h"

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
    u16 savedDispcnt, savedBg0cnt, savedBldcnt, savedMosaic;
    u16 savedIme, savedIe, savedDispstat;

    /* Nintendo DS / DS Lite cannot be a Game Boy Player; skip the GBP splash. */
    if (ring_getBiosChecksum() == 0xBAAE1880)
    {
        ring_colorProfile = RING_COLOR_DS;
        return;
    }

    savedDispcnt = REG_DISPCNT;
    savedBg0cnt = REG_BG0CNT;
    savedBldcnt = REG_BLDCNT;
    savedMosaic = REG_MOSAIC;
    savedIme = REG_IME;
    savedIe = REG_IE;
    savedDispstat = REG_DISPSTAT;

    REG_DISPCNT = DISPCNT_FORCED_BLANK;
    REG_IME = 0;
    REG_DISPSTAT |= DISPSTAT_VBLANK_INTR;
    REG_IE |= IRQ_MASK_VBLANK;
    REG_IME = 1;

    /* Render the official 240x160 44-color Game Boy Player logo in Mode 0 (BG0,
     * 8bpp, char base 2 = 0x06008000, screen base 0 = 0x06000000). This displays
     * the exact rendered RGB555 frame required by real Game Boy Player hardware
     * (Start-Up Disc & GBI) while matching mGBA's VRAM hash (0xEEDA6963). */
    CpuFastFill(0, (void*)VRAM, 0x800);
    CpuFastFill(0, (void*)(VRAM + 0x8000), 0x4000);
    LZ77UnCompVram((const u32*)sGbpLogoTilesLz, (void*)VRAM);
    LZ77UnCompVram((const u32*)sGbpLogoPixelsLz, (void*)(VRAM + 0x8000));
    CpuCopy16(sGbpLogoPalette, (void*)PLTT, sizeof(sGbpLogoPalette));

    REG_BG0CNT = 0x0088;
    REG_BG0HOFS = 0;
    REG_BG0VOFS = 0;
    REG_BLDCNT = 0;
    REG_MOSAIC = 0;
    REG_DISPCNT = DISPCNT_MODE_0 | DISPCNT_BG0_ON;

    for (i = 0; i < 45; i++)
    {
        VBlankIntrWait();
        if (((~REG_KEYINPUT) & 0x00F0) == 0x00F0)
        {
            gbp = TRUE;
            break;
        }
    }

    /* Blank and clear logo immediately so GBP / mGBA releases its temporary
     * key callback on the next VBlank before any title input is sampled. */
    REG_DISPCNT = DISPCNT_FORCED_BLANK;
    CpuFastFill(0, (void*)VRAM, 0x800);
    CpuFastFill(0, (void*)(VRAM + 0x8000), 0x4000);
    CpuFastFill(0, (void*)PLTT, sizeof(sGbpLogoPalette));
    VBlankIntrWait();

    REG_IME = 0;
    REG_BG0CNT = savedBg0cnt;
    REG_BLDCNT = savedBldcnt;
    REG_MOSAIC = savedMosaic;
    REG_DISPSTAT = savedDispstat;
    REG_IE = savedIe;
    REG_DISPCNT = savedDispcnt;
    REG_IME = savedIme;

    ring_colorProfile = gbp ? RING_COLOR_GBP : RING_COLOR_AGB;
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
