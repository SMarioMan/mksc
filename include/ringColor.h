#pragma once
#include "common.h"

#ifdef MKSC_RING
enum
{
    RING_COLOR_AGB = 0,
    RING_COLOR_DS = 1,
    RING_COLOR_GBP = 2
};

extern u8 ring_colorProfile;

void ring_detectHardwareColorProfile(void);
u16 ring_mapColor(u16 rgb555);
void ring_transformPalette(const u16* src, u16* dst, u32 count);
void ring_preparePaletteHw(const u16* src, u32 bytes);
void ring_copyPaletteToHw(const u16* src, u32 bytes);
void pltt_prepareHwBuffer(void);
#endif
