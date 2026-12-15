#include "common.h"
#ifdef MKSC_RING
#include "libunk/irq.h"
#include "ringColor.h"

/* Stored in normal EWRAM/BSS via ringColor.o; zero IWRAM cost. */
u8 ring_colorProfile;
u8 ring_identityPalettePatched;

#include "ringGbpLogo.h"

/* SWI 0x0D (GetBiosChecksum): returns 0xBAAE187F on GBA/SP/Micro/GBP and
 * 0xBAAE1880 on Nintendo DS / DS Lite GBA mode. */
static u32 ring_getBiosChecksum(void)
{
    register u32 r0 asm("r0");
    asm volatile("swi 0x0D" : "=r"(r0) : : "r1", "r2", "r3", "lr");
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

extern const u16 ring_colorLutGBP[32768];
extern const u16 ring_colorLutDS[32768];

static inline const u16* activeLut(void)
{
    if (ring_colorProfile == RING_COLOR_GBP)
        return ring_colorLutGBP;
    if (ring_colorProfile == RING_COLOR_DS)
        return ring_colorLutDS;
    return 0;
}

u16 ring_mapColor(u16 rgb555)
{
    const u16* lut = activeLut();
    return lut ? lut[rgb555 & 0x7FFFu] : rgb555;
}

void ring_transformPalette(const u16* src, u16* dst, u32 count)
{
    const u16* lut = activeLut();
    u32 i;
    if (!lut)
    {
        CpuFastCopy(src, dst, count * sizeof(u16));
        return;
    }
    for (i = 0; i < count; i++)
        dst[i] = lut[src[i] & 0x7FFFu];
}

extern u32 ring_prevSrcPalette[256];
static u32 sHwPalette32[256];
static bool8 sHwPaletteReady;
static bool8 sPrevPaletteValid;

static void updateHwPalette(const u16* src, u32 bytes)
{
    const u16* lut = activeLut();
    const u32* src32 = (const u32*)src;
    u32 words = bytes >> 2;
    u32 i;
    if (!lut)
        return;
    if (!sPrevPaletteValid)
    {
        for (i = 0; i < words; i++)
        {
            u32 w = src32[i];
            ring_prevSrcPalette[i] = w;
            sHwPalette32[i] = (u32)lut[w & 0x7FFFu] | ((u32)lut[(w >> 16) & 0x7FFFu] << 16);
        }
        sPrevPaletteValid = TRUE;
        return;
    }
    {
        const u32* s = src32;
        u32* p = ring_prevSrcPalette;
        u32* d = sHwPalette32;
        u32* end = p + (words & ~3u);
        while (p < end)
        {
            u32 s0 = s[0], s1 = s[1], s2 = s[2], s3 = s[3];
            u32 p0 = p[0], p1 = p[1], p2 = p[2], p3 = p[3];
            if (((s0 ^ p0) | (s1 ^ p1) | (s2 ^ p2) | (s3 ^ p3)) != 0)
            {
                if (s0 != p0) { p[0] = s0; d[0] = (u32)lut[s0 & 0x7FFFu] | ((u32)lut[(s0 >> 16) & 0x7FFFu] << 16); }
                if (s1 != p1) { p[1] = s1; d[1] = (u32)lut[s1 & 0x7FFFu] | ((u32)lut[(s1 >> 16) & 0x7FFFu] << 16); }
                if (s2 != p2) { p[2] = s2; d[2] = (u32)lut[s2 & 0x7FFFu] | ((u32)lut[(s2 >> 16) & 0x7FFFu] << 16); }
                if (s3 != p3) { p[3] = s3; d[3] = (u32)lut[s3 & 0x7FFFu] | ((u32)lut[(s3 >> 16) & 0x7FFFu] << 16); }
            }
            s += 4;
            p += 4;
            d += 4;
        }
        for (i = words & ~3u; i < words; i++)
        {
            u32 w = src32[i];
            if (w != ring_prevSrcPalette[i])
            {
                ring_prevSrcPalette[i] = w;
                sHwPalette32[i] = (u32)lut[w & 0x7FFFu] | ((u32)lut[(w >> 16) & 0x7FFFu] << 16);
            }
        }
    }
}

void ring_preparePaletteHw(const u16* src, u32 bytes)
{
    if (ring_colorProfile == RING_COLOR_AGB)
    {
        sHwPaletteReady = FALSE;
        return;
    }
    updateHwPalette(src, bytes);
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
        updateHwPalette(src, bytes);
    DmaCopy16(0, sHwPalette32, PLTT, bytes);
    sHwPaletteReady = FALSE;
}
#endif
