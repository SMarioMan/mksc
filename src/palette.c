#include "common.h"
#include "palette.h"
#ifdef MKSC_RING
#include "ringColor.h"
#endif

static u16 sBuffer[2][256];
static bool32 sDirtyFlag;

u16* pltt_getBuffer(int buffer)
{
    return sBuffer[buffer];
}

void pltt_clearBuffer(void)
{
    CpuFastFill(0, sBuffer, sizeof(sBuffer));
    sDirtyFlag = TRUE;
}

void pltt_setDirtyFlag(bool32 dirty)
{
    sDirtyFlag = dirty;
}

#ifdef MKSC_RING
void pltt_prepareHwBuffer(void)
{
    if (!sDirtyFlag)
        return;
    ring_preparePaletteHw((const u16*)sBuffer, sizeof(sBuffer));
}
#endif

void pltt_copyBufferToHw(void)
{
    if (!sDirtyFlag)
        return;

#ifdef MKSC_RING
    ring_copyPaletteToHw((const u16*)sBuffer, sizeof(sBuffer));
#else
    DmaCopy16(0, sBuffer, PLTT, sizeof(sBuffer));
#endif
    sDirtyFlag = FALSE;
}
