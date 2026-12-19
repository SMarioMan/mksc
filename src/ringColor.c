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

static const u32* ring_scanPaletteDiffARM(const u32* src, const u32* prev, const u32* end)
    __attribute__((section(".ring_irq"), target("arm"), noinline));
static const u32* ring_scanPaletteDiffARM(const u32* src, const u32* prev, const u32* end)
{
    const u32* cur = src;
    asm volatile(
        "1:\n"
        "ldmia %0!, {r4-r7}\n"
        "ldmia %1!, {r8-r11}\n"
        "eors r12, r4, r8\n"
        "eoreqs r12, r5, r9\n"
        "eoreqs r12, r6, r10\n"
        "eoreqs r12, r7, r11\n"
        "subne %0, %0, #16\n"
        "bne 2f\n"
        "cmp %0, %2\n"
        "blo 1b\n"
        "2:\n"
        : "+r"(cur), "+r"(prev)
        : "r"(end)
        : "r4", "r5", "r6", "r7", "r8", "r9", "r10", "r11", "r12", "cc", "memory"
    );
    return cur;
}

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
        const u32* end = src32 + (words & ~3u);
        while (s < end)
        {
            u32 idx;
            u32* p;
            u32* d;
            s = ring_scanPaletteDiffARM(s, ring_prevSrcPalette + (u32)(s - src32), end);
            if (s >= end)
                break;
            idx = (u32)(s - src32);
            p = ring_prevSrcPalette + idx;
            d = sHwPalette32 + idx;
            for (i = 0; i < 4; i++)
            {
                u32 w = s[i];
                if (w != p[i])
                {
                    p[i] = w;
                    d[i] = (u32)lut[w & 0x7FFFu] | ((u32)lut[(w >> 16) & 0x7FFFu] << 16);
                }
            }
            s += 4;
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
    const u8* s;
    u8* d = (u8*)PLTT;
    u32 offset;
    if (ring_colorProfile == RING_COLOR_AGB)
    {
        s = (const u8*)src;
    }
    else
    {
        if (!sHwPaletteReady)
            updateHwPalette(src, bytes);
        s = (const u8*)sHwPalette32;
        sHwPaletteReady = FALSE;
    }
    for (offset = 0; offset < bytes; offset += 256)
    {
        u32 chunk = bytes - offset;
        if (chunk > 256) chunk = 256;
        DmaCopy32(0, s + offset, d + offset, chunk);
    }
}
#endif
