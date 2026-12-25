#include "common.h"
#include "palette.h"
#ifdef MKSC_RING
#include "ringColor.h"
#endif

static u16 sBuffer[2][256];
static bool32 sDirtyFlag;
#ifdef MKSC_RING
static u8 sTouchedMask;
#endif

u16* pltt_getBuffer(int buffer)
{
#ifdef MKSC_RING
    sTouchedMask |= (u8)(1u << (buffer & 1));
#endif
    return sBuffer[buffer];
}

void pltt_clearBuffer(void)
{
    CpuFastFill(0, sBuffer, sizeof(sBuffer));
    sDirtyFlag = TRUE;
#ifdef MKSC_RING
    sTouchedMask = 3;
#endif
}

void pltt_setDirtyFlag(bool32 dirty)
{
    sDirtyFlag = dirty;
#ifdef MKSC_RING
    if (dirty && !sTouchedMask)
        sTouchedMask = 3;
#endif
}

#ifdef MKSC_RING
void pltt_prepareHwBuffer(void)
{
    if (!sDirtyFlag)
        return;
    ring_preparePaletteHw((const u16*)sBuffer, sizeof(sBuffer), sTouchedMask ? sTouchedMask : 3);
}
#endif

void pltt_copyBufferToHw(void)
{
    if (!sDirtyFlag)
        return;

#ifdef MKSC_RING
    ring_copyPaletteToHw((const u16*)sBuffer, sizeof(sBuffer), sTouchedMask ? sTouchedMask : 3);
    sTouchedMask = 0;
#else
    DmaCopy16(0, sBuffer, PLTT, sizeof(sBuffer));
#endif
    sDirtyFlag = FALSE;
}
