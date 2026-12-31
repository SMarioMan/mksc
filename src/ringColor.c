#include "common.h"
#ifdef MKSC_RING
#include "libunk/irq.h"
#include "palette.h"
#include "ringColor.h"

/* Stored in normal EWRAM/BSS via ringColor.o; zero IWRAM cost. */
u8 ring_colorProfile;
u8 ring_identityPalettePatched;
u8 gRingIsGbpHardware;
static u8 sDetectedColorProfile;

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
        sDetectedColorProfile = RING_COLOR_DS;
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

    sDetectedColorProfile = gbp ? RING_COLOR_GBP : RING_COLOR_AGB;
    gRingIsGbpHardware = gbp ? 1 : 0;
    ring_colorProfile = sDetectedColorProfile;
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
static u32 sDirtyBankMask;
static bool8 sHwPaletteReady;
static bool8 sPrevPaletteValid;

void ring_setColorProfile(u8 mode)
{
    u8 target;
    if (mode == 1)
        target = RING_COLOR_AGB;
    else if (mode == 2)
        target = RING_COLOR_DS;
    else if (mode == 3)
        target = RING_COLOR_GBP;
    else
        target = sDetectedColorProfile;
    ring_colorProfile = target;
    sPrevPaletteValid = FALSE;
    sHwPaletteReady = FALSE;
    sDirtyBankMask = 0xFFFFFFFFu;
    pltt_setDirtyFlag(TRUE);
}

/* All-in-one zero-waitstate ARM palette diff + LUT updater (128 B).
 * Scans count4Minus1+1 four-word blocks backwards from (srcEnd, prevEnd, dstEnd)
 * and returns the relative dirty-bank bitmask (bit b = 8-word bank b).
 * Preconditions: startWord % 8 == 0, end4 > startWord, end4 % 4 == 0.
 * Uses pop + bx lr for strict ARMv4T Thumb interworking. */
static u32 ring_updateHwPaletteARM(
    const u32* srcEnd, u32* prevEnd, u32* dstEnd, const u16* lut, u32 count4Minus1)
    __attribute__((section(".ring_irq"), target("arm"), naked, noinline));
static u32 ring_updateHwPaletteARM(
    const u32* srcEnd, u32* prevEnd, u32* dstEnd, const u16* lut, u32 count4Minus1)
{
    asm volatile(
        "push {r4-r11, lr}\n"
        "ldr lr, [sp, #36]\n"
        "mov r11, #0\n"
        "1:\n"
        "ldmdb r0!, {r4-r7}\n"
        "ldmdb r1!, {r8-r10, r12}\n"
        "sub r2, r2, #16\n"
        "cmp r4, r8\n"
        "cmpeq r5, r9\n"
        "cmpeq r6, r10\n"
        "cmpeq r7, r12\n"
        "bne 3f\n"
        "2:\n"
        "subs lr, lr, #1\n"
        "bpl 1b\n"
        "mov r0, r11\n"
        "pop {r4-r11, lr}\n"
        "bx lr\n"
        "3:\n"
        "mov r5, lr, lsr #1\n"
        "mov r6, #1\n"
        "orr r11, r11, r6, lsl r5\n"
        "mov r12, #14\n"
        "4:\n"
        "ldrh r4, [r0, r12]\n"
        "ldrh r5, [r1, r12]\n"
        "cmp r4, r5\n"
        "beq 5f\n"
        "strh r4, [r1, r12]\n"
        "mov r4, r4, lsl #17\n"
        "mov r4, r4, lsr #16\n"
        "ldrh r6, [r3, r4]\n"
        "strh r6, [r2, r12]\n"
        "5:\n"
        "subs r12, r12, #2\n"
        "bpl 4b\n"
        "b 2b\n"
    );
}

static void updateHwPaletteRange(const u32* src32, const u16* lut, u32 startWord, u32 endWord)
{
    u32 end4 = endWord & ~3u;
    u32 dirty = sDirtyBankMask;
    u32 i;
    if (startWord < end4)
    {
        u32 count4 = (end4 - startWord) >> 2;
        dirty |= ring_updateHwPaletteARM(
            src32 + end4, ring_prevSrcPalette + end4,
            sHwPalette32 + end4, lut, count4 - 1u) << (startWord >> 3);
    }
    for (i = end4; i < endWord; i++)
    {
        u32 w = src32[i];
        if (w != ring_prevSrcPalette[i])
        {
            ring_prevSrcPalette[i] = w;
            sHwPalette32[i] = (u32)lut[w & 0x7FFFu] | ((u32)lut[(w >> 16) & 0x7FFFu] << 16);
            dirty |= 1u << (i >> 3);
        }
    }
    sDirtyBankMask = dirty;
}

static void updateHwPalette(const u16* src, u32 bytes, u8 halfMask)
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
        sDirtyBankMask = 0xFFFFFFFFu;
        return;
    }
    if (words == 256u)
    {
        if (halfMask & 1u)
            updateHwPaletteRange(src32, lut, 0u, 128u);
        if (halfMask & 2u)
            updateHwPaletteRange(src32, lut, 128u, 256u);
    }
    else
    {
        updateHwPaletteRange(src32, lut, 0u, words);
    }
}

void ring_preparePaletteHw(const u16* src, u32 bytes, u8 halfMask)
{
    if (ring_colorProfile == RING_COLOR_AGB)
    {
        sHwPaletteReady = FALSE;
        return;
    }
    updateHwPalette(src, bytes, halfMask);
    sHwPaletteReady = TRUE;
}

void ring_copyPaletteToHw(const u16* src, u32 bytes, u8 halfMask)
{
    extern void ring_pollUartInVblank(void);
    const u8* s;
    u8* d = (u8*)PLTT;
    u32 offset;
    if (ring_colorProfile == RING_COLOR_AGB)
    {
        u32 start = 0, end = bytes;
        if (bytes == 1024u)
        {
            if (halfMask == 1u) end = 512u;
            else if (halfMask == 2u) start = 512u;
        }
        s = (const u8*)src;
        for (offset = start; offset < end; offset += 256u)
        {
            u32 chunk = end - offset;
            if (chunk > 256u) chunk = 256u;
            DmaCopy32(0, s + offset, d + offset, chunk);
            ring_pollUartInVblank();
        }
        return;
    }
    if (!sHwPaletteReady)
    {
        ring_pollUartInVblank();
        updateHwPalette(src, bytes, halfMask);
        ring_pollUartInVblank();
    }
    s = (const u8*)sHwPalette32;
    sHwPaletteReady = FALSE;
    {
        u32 mask = sDirtyBankMask;
        u32 bank = 0;
        sDirtyBankMask = 0;
        while (mask)
        {
            u32 runStart, runBanks = 0;
            while (!(mask & 1u)) { mask >>= 1; bank++; }
            runStart = bank;
            while ((mask & 1u) && runBanks < 8u) { mask >>= 1; bank++; runBanks++; }
            offset = runStart << 5;
            if (offset < bytes)
            {
                u32 chunk = runBanks << 5;
                if (offset + chunk > bytes) chunk = bytes - offset;
                DmaCopy32(0, s + offset, d + offset, chunk);
                ring_pollUartInVblank();
            }
        }
    }
}
#endif
