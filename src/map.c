#include "common.h"
#include "map.h"

static u16 sBuffer[2][1024];
static u16 sBufferDirtyMask;
static void* sBufferDestinations[2];

u16* map_getBufferPtr(int buffer)
{
    return sBuffer[buffer];
}

u16* map_getBufferPtr2d(int buffer, int x, int y)
{
    return &sBuffer[buffer][y * 32 + x];
}

void map_setBufferDestination(int buffer, void* dst)
{
    sBufferDestinations[buffer] = dst;
}

void map_clearBuffer(int buffer)
{
    CpuFastFill(0, sBuffer[buffer], sizeof(sBuffer[0]));
}

void map_setBufferDirty(u16 mask)
{
    sBufferDirtyMask |= mask;
}

void map_copyBuffersToHw(void)
{
    if (sBufferDirtyMask & MAP_MASK_BUFFER_0)
    {
#ifdef MKSC_RING
        extern void ring_pollUartInVblank(void);
        u32 offset;
        for (offset = 0; offset < sizeof(sBuffer[0]); offset += 256)
        {
            DmaCopy32(0, (const u8*)sBuffer[0] + offset, (u8*)sBufferDestinations[0] + offset, 256);
            ring_pollUartInVblank();
        }
#else
        DmaCopy32(0, sBuffer[0], sBufferDestinations[0], sizeof(sBuffer[0]));
#endif
        sBufferDirtyMask &= ~MAP_MASK_BUFFER_0;
    }

    if (sBufferDirtyMask & MAP_MASK_BUFFER_1)
    {
#ifdef MKSC_RING
        extern void ring_pollUartInVblank(void);
        u32 offset;
        for (offset = 0; offset < sizeof(sBuffer[1]); offset += 256)
        {
            DmaCopy32(0, (const u8*)sBuffer[1] + offset, (u8*)sBufferDestinations[1] + offset, 256);
            ring_pollUartInVblank();
        }
#else
        DmaCopy32(0, sBuffer[1], sBufferDestinations[1], sizeof(sBuffer[1]));
#endif
        sBufferDirtyMask &= ~MAP_MASK_BUFFER_1;
    }
}
