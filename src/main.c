#include "common.h"
#include "libunk/irq.h"
#include "vcount.h"
#include "scene.h"
#include "title.h"
#include "sio2.h"
#include "main.h"
#include "flashStorage.h"
#include "ringLink.h"

#ifdef MKSC_RING
#include "dmaQueue.h"
#include "ringColor.h"
#include "ringSettings.h"
#include "ringAutoDrive.h"
#define KEY_SLOTS 8
#else
#define KEY_SLOTS 4
#endif

void main_vblankHandler(void);
static void initKeys(void);
static void updateKeys(void);

extern u8 dword_81E9B1C;
extern u8 dword_81E9BCC;
extern u8 unk_203EBE0;

extern u16 sio2_sKeyBuf[KEY_SLOTS];
extern u16 gKeyRepeatTriggerBuf[KEY_SLOTS];
extern u16 gKeyTriggerBuf[KEY_SLOTS];
extern u16 gKeyBuf[KEY_SLOTS];

static s16 sKeyRepeatCounters[KEY_SLOTS];

static u32 sRandom;
static int sFrameCounter;

void AgbMain(void)
{
    IrqHandler vblankFunc;
    IrqHandler vcountFunc;
    SceneState* sceneState = &gSceneState;

    irq_disableIme();
    REG_DISPCNT |= DISPCNT_FORCED_BLANK;
    REG_WAITCNT = WAITCNT_SRAM_4 | WAITCNT_WS0_N_3 | WAITCNT_WS0_S_1 | WAITCNT_WS1_N_4 | WAITCNT_WS1_S_1 |
                  WAITCNT_WS2_N_4 | WAITCNT_WS2_S_1 | WAITCNT_PHI_OUT_NONE | WAITCNT_PREFETCH_ENABLE | WAITCNT_AGB;
    DMA_FILL(3, 0, EWRAM_START, EWRAM_END - EWRAM_START, 32);
    DMA_FILL(3, 0, IWRAM_START, 0x7E00, 32);
#ifdef MKSC_RING
    ring_initCode();
#endif
    DMA_FILL(3, 0, VRAM, VRAM_SIZE, 16);
    DMA_FILL(3, 0, OAM, OAM_SIZE, 32);
    DMA_FILL(3, 0, PLTT, PLTT_SIZE, 16);
    DmaCopy16(3, &dword_81E9B1C, &unk_203EBE0, (int)((u32)&dword_81E9BCC - (u32)&dword_81E9B1C));
    main_configureIoRegs(0, 0);
    sceneState->field14 = 0;
    initKeys();
    REG_TM0CNT = 0;
    DmaStop(1);
    m4aSoundInit();
    irq_init();
    REG_IE = 0;
    REG_IF = -1;
    REG_DISPSTAT = 24;
    irq_updateMask(IRQ_UPDATE_MODE_SET, IRQ_MASK_VBLANK | IRQ_MASK_IME);
    irq_updateMask(IRQ_UPDATE_MODE_OR, IRQ_MASK_CARTRIDGE | IRQ_MASK_IME);
    vblankFunc = main_vblankHandler;
    if (!main_vblankHandler)
        vblankFunc = main_dummyIrqHandler;
    irq_setHandler(IRQ_ID_VBLANK, vblankFunc);
    vcountFunc = vcount_irqHandler;
    if (!vcount_irqHandler)
        vcountFunc = main_dummyIrqHandler;
    irq_setHandler(IRQ_ID_VCOUNT, vcountFunc);
    dmaq_init(dmaq_getVBlankDmaQueue());
    vcount_init();
    sio2_sMPlayerId.field_16 = 0;
    sio2_stop();
    irq_enableIme();
#ifdef MKSC_RING
    ring_detectHardwareColorProfile();
#endif
    sceneState->sceneMainFunc = title_main;
    sceneState->byte_3002E28 = 1;
    flashStorage_init();
    save_805C8A4();
#ifdef MKSC_RING
    ringSettings_ensureInit();
    ringSettings_applyAudioMode();
    ringSettings_applyColorProfile();
    {
        extern void ringRumble_init(void);
        ringRumble_init();
    }
    if (sceneState->sceneMainFunc == title_main &&
        ringSettings_ringBoot() && (REG_KEYINPUT & B_BUTTON))
        sceneState->sceneMainFunc = ring_main;
#endif
    sub_80436F8();
    sub_8001B30();
    sub_8001ADC();
    do
    {
        if (!gSceneState.sceneMainFunc)
            break;
#ifdef MKSC_RING
        ring_restoreIdentityTiles();
#endif
        if (!gSceneState.sceneMainFunc())
            break;
#ifdef MKSC_RING
        if (!ring_preserveRaceDisplay())
#endif
            vcount_reset();
        dmaq_reset(dmaq_getVBlankDmaQueue());
        main_frameProc();
    } while (1);
    SoftReset(255);
}

static inline void main_publishGraphics(void)
{
#ifdef MKSC_RING
    ring_beginIdentityPublication();
#endif
    oam_dmaCopyToHw();
    oam_reset();
    dmaq_process(dmaq_getVBlankDmaQueue());
#ifdef MKSC_RING
    map_copyBuffersToHw();
    pltt_copyBufferToHw();
    ring_publishIdentityPalette();
#else
    pltt_copyBufferToHw();
    map_copyBuffersToHw();
#endif
}

#ifdef MKSC_RING
static bool32 main_ringPublicationFits(u32 line)
{
    DmaQueueEntry* entry = (DmaQueueEntry*)dmaq_getVBlankDmaQueue()->list.head;
    u32 cycles = 6000 + ring_identityPublicationCost();
    /* Conservative DMA3 cost (~2 cycles/byte) plus chunk setup, leaving seven
     * scanlines for the native callback/IRQ tail (221..227) so gfxOverruns==0. */
    while (entry)
    {
        u32 count = entry->config & 0xFFFF;
        u32 bytes;
        if (!count) return FALSE;
        bytes = count << ((entry->config & (DMA_32BIT << 16)) ? 2 : 1);
        cycles += bytes * 2 + ((bytes + 255) >> 8) * 64;
        entry = (DmaQueueEntry*)entry->link.next;
    }
    line = REG_VCOUNT;
    return line >= 160 && line < 215 && cycles < (215 - line) * 1232;
}

void __wrap_irq_updateMask(int mode, int mask)
{
    extern void __real_irq_updateMask(int mode, int mask);
    /* GBA hardware rule: never mutate REG_IE while REG_IME=1 and CPSR.I=0. */
    REG_IME = 0;
    __real_irq_updateMask(mode, mask);
}

/* GBA hardware rule: never invoke BIOS SWI (CpuSet/CpuFastSet) inside an IRQ
 * handler, because preempting a main-thread SWI clobbers LR_svc/SPSR_svc.
 * Stock animated course VBlank callbacks (e.g. Battle Course 2) call
 * CpuFastSet/CpuSet directly inside VBlank IRQ, so replace both with pure
 * CPU loops in RING=1 builds. Poll UART every 256 bytes when called during
 * VBlank so large animated-tile copies never cause UART RX overruns. */
void __wrap_CpuFastSet(const void *src, void *dest, u32 control)
{
    u32 count = control & 0x1FFFFFu;
    u32 blocks = (count + 7u) >> 3;
    u32 *d = (u32 *)((u32)dest & ~3u);
    const u32 *s = (const u32 *)((u32)src & ~3u);
    if (!blocks)
        return;
    if (control & (1u << 24))
    {
        u32 val = *s;
        do
        {
            d[0] = val; d[1] = val; d[2] = val; d[3] = val;
            d[4] = val; d[5] = val; d[6] = val; d[7] = val;
            d += 8;
            if ((blocks & 7u) == 0)
                ring_pollUartInVblank();
        } while (--blocks);
    }
    else
    {
        do
        {
            u32 w0 = s[0], w1 = s[1], w2 = s[2], w3 = s[3];
            u32 w4 = s[4], w5 = s[5], w6 = s[6], w7 = s[7];
            d[0] = w0; d[1] = w1; d[2] = w2; d[3] = w3;
            d[4] = w4; d[5] = w5; d[6] = w6; d[7] = w7;
            s += 8;
            d += 8;
            if ((blocks & 7u) == 0)
                ring_pollUartInVblank();
        } while (--blocks);
    }
}

void __wrap_CpuSet(const void *src, void *dest, u32 control)
{
    u32 count = control & 0x1FFFFFu;
    if (!count)
        return;
    if (control & (1u << 26))
    {
        const u32 *s = (const u32 *)((u32)src & ~3u);
        u32 *d = (u32 *)((u32)dest & ~3u);
        if (control & (1u << 24))
        {
            u32 val = *s;
            do
            {
                *d++ = val;
                if ((count & 63u) == 0)
                    ring_pollUartInVblank();
            } while (--count);
        }
        else
        {
            do
            {
                *d++ = *s++;
                if ((count & 63u) == 0)
                    ring_pollUartInVblank();
            } while (--count);
        }
    }
    else
    {
        const u16 *s = (const u16 *)((u32)src & ~1u);
        u16 *d = (u16 *)((u32)dest & ~1u);
        if (control & (1u << 24))
        {
            u16 val = *s;
            do
            {
                *d++ = val;
                if ((count & 127u) == 0)
                    ring_pollUartInVblank();
            } while (--count);
        }
        else
        {
            do
            {
                *d++ = *s++;
                if ((count & 127u) == 0)
                    ring_pollUartInVblank();
            } while (--count);
        }
    }
}

bool32 main_tryPublishRingGraphics(void)
{
    u16 ime = REG_IME;
    bool32 published = FALSE;
    REG_IME = 0;
    /* Rendering can finish just after the VBlank IRQ rejected an incomplete
     * buffer. Publish in the same blanking interval when enough time remains,
     * rather than discard an entire game tick waiting for the next IRQ.
     * Keep REG_IME=0 throughout and service UART between 256-byte DMA chunks
     * so no IRQ ever preempts ROM DMA/prefetch on real hardware. */
    if ((REG_IE & IRQ_MASK_VBLANK) && REG_VCOUNT >= 160 && REG_VCOUNT <= 210 &&
        ring_canPublishLateGraphics() && main_ringPublicationFits(REG_VCOUNT))
    {
        DmaStop(0);
        ring_pollUartInVblank();
        main_publishGraphics();
        ring_pollUartInVblank();
        ring_graphicsPublished();
        if (gSceneState.vBlankFunc)
        {
            gSceneState.vBlankFunc();
            ring_pollUartInVblank();
        }
        if (REG_VCOUNT < 160) ring_graphicsOverruns++;
        published = TRUE;
    }
    REG_IME = ime;
    return published;
}
#endif

void main_vblankHandler(void)
{
#ifdef MKSC_RING
    u32 firstLine = REG_VCOUNT;
    bool32 measureOverrun = ring_canPublishLateGraphics();
#endif
    SceneState* sceneState = &gSceneState;

    SoundVSync_rev01();
    main_increaseFrameCounter();
#ifdef MKSC_RING
    ring_newVideoFrame();
    ring_pollUartInVblank();
#endif
    DmaStop(0);
#ifdef MKSC_RING
    /* Service UART RX/TX cooperatively between 256-byte DMA chunks while IRQs
     * remain masked, eliminating nested IRQ-during-DMA crashes on real GBA. */
    if (ring_canPublishGraphics())
    {
        main_publishGraphics();
        ring_pollUartInVblank();
        ring_graphicsPublished();
        if (sceneState->vBlankFunc)
        {
            sceneState->vBlankFunc();
            ring_pollUartInVblank();
        }
    }
    else if (sceneState->vBlankFunc)
    {
        sceneState->vBlankFunc();
        ring_pollUartInVblank();
    }
#else
    {
        main_publishGraphics();
    }
    if (sceneState->vBlankFunc)
        sceneState->vBlankFunc();
#endif
    sio2_vblank();
    sceneState->field14++;
    main_setVBlankCheckFlag();
#ifdef MKSC_RING
    {
        u32 lines = REG_VCOUNT;
        if (measureOverrun && lines < 160) ring_graphicsOverruns++;
        if (lines < firstLine) lines += 228;
        ring_frameTiming[3] = (lines - firstLine) * 1232;
    }
#endif
}

static void vcountHandler(void)
{
    vcount_irqHandler();
}

static void initKeys(void)
{
    int i;
    SceneState* sceneState = &gSceneState;

    main_setKeyRepeat(24, 6);
    for (i = 0; i < KEY_SLOTS; i++)
    {
#ifdef MKSC_RING
        sio2_sKeyBuf[i] = i < 4 ? 0 : 1023;
#else
        sio2_sKeyBuf[i] = 0;
#endif
        gKeyBuf[i] = gKeyTriggerBuf[i] = gKeyRepeatTriggerBuf[i] = 0;
        sKeyRepeatCounters[i] = sceneState->initialRepeatWait;
    }
}

static void updateKeys(void)
{
    int i;
    u16 keys;
    u16 trigKeys;
    u16* ptr;
    SceneState* sceneState = &gSceneState;

    for (i = 0; i < KEY_SLOTS; i++)
    {
        keys = sio2_sKeyBuf[i] ^ 0x3FF;
#ifdef MKSC_RING
        {
            extern bool32 ringMirror_isRaceActive(void);
            extern u16 ringMirror_swapKeys(u16);
            if (!ring_active() && !sio2_isConnected())
            {
                int localId = sio2_sMPlayerId.mPlayerId;
                if (localId == -1)
                    localId = 0;
                if (i == localId)
                    keys = ringAutoDrive_sampleKeys(keys, FALSE, (u32)i);
            }
            if (ringMirror_isRaceActive())
                keys = ringMirror_swapKeys(keys);
        }
#endif
        ptr = &gKeyTriggerBuf[i];
        trigKeys = keys & ~gKeyBuf[i];
        *ptr = trigKeys;
        gKeyRepeatTriggerBuf[i] = trigKeys;
        if (keys && keys == gKeyBuf[i])
        {
            if (--sKeyRepeatCounters[i] == 0)
            {
                gKeyRepeatTriggerBuf[i] = keys;
                sKeyRepeatCounters[i] = sceneState->nextRepeatWait;
            }
        }
        else
            sKeyRepeatCounters[i] = sceneState->initialRepeatWait;
        gKeyBuf[i] = keys;
    }
}

void main_setKeyRepeat(int initialRepeatWait, int nextRepeatWait)
{
    int i;
    SceneState* sceneState = &gSceneState;

    sceneState->initialRepeatWait = initialRepeatWait;
    sceneState->nextRepeatWait = nextRepeatWait;
    for (i = 0; i < KEY_SLOTS; i++)
        sKeyRepeatCounters[i] = sceneState->initialRepeatWait;
}

u16 main_getKeys(void)
{
    int mPlayerId = sio2_sMPlayerId.mPlayerId;
    if (mPlayerId == -1)
        mPlayerId = 0;
    return gKeyBuf[mPlayerId];
}

u16 main_getTriggerKeys(void)
{
    int mPlayerId = sio2_sMPlayerId.mPlayerId;
    if (mPlayerId == -1)
        mPlayerId = 0;
    return gKeyTriggerBuf[mPlayerId];
}

u16 main_getRepeatTriggerKeys(void)
{
    int mPlayerId = sio2_sMPlayerId.mPlayerId;
    if (mPlayerId == -1)
        mPlayerId = 0;
    return gKeyRepeatTriggerBuf[mPlayerId];
}

u32 main_checkKeys(u16 mask)
{
    u16 keys;
    int mPlayerId = sio2_sMPlayerId.mPlayerId;
    if (mPlayerId == -1)
        mPlayerId = 0;
    keys = gKeyBuf[mPlayerId];
    return keys & mask;
}

u32 main_checkKeysTriggered(u16 mask)
{
    u16 keys;
    int mPlayerId = sio2_sMPlayerId.mPlayerId;
    if (mPlayerId == -1)
        mPlayerId = 0;
    keys = gKeyTriggerBuf[mPlayerId];
    return keys & mask;
}

u32 main_checkKeysRepeatTriggered(u16 mask)
{
    u16 keys;
    int mPlayerId = sio2_sMPlayerId.mPlayerId;
    if (mPlayerId == -1)
        mPlayerId = 0;
    keys = gKeyRepeatTriggerBuf[mPlayerId];
    return keys & mask;
}

static const Register sDefaultRegConfig[] = {
    { &REG_BG0HOFS, 0 },  { &REG_BG0VOFS, 0 },   { &REG_BG1HOFS, 0 }, { &REG_BG1VOFS, 0 },    { &REG_BG2HOFS, 0 },
    { &REG_BG2VOFS, 0 },  { &REG_BG3HOFS, 0 },   { &REG_BG3VOFS, 0 }, { &REG_BG2PA, 0x100 },  { &REG_BG2PB, 0 },
    { &REG_BG2PC, 0 },    { &REG_BG2PD, 0x100 }, { &REG_BG2X_L, 0 },  { &REG_BG2X_H, 0 },     { &REG_BG2Y_L, 0 },
    { &REG_BG2Y_H, 0 },   { &REG_BG3PA, 0x100 }, { &REG_BG3PB, 0 },   { &REG_BG3PC, 0 },      { &REG_BG3PD, 0x100 },
    { &REG_BG3X_L, 0 },   { &REG_BG3X_H, 0 },    { &REG_BG3Y_L, 0 },  { &REG_BG3Y_H, 0 },     { &REG_BLDCNT, 0 },
    { &REG_BLDALPHA, 0 }, { &REG_BLDY, 0 },      { &REG_SIOCNT, 0 },  { &REG_SIOMLT_SEND, 0 }
};

void main_configureIoRegs(const Register* regs, int count)
{
    int i;
    const Register* ptr = regs;

    if (!ptr)
    {
        ptr = sDefaultRegConfig;
        count = sizeof(sDefaultRegConfig) / sizeof(Register);
    }
    for (i = 0; i < count; i++)
    {
        *ptr->reg = ptr->val;
        ptr++;
    }
}

void main_waitVBlankFlag(void)
{
    vu8* ptr = (vu8*)&REG_DISPSTAT;
    register u8 stat asm("r1") = *ptr;
    do
    {
        if (stat & DISPSTAT_VBLANK)
            break;
        stat = *ptr;
    } while (1);
}

void main_waitNotVBlankFlag(void)
{
    vu8* ptr = (vu8*)&REG_DISPSTAT;
    register u8 stat asm("r1") = *ptr;
    do
    {
        if (!(stat & DISPSTAT_VBLANK))
            break;
        stat = *ptr;
    } while (1);
}

void* main_copyThumbFunc(const void* src, void* dst, u32 length)
{
    u32* srcPtr;
    void* dstFuncPtr;
    u32 i;

    srcPtr = (int*)((u32)src & ~1);
    dstFuncPtr = (void*)((u32)dst | 1);
    for (i = 0; i < (length >> 2); i++)
        ((u32*)dst)[i] = srcPtr[i];
    return dstFuncPtr;
}

void main_seedRandom(s16 seed)
{
    sRandom = seed;
}

u32 main_getRandom(void)
{
    sRandom = 1103515245 * sRandom + 12345;
    return 2 * sRandom >> 17;
}

void main_dummyIrqHandler(void)
{
}

typedef struct
{
    u16 vblank : 1;
    u16 hblank : 1;
    u16 vcount : 1;
    u16 timer0 : 1;
    u16 timer1 : 1;
    u16 timer2 : 1;
    u16 timer3 : 1;
    u16 sio : 1;
    u16 dma0 : 1;
    u16 dma1 : 1;
    u16 dma2 : 1;
    u16 dma3 : 1;
    u16 keys : 1;
    u16 cartridge : 1;
} irq_flags_t;

bool32 main_getVBlankCheckFlag(void)
{
    return ((irq_flags_t*)0x3007FF8)->vblank;
}

void main_restoreVBlankCheckFlag(bool32 value)
{
    ((irq_flags_t*)0x3007FF8)->vblank = value;
}

void main_frameProc(void)
{
#ifdef MKSC_RING
    pltt_prepareHwBuffer();
    if (ring_active())
    {
        ring_profileRender();
        /* Keep urgent PCM rescue during rendering; routine mixing can
         * overlap serial forwarding after the graphics are published. */
        ring_serviceRenderAudio();
        ring_queueGraphics();
        ring_waitGraphics();
        if (ring_exchange()) sio2_stop();
        ring_serviceAudio();
    }
    else
#endif
    {
#ifdef MKSC_RING
        if (ring_showRaceIdentity())
            ring_prepareIdentityGraphics();
#endif
        do
        {
            sFrameCounter = 0;
            VBlankIntrWait();
            m4aSoundMain();
        } while (sio2_update());
    }

#ifdef MKSC_RING
    ring_restoreNativeMenuKeys();
#endif
    updateKeys();
#ifdef MKSC_RING
    ring_nativeMenuFrame();
    {
        extern void ringRumble_tickFrame(void);
        ringRumble_tickFrame();
    }
#endif
    trns_update();
}

void main_increaseFrameCounter(void)
{
    sFrameCounter++;
}

void main_setVBlankCheckFlag(void)
{
    ((irq_flags_t*)0x3007FF8)->vblank |= 1;
}

int main_getFrameCounter(void)
{
    return sFrameCounter;
}

void main_setFrameCounter(int value)
{
    sFrameCounter = value;
}
