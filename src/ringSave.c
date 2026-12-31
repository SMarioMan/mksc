#ifndef RING_SAVE_HOST_SIM
#include "gba/gba.h"
#include "gba/flash_internal.h"
#include "ringSave.h"
#endif

#ifdef MKSC_RING

#ifdef RING_SAVE_HOST_SIM
#include <stdint.h>
typedef uintptr_t NorArgU;
#define BUS_PTR8       BusPtr8
#define BUS_CPTR8      BusPtr8
#define BUS_PTR16      BusPtr16
#define BUS_CPTR32     BusPtr32
#define BUS_CAST8(x)   BusPtr8((u32)(x))
#define BUS_CCAST8(x)  BusPtr8((u32)(x))
#define BUS_CAST16(x)  BusPtr16((u32)(x))
#define BUS_CCAST32(x) BusPtr32((u32)(x))
#define BUS_ADDR(x)    ((x).addr)
#else
typedef u32 NorArgU;
#define BUS_PTR8       vu8*
#define BUS_CPTR8      const vu8*
#define BUS_PTR16      vu16*
#define BUS_CPTR32     const vu32*
#define BUS_CAST8(x)   ((vu8*)(x))
#define BUS_CCAST8(x)  ((const vu8*)(x))
#define BUS_CAST16(x)  ((vu16*)(x))
#define BUS_CCAST32(x) ((const vu32*)(x))
#define BUS_ADDR(x)    ((u32)(x))
#endif

#define SRAM_BASE_PTR BUS_CAST8(0x0E000000u)
#define ROM_BASE_U16  BUS_CAST16(0x08000000u)
#define ROM_SLOT_U8   BUS_CCAST8(RING_SAVE_ROM_SLOT_ADDR)

#define NOR_PROTO_NONE          0
#define NOR_PROTO_INTEL         1
#define NOR_PROTO_AMD_STD       2 /* word offsets 0x555 / 0x2AA, data 0xAA / 0x55 */
#define NOR_PROTO_AMD_EXT       3 /* word offsets 0x5555 / 0x2AAA, data 0xAA / 0x55 */
#define NOR_PROTO_AMD_STD_SWAP  4 /* word offsets 0x555 / 0x2AA, D0/D1 swapped 0xA9 / 0x56 */
#define NOR_PROTO_AMD_EXT_SWAP  5 /* word offsets 0x5555 / 0x2AAA, D0/D1 swapped 0xA9 / 0x56 */

typedef struct
{
    u32 srcSlotAddr;
    u32 dstSlotAddr;
    u32 newGen;
    u8* sectorSrc;   /* NULL when erasing chip */
    u16 sectorNum;   /* 0..15 */
    u16 eraseOnly;   /* 1 for eraseChip */
} NorPingPongArgs;

u8 gRingSaveBackend;
u8 gRingSaveNorProto;
static u8 sNorSlot;       /* 0 = Slot A (0x08FC0000), 1 = Slot B (0x08FE0000) */
static u8 sRingSaveShift; /* 15 = 32KB, 16 (or 0) = 64KB */
static u32 sNorGen;

extern u16 (*ProgramFlashSector)(u16 sectorNum, u8* src);
extern u16 (*EraseFlashChip)(void);
extern u16 (*EraseFlashSector)(u16 sectorNum);
extern const struct FlashType* gFlash;

static u32 ringSave_sramSize(void)
{
    return (sRingSaveShift == 15) ? 0x8000u : 0x10000u;
}

static u32 ringSave_norSlotAddr(u8 slot)
{
    return slot ? RING_SAVE_ROM_SLOT_B_ADDR : RING_SAVE_ROM_SLOT_A_ADDR;
}

static void ringSave_setSramWait(void)
{
    REG_WAITCNT = (REG_WAITCNT & ~WAITCNT_SRAM_MASK) | WAITCNT_SRAM_8;
}

/*
 * Check if a 64KB (or 32KB) save image has at least one valid MKSC log record.
 * MKSC record header: u16 checksum@0, u16 seq@2, u16 gen@4, u16 recordId@6.
 * Record IDs: 0x10/0x11 (size 0xBF4) or 0x2x/0x4x/0x8x (size 0x1000).
 * Checksum = (sum of u16 words from +2 to end) ^ 0x2CB4.
 */
static int ringSave_hasValidRecord(BUS_CPTR8 base, u32 totalSize)
{
    u32 sec;
    u32 sectors = totalSize >> 12;

    for (sec = 0; sec < sectors; sec++)
    {
        BUS_CPTR8 p = base + (sec << 12);
        u16 stored = (u16)(p[0] | ((u16)p[1] << 8));
        u16 recId = (u16)(p[6] | ((u16)p[7] << 8));
        u32 len = 0;
        u32 i;
        u16 sum = 0;

        if ((recId & 0xFFF0u) == 0x0010u)
            len = 0xBF4u;
        else if ((recId & 0xFFE0u) == 0x0020u || (recId & 0xFFC0u) == 0x0040u || (recId & 0xFF80u) == 0x0080u)
            len = 0x1000u;
        else
            continue;

        for (i = 2; i < len; i += 2)
        {
            u16 w = (u16)(p[i] | ((u16)p[i + 1] << 8));
            sum = (u16)(sum + w);
        }
        if ((u16)(sum ^ 0x2CB4u) == stored)
            return 1;
    }
    return 0;
}

static int ringSave_readTrailer(u32 slotAddr, u32* outGen)
{
    BUS_CPTR32 t = BUS_CCAST32(slotAddr + RING_SAVE_TRAILER_OFFSET);
    if (t[0] == RING_SAVE_TRAILER_MAGIC && t[1] != 0xFFFFFFFFu)
    {
        *outGen = t[1];
        return 1;
    }
    return 0;
}

static void ringSave_initNorSlot(void)
{
    u32 genA = 0, genB = 0;
    int validA = ringSave_readTrailer(RING_SAVE_ROM_SLOT_A_ADDR, &genA);
    int validB = ringSave_readTrailer(RING_SAVE_ROM_SLOT_B_ADDR, &genB);

    if (validA && validB)
    {
        if ((s32)(genB - genA) > 0)
        {
            sNorSlot = 1;
            sNorGen = genB;
        }
        else
        {
            sNorSlot = 0;
            sNorGen = genA;
        }
    }
    else if (validB)
    {
        sNorSlot = 1;
        sNorGen = genB;
    }
    else if (validA)
    {
        sNorSlot = 0;
        sNorGen = genA;
    }
    else if (ringSave_hasValidRecord(BUS_CCAST8(RING_SAVE_ROM_SLOT_B_ADDR), 0x10000u))
    {
        sNorSlot = 1;
        sNorGen = 1;
    }
    else
    {
        sNorSlot = 0;
        sNorGen = 0;
    }
}

#ifdef RING_SAVE_HOST_SIM
#define NOR_CORE_SEC(name)
#define NOR_PROBE_END    ((const void*)0)
#define NOR_FLUSH_END    ((const void*)0)
#define NOR_PINGPONG_END ((const void*)0)
#else
#define NOR_CORE_SEC(name) __attribute__((section(".text." name)))
extern const u8 __ringSave_norProbe_end[];
extern const u8 __ringSave_norFlush_end[];
extern const u8 __ringSave_norPingPong_end[];
#define NOR_PROBE_END    ((const void*)__ringSave_norProbe_end)
#define NOR_FLUSH_END    ((const void*)__ringSave_norFlush_end)
#define NOR_PINGPONG_END ((const void*)__ringSave_norPingPong_end)
#endif

/* Position-independent NOR probe (copied to 4-byte-aligned RAM). */
__attribute__((noinline, aligned(4), optimize("Os"))) NOR_CORE_SEC("nor_probe")
static u32 ringSave_norProbeCore(NorArgU unused0, NorArgU unused1)
{
    BUS_PTR16 rom = BUS_CAST16(0x08000000u);
    u16 orig0, orig1, m, d;
    u32 p;
    (void)unused0;
    (void)unused1;

    rom[0] = 0x00F0;
    rom[0] = 0x00FF;
    orig0 = rom[0];
    orig1 = rom[1];

    /* 1. Intel / Sharp / Micron StrataFlash */
    rom[0] = 0x0090;
    m = rom[0];
    d = rom[1];
    rom[0] = 0x00FF;
    if ((m != orig0 || d != orig1) &&
        (m == 0x0089 || m == 0x008A || m == 0x00B0 || m == 0x0020 || m == 0x001C))
        return NOR_PROTO_INTEL;

    /* 2. AMD / Spansion / Macronix / ST / MSP128 (standard & D0/D1-swapped) */
    for (p = NOR_PROTO_AMD_STD; p <= NOR_PROTO_AMD_EXT_SWAP; p++)
    {
        u32 a1 = (p == NOR_PROTO_AMD_STD || p == NOR_PROTO_AMD_STD_SWAP) ? 0x555u : 0x5555u;
        u32 a2 = (p == NOR_PROTO_AMD_STD || p == NOR_PROTO_AMD_STD_SWAP) ? 0x2AAu : 0x2AAAu;
        u16 d1 = (p == NOR_PROTO_AMD_STD_SWAP || p == NOR_PROTO_AMD_EXT_SWAP) ? 0x00A9u : 0x00AAu;
        u16 d2 = (p == NOR_PROTO_AMD_STD_SWAP || p == NOR_PROTO_AMD_EXT_SWAP) ? 0x0056u : 0x0055u;

        rom[0] = 0x00F0;
        rom[a1] = d1;
        rom[a2] = d2;
        rom[a1] = 0x0090;
        m = rom[0];
        d = rom[1];
        rom[0] = 0x00F0;
        if ((m != orig0 || d != orig1) &&
            (m == 0x0001 || m == 0x0002 || m == 0x00C2 || m == 0x00C1 ||
             m == 0x0004 || m == 0x0008 || m == 0x0020 || m == 0x00BF ||
             m == 0x0098 || m == 0x00AD || m == 0x001C || m == 0x0089 ||
             m == 0x008A))
            return p;
    }

    return NOR_PROTO_NONE;
}

/* Position-independent SRAM -> NOR Slot B flush (copied to 4-byte-aligned RAM). */
__attribute__((noinline, aligned(4), optimize("Os"))) NOR_CORE_SEC("nor_flush")
static u32 ringSave_norFlushCore(NorArgU proto, NorArgU len)
{
    BUS_PTR16 rom = BUS_CAST16(0x08000000u);
    BUS_PTR16 slot = BUS_CAST16(RING_SAVE_ROM_SLOT_B_ADDR);
    BUS_PTR8 sram = BUS_CAST8(0x0E000000u);
    u32 timeout, i;

    if (proto == NOR_PROTO_INTEL)
    {
        slot[0] = 0x0050;
        slot[0] = 0x0060;
        slot[0] = 0x00D0;
        slot[0] = 0x00FF;
        slot[0] = 0x0020;
        slot[0] = 0x00D0;
        for (timeout = 0x800000; timeout != 0; timeout--)
            if (slot[0] & 0x0080) break;
        slot[0] = 0x0050;
        slot[0] = 0x00FF;

        for (i = 0; i < (len >> 1); i++)
        {
            u16 val = (u16)(sram[i * 2] | ((u16)sram[i * 2 + 1] << 8));
            if (val == 0xFFFFu) continue;
            slot[i] = 0x0040;
            slot[i] = val;
            for (timeout = 0x20000; timeout != 0; timeout--)
                if (slot[i] & 0x0080) break;
        }
        slot[0] = 0x00FF;
    }
    else if (proto >= NOR_PROTO_AMD_STD && proto <= NOR_PROTO_AMD_EXT_SWAP)
    {
        u32 a1 = (proto == NOR_PROTO_AMD_STD || proto == NOR_PROTO_AMD_STD_SWAP) ? 0x555u : 0x5555u;
        u32 a2 = (proto == NOR_PROTO_AMD_STD || proto == NOR_PROTO_AMD_STD_SWAP) ? 0x2AAu : 0x2AAAu;
        u16 d1 = (proto == NOR_PROTO_AMD_STD_SWAP || proto == NOR_PROTO_AMD_EXT_SWAP) ? 0x00A9u : 0x00AAu;
        u16 d2 = (proto == NOR_PROTO_AMD_STD_SWAP || proto == NOR_PROTO_AMD_EXT_SWAP) ? 0x0056u : 0x0055u;

        rom[0] = 0x00F0;
        rom[a1] = d1; rom[a2] = d2; rom[a1] = 0x0080;
        rom[a1] = d1; rom[a2] = d2; slot[0] = 0x0030;
        for (timeout = 4096; timeout != 0; timeout--) __asm__ volatile("nop");
        for (timeout = 0x800000; timeout != 0; timeout--)
        {
            u16 s1 = slot[0], s2 = slot[0];
            if (((s1 ^ s2) & 0x0040u) == 0 && s2 == 0xFFFFu) break;
            if (((s1 ^ s2) & 0x0040u) != 0 && (s2 & 0x0020u))
            {
                s1 = slot[0]; s2 = slot[0];
                if (((s1 ^ s2) & 0x0040u) == 0 && s2 == 0xFFFFu) break;
                rom[0] = 0x00F0;
                break;
            }
        }
        rom[0] = 0x00F0;
        for (timeout = 4096; timeout != 0; timeout--) __asm__ volatile("nop");

        for (i = 0; i < (len >> 1); i++)
        {
            u16 val = (u16)(sram[i * 2] | ((u16)sram[i * 2 + 1] << 8));
            if (val == 0xFFFFu) continue;
            rom[a1] = d1; rom[a2] = d2; rom[a1] = 0x00A0; slot[i] = val;
            for (timeout = 8; timeout != 0; timeout--) __asm__ volatile("nop");
            for (timeout = 0x40000; timeout != 0; timeout--)
            {
                u16 s1 = slot[i], s2 = slot[i];
                if (((s1 ^ s2) & 0x0040u) == 0 && s2 == val) break;
                if (((s1 ^ s2) & 0x0040u) != 0 && (s2 & 0x0020u))
                {
                    s1 = slot[i]; s2 = slot[i];
                    if (((s1 ^ s2) & 0x0040u) == 0 && s2 == val) break;
                    rom[0] = 0x00F0;
                    break;
                }
            }
        }
        rom[0] = 0x00F0;
        for (timeout = 4096; timeout != 0; timeout--) __asm__ volatile("nop");
    }
    return 0;
}

/* Position-independent direct-NOR dual-slot ping-pong (copied to 4-byte-aligned RAM). */
__attribute__((noinline, aligned(4), optimize("Os"))) NOR_CORE_SEC("nor_pingpong")
static u32 ringSave_norPingPongCore(NorArgU proto, NorArgU arg)
{
    BUS_PTR16 rom = BUS_CAST16(0x08000000u);
    const NorPingPongArgs* args = (const NorPingPongArgs*)arg;
    BUS_PTR16 srcSlot = BUS_CAST16(args->srcSlotAddr);
    BUS_PTR16 dstSlot = BUS_CAST16(args->dstSlotAddr);
    u32 sectorBaseWord = (u32)args->sectorNum << 11; /* 2048 halfwords = 4KB */
    u16 chunk[16];
    u32 timeout, w, i;

    if (proto == NOR_PROTO_INTEL)
    {
        dstSlot[0] = 0x0050;
        dstSlot[0] = 0x0060;
        dstSlot[0] = 0x00D0;
        dstSlot[0] = 0x00FF;
        dstSlot[0] = 0x0020;
        dstSlot[0] = 0x00D0;
        for (timeout = 0x800000; timeout != 0; timeout--)
            if (dstSlot[0] & 0x0080) break;
        dstSlot[0] = 0x0050;
        dstSlot[0] = 0x00FF;

        if (!args->eraseOnly)
        {
            for (w = 0; w < 0x8000u; w += 16)
            {
                int inSec = (args->sectorSrc != 0 && w >= sectorBaseWord && w < sectorBaseWord + 2048u);
                for (i = 0; i < 16; i++)
                {
                    if (inSec)
                    {
                        u32 bo = ((w + i) - sectorBaseWord) << 1;
                        chunk[i] = (u16)(args->sectorSrc[bo] | ((u16)args->sectorSrc[bo + 1] << 8));
                    }
                    else
                        chunk[i] = srcSlot[w + i];
                }
                for (i = 0; i < 16; i++)
                {
                    if (chunk[i] == 0xFFFFu) continue;
                    dstSlot[w + i] = 0x0040;
                    dstSlot[w + i] = chunk[i];
                    for (timeout = 0x20000; timeout != 0; timeout--)
                        if (dstSlot[w + i] & 0x0080) break;
                }
                dstSlot[0] = 0x00FF;
            }
        }

        chunk[0] = (u16)(RING_SAVE_TRAILER_MAGIC & 0xFFFFu);
        chunk[1] = (u16)(RING_SAVE_TRAILER_MAGIC >> 16);
        chunk[2] = (u16)(args->newGen & 0xFFFFu);
        chunk[3] = (u16)(args->newGen >> 16);
        for (i = 0; i < 4; i++)
        {
            dstSlot[0x8000u + i] = 0x0040;
            dstSlot[0x8000u + i] = chunk[i];
            for (timeout = 0x20000; timeout != 0; timeout--)
                if (dstSlot[0x8000u + i] & 0x0080) break;
        }
        dstSlot[0] = 0x00FF;
    }
    else if (proto >= NOR_PROTO_AMD_STD && proto <= NOR_PROTO_AMD_EXT_SWAP)
    {
        u32 a1 = (proto == NOR_PROTO_AMD_STD || proto == NOR_PROTO_AMD_STD_SWAP) ? 0x555u : 0x5555u;
        u32 a2 = (proto == NOR_PROTO_AMD_STD || proto == NOR_PROTO_AMD_STD_SWAP) ? 0x2AAu : 0x2AAAu;
        u16 d1 = (proto == NOR_PROTO_AMD_STD_SWAP || proto == NOR_PROTO_AMD_EXT_SWAP) ? 0x00A9u : 0x00AAu;
        u16 d2 = (proto == NOR_PROTO_AMD_STD_SWAP || proto == NOR_PROTO_AMD_EXT_SWAP) ? 0x0056u : 0x0055u;
        u16 dq1Mask = (proto == NOR_PROTO_AMD_STD_SWAP || proto == NOR_PROTO_AMD_EXT_SWAP) ? 0x0001u : 0x0002u;
        u16 w2bLoad = (proto == NOR_PROTO_AMD_STD_SWAP) ? 0x0026u : 0x0025u;
        u16 w2bConfirm = (proto == NOR_PROTO_AMD_STD_SWAP) ? 0x002Au : 0x0029u;
        u8 useW2b = (proto == NOR_PROTO_AMD_STD || proto == NOR_PROTO_AMD_STD_SWAP) ? 1u : 0u;

        /* Erase 128KB block at dstSlot (delays verified on real S29GL256/MSP128). */
        rom[0] = 0x00F0;
        rom[a1] = d1; rom[a2] = d2; rom[a1] = 0x0080;
        rom[a1] = d1; rom[a2] = d2; dstSlot[0] = 0x0030;
        for (timeout = 4096; timeout != 0; timeout--) __asm__ volatile("nop");
        for (timeout = 0x800000; timeout != 0; timeout--)
        {
            u16 s1 = dstSlot[0], s2 = dstSlot[0];
            if (((s1 ^ s2) & 0x0040u) == 0 && s2 == 0xFFFFu) break;
            if (((s1 ^ s2) & 0x0040u) != 0 && (s2 & 0x0020u))
            {
                s1 = dstSlot[0]; s2 = dstSlot[0];
                if (((s1 ^ s2) & 0x0040u) == 0 && s2 == 0xFFFFu) break;
                rom[0] = 0x00F0;
                break;
            }
        }
        rom[0] = 0x00F0;
        for (timeout = 4096; timeout != 0; timeout--) __asm__ volatile("nop");

        if (!args->eraseOnly)
        {
            for (w = 0; w < 0x8000u; w += 16)
            {
                int inSec = (args->sectorSrc != 0 && w >= sectorBaseWord && w < sectorBaseWord + 2048u);
                int allFF = 1;
                int needSingle = !useW2b;
                for (i = 0; i < 16; i++)
                {
                    u16 v;
                    if (inSec)
                    {
                        u32 bo = ((w + i) - sectorBaseWord) << 1;
                        v = (u16)(args->sectorSrc[bo] | ((u16)args->sectorSrc[bo + 1] << 8));
                    }
                    else
                        v = srcSlot[w + i];
                    chunk[i] = v;
                    if (v != 0xFFFFu) allFF = 0;
                }
                if (allFF) continue;

                if (useW2b)
                {
                    /* Fast 16-word Write-to-Buffer with DQ5/DQ1 abort detection
                     * and automatic single-word fallback if unsupported/aborted. */
                    int w2bOk = 0;
                    rom[a1] = d1; rom[a2] = d2;
                    dstSlot[w] = w2bLoad;
                    dstSlot[w] = 0x000Fu; /* count-1 = 15 (invariant) */
                    for (i = 0; i < 16; i++) dstSlot[w + i] = chunk[i];
                    dstSlot[w] = w2bConfirm;
                    for (timeout = 32; timeout != 0; timeout--) __asm__ volatile("nop");
                    for (timeout = 0x40000; timeout != 0; timeout--)
                    {
                        u16 s1 = dstSlot[w + 15], s2 = dstSlot[w + 15];
                        if (((s1 ^ s2) & 0x0040u) == 0 && s2 == chunk[15])
                        {
                            w2bOk = 1;
                            break;
                        }
                        if (((s1 ^ s2) & 0x0040u) != 0 && (s2 & (0x0020u | dq1Mask)))
                        {
                            s1 = dstSlot[w + 15]; s2 = dstSlot[w + 15];
                            if (((s1 ^ s2) & 0x0040u) == 0 && s2 == chunk[15])
                                w2bOk = 1;
                            break;
                        }
                    }
                    if (!w2bOk)
                    {
                        /* AMD Write-to-Buffer Abort Reset sequence. */
                        rom[a1] = d1; rom[a2] = d2; rom[a1] = 0x00F0u;
                    }
                    rom[0] = 0x00F0;
                    for (timeout = 16; timeout != 0; timeout--) __asm__ volatile("nop");
                    if (!w2bOk || dstSlot[w] != chunk[0] || dstSlot[w + 15] != chunk[15])
                    {
                        useW2b = 0;
                        needSingle = 1;
                    }
                }

                if (needSingle)
                {
                    for (i = 0; i < 16; i++)
                    {
                        u16 v = chunk[i];
                        if (v == 0xFFFFu || dstSlot[w + i] == v) continue;
                        rom[a1] = d1; rom[a2] = d2; rom[a1] = 0x00A0; dstSlot[w + i] = v;
                        for (timeout = 8; timeout != 0; timeout--) __asm__ volatile("nop");
                        for (timeout = 0x40000; timeout != 0; timeout--)
                        {
                            u16 s1 = dstSlot[w + i], s2 = dstSlot[w + i];
                            if (((s1 ^ s2) & 0x0040u) == 0 && s2 == v) break;
                            if (((s1 ^ s2) & 0x0040u) != 0 && (s2 & 0x0020u))
                            {
                                s1 = dstSlot[w + i]; s2 = dstSlot[w + i];
                                if (((s1 ^ s2) & 0x0040u) == 0 && s2 == v) break;
                                rom[0] = 0x00F0;
                                break;
                            }
                        }
                    }
                    rom[0] = 0x00F0;
                    for (timeout = 16; timeout != 0; timeout--) __asm__ volatile("nop");
                }
            }
        }

        /* Write MKSV trailer at +0x10000 (word offset 0x8000). */
        chunk[0] = (u16)(RING_SAVE_TRAILER_MAGIC & 0xFFFFu);
        chunk[1] = (u16)(RING_SAVE_TRAILER_MAGIC >> 16);
        chunk[2] = (u16)(args->newGen & 0xFFFFu);
        chunk[3] = (u16)(args->newGen >> 16);
        for (i = 0; i < 4; i++)
        {
            u16 v = chunk[i];
            rom[a1] = d1; rom[a2] = d2; rom[a1] = 0x00A0; dstSlot[0x8000u + i] = v;
            for (timeout = 8; timeout != 0; timeout--) __asm__ volatile("nop");
            for (timeout = 0x40000; timeout != 0; timeout--)
            {
                u16 s1 = dstSlot[0x8000u + i], s2 = dstSlot[0x8000u + i];
                if (((s1 ^ s2) & 0x0040u) == 0 && s2 == v) break;
                if (((s1 ^ s2) & 0x0040u) != 0 && (s2 & 0x0020u))
                {
                    s1 = dstSlot[0x8000u + i]; s2 = dstSlot[0x8000u + i];
                    if (((s1 ^ s2) & 0x0040u) == 0 && s2 == v) break;
                    rom[0] = 0x00F0;
                    break;
                }
            }
        }
        rom[0] = 0x00F0;
        for (timeout = 4096; timeout != 0; timeout--) __asm__ volatile("nop");
    }

    return 0;
}

/*
 * Run position-independent NOR helpers from EWRAM ring_pcmBufferLeft
 * (0x0203E000, 1584 B) while IME=0 and audio timers are paused. This keeps
 * stack usage minimal so we never overflow into .ring_irq (0x03006C38..0x03007908),
 * where ring_mixFixFast and ring_SoundReverbARM live.
 */
extern u8 ring_pcmBufferLeft[];
#define NOR_EXEC_RAM_BYTES 0x630u

static u32 ringSave_runFromStack(const void* startFn, const void* endFn, NorArgU a0, NorArgU a1)
{
#ifdef RING_SAVE_HOST_SIM
    (void)endFn;
    return ((u32 (*)(NorArgU, NorArgU))startFn)(a0, a1);
#else
    u16* codeBuf = (u16*)ring_pcmBufferLeft;
    u32 srcAddr = (u32)startFn & ~1u;
    u32 endAddr = (u32)endFn & ~1u;
    u32 halfwords = (endAddr - srcAddr) >> 1;
    u32 i;
    u16 savedIme, savedWait, savedTm0, savedTm1;
    u32 (*fn)(u32, u32);
    u32 result;

    if (halfwords == 0 || (halfwords << 1) > NOR_EXEC_RAM_BYTES)
        return 0;
    if (((srcAddr ^ (u32)codeBuf) & 3u) != 0)
        return 0;

    savedIme = REG_IME;
    REG_IME = 0;
    /* Stop all 4 DMA channels (especially HBlank DMA0 and Direct Sound DMA1/2)
     * so no bus transfer can touch ring_pcmBufferLeft or ROM during NOR CFI mode. */
    REG_DMA0CNT_H = 0;
    REG_DMA1CNT_H = 0;
    REG_DMA2CNT_H = 0;
    REG_DMA3CNT_H = 0;
    __asm__ volatile("nop; nop; nop; nop");
    savedTm0 = REG_TM0CNT_H;
    savedTm1 = REG_TM1CNT_H;
    REG_TM0CNT_H = (u16)(savedTm0 & ~TIMER_ENABLE);
    REG_TM1CNT_H = (u16)(savedTm1 & ~TIMER_ENABLE);

    for (i = 0; i < halfwords; i++)
        codeBuf[i] = ((const u16*)srcAddr)[i];

    fn = (u32 (*)(u32, u32))((u32)codeBuf | ((u32)startFn & 1u));

    savedWait = REG_WAITCNT;
    REG_WAITCNT = (savedWait & ~(WAITCNT_SRAM_MASK | WAITCNT_WS0_N_MASK | (1 << 4) | WAITCNT_PREFETCH_ENABLE))
                  | WAITCNT_SRAM_8 | WAITCNT_WS0_N_8 | WAITCNT_WS0_S_2;

    result = fn(a0, a1);

    REG_WAITCNT = savedWait;
    /* Clear scratch PCM buffer before resuming audio timers. */
    for (i = 0; i < halfwords; i++)
        codeBuf[i] = 0;
    REG_TM0CNT_H = savedTm0;
    REG_TM1CNT_H = savedTm1;
    REG_IME = savedIme;
    return result;
#endif
}

/* Ensure NOR flash extends to at least 16 MiB before writing save slots at
 * 0x08FC0000 / 0x08FE0000. On an 8 MiB (64 Mbit) NOR chip, 0x08800000 mirrors
 * the ROM header at 0x08000000; refusing NOR writes prevents corrupting the ROM. */
static int ringSave_norHas16MbSpace(void)
{
    BUS_CPTR32 lo = BUS_CCAST32(0x08000000u);
    BUS_CPTR32 hi = BUS_CCAST32(0x08800000u);
    u32 i;
    for (i = 0; i < 48; i++)
    {
        if (lo[i] != hi[i])
            return 1;
    }
    return 0;
}

u16 ringSave_detectFallback(void)
{
    BUS_PTR8 sram = SRAM_BASE_PTR;
    u8 orig0, orig8k, check;
    u32 i;

    ringSave_setSramWait();

    /* Non-destructive SRAM presence test at 0x0E000000. */
    orig0 = sram[0];
    sram[0] = (u8)(orig0 ^ 0xA5u);
    check = sram[0];
    sram[0] = orig0;
    if (check != (u8)(orig0 ^ 0xA5u))
    {
        /* No SRAM chip (e.g. MSP128 / S29GL256 bootleg cart): probe NOR flash directly. */
        if (ringSave_norHas16MbSpace())
            gRingSaveNorProto = (u8)ringSave_runFromStack((const void*)ringSave_norProbeCore, NOR_PROBE_END, 0, 0);
        else
            gRingSaveNorProto = NOR_PROTO_NONE;
        if (gRingSaveNorProto != NOR_PROTO_NONE)
        {
            gRingSaveBackend = RING_SAVE_NOR_DIRECT;
            sRingSaveShift = 16;
            ringSave_initNorSlot();
            ProgramFlashSector = ringSave_programSector;
            EraseFlashSector = ringSave_eraseSector;
            EraseFlashChip = ringSave_eraseChip;
            gFlash = &DefaultFlash.type;
            return 0;
        }

        gRingSaveBackend = RING_SAVE_NONE;
        gRingSaveNorProto = NOR_PROTO_NONE;
        sRingSaveShift = 0;
        return 1;
    }

    /* Distinguish 32 KB SRAM (mirrors at +0x8000) from 64 KB SRAM. */
    orig8k = sram[0x8000];
    sram[0x8000] = (u8)(orig8k ^ 0x5Au);
    if (sram[0] != orig0)
    {
        sram[0x8000] = orig8k;
        sRingSaveShift = 15;
        gRingSaveBackend = RING_SAVE_SRAM32;
    }
    else
    {
        sram[0x8000] = orig8k;
        sRingSaveShift = 16;
        gRingSaveBackend = RING_SAVE_SRAM64;
    }

    /* Probe cart ROM chip for writable NOR flash (batteryless bootleg cart with SRAM). */
    if (ringSave_norHas16MbSpace())
        gRingSaveNorProto = (u8)ringSave_runFromStack((const void*)ringSave_norProbeCore, NOR_PROBE_END, 0, 0);
    else
        gRingSaveNorProto = NOR_PROTO_NONE;
    if (gRingSaveNorProto != NOR_PROTO_NONE)
    {
        u32 sz = ringSave_sramSize();
        gRingSaveBackend = RING_SAVE_BATTERYLESS;
        /* If SRAM lost power (no valid records), restore from ROM save slot. */
        if (!ringSave_hasValidRecord(sram, sz) &&
            ringSave_hasValidRecord(ROM_SLOT_U8, sz))
        {
            for (i = 0; i < sz; i++)
                sram[i] = ROM_SLOT_U8[i];
        }
    }

    ProgramFlashSector = ringSave_programSector;
    EraseFlashSector = ringSave_eraseSector;
    EraseFlashChip = ringSave_eraseChip;
    gFlash = &DefaultFlash.type;
    return 0;
}

void ringSave_read(u16 sectorNum, u32 offset, void* dest, u32 size)
{
    u8* out = (u8*)dest;
    u32 mask = ringSave_sramSize() - 1u;
    u32 addr = (((u32)sectorNum << 12) + offset) & mask;
    u32 i;

    if (gRingSaveBackend == RING_SAVE_NOR_DIRECT)
    {
        BUS_CPTR8 src = BUS_CCAST8(ringSave_norSlotAddr(sNorSlot));
        for (i = 0; i < size; i++)
        {
            out[i] = src[addr];
            addr = (addr + 1u) & mask;
        }
        return;
    }

    ringSave_setSramWait();
    for (i = 0; i < size; i++)
    {
        out[i] = SRAM_BASE_PTR[addr];
        addr = (addr + 1u) & mask;
    }
}

u32 ringSave_verifySector(u16 sectorNum, u8* src)
{
    u32 mask = ringSave_sramSize() - 1u;
    u32 base = ((u32)sectorNum << 12) & mask;
    u32 i;

    if (gRingSaveBackend == RING_SAVE_NOR_DIRECT)
    {
        BUS_CPTR8 tgt = BUS_CCAST8(ringSave_norSlotAddr(sNorSlot));
        for (i = 0; i < 0x1000u; i++)
        {
            if (tgt[(base + i) & mask] != src[i])
                return BUS_ADDR(tgt + ((base + i) & mask));
        }
        return 0;
    }

    ringSave_setSramWait();
    for (i = 0; i < 0x1000u; i++)
    {
        if (SRAM_BASE_PTR[(base + i) & mask] != src[i])
            return BUS_ADDR(SRAM_BASE_PTR + ((base + i) & mask));
    }
    return 0;
}

u16 ringSave_programSector(u16 sectorNum, u8* src)
{
    if (gRingSaveBackend == RING_SAVE_NOR_DIRECT && gRingSaveNorProto != NOR_PROTO_NONE)
    {
        NorPingPongArgs args;
        u8 nextSlot = (u8)(sNorSlot ^ 1u);
        u32 nextGen = sNorGen + 1u;
        if (nextGen == 0 || nextGen == 0xFFFFFFFFu) nextGen = 1u;

        args.srcSlotAddr = ringSave_norSlotAddr(sNorSlot);
        args.dstSlotAddr = ringSave_norSlotAddr(nextSlot);
        args.newGen = nextGen;
        args.sectorSrc = src;
        args.sectorNum = (u16)(sectorNum & 0xFu);
        args.eraseOnly = 0;

        ringSave_runFromStack((const void*)ringSave_norPingPongCore, NOR_PINGPONG_END, gRingSaveNorProto, (NorArgU)&args);
        sNorSlot = nextSlot;
        sNorGen = nextGen;
        return 0;
    }

    {
        BUS_PTR8 sram = SRAM_BASE_PTR;
        u32 size = ringSave_sramSize();
        u32 mask = size - 1u;
        u32 base = ((u32)sectorNum << 12) & mask;
        u32 i;

        ringSave_setSramWait();
        for (i = 0; i < 0x1000u; i++)
            sram[(base + i) & mask] = src[i];

        if (gRingSaveBackend == RING_SAVE_BATTERYLESS && gRingSaveNorProto != NOR_PROTO_NONE)
            ringSave_runFromStack((const void*)ringSave_norFlushCore, NOR_FLUSH_END, gRingSaveNorProto, size);
    }

    return 0;
}

u16 ringSave_eraseSector(u16 sectorNum)
{
    if (gRingSaveBackend == RING_SAVE_NOR_DIRECT)
        return 0;

    {
        BUS_PTR8 sram = SRAM_BASE_PTR;
        u32 mask = ringSave_sramSize() - 1u;
        u32 base = ((u32)sectorNum << 12) & mask;
        u32 i;

        ringSave_setSramWait();
        for (i = 0; i < 0x1000u; i++)
            sram[(base + i) & mask] = 0xFFu;
    }
    return 0;
}

u16 ringSave_eraseChip(void)
{
    if (gRingSaveBackend == RING_SAVE_NOR_DIRECT && gRingSaveNorProto != NOR_PROTO_NONE)
    {
        NorPingPongArgs args;
        u8 nextSlot = (u8)(sNorSlot ^ 1u);
        u32 nextGen = sNorGen + 1u;
        if (nextGen == 0 || nextGen == 0xFFFFFFFFu) nextGen = 1u;

        args.srcSlotAddr = ringSave_norSlotAddr(sNorSlot);
        args.dstSlotAddr = ringSave_norSlotAddr(nextSlot);
        args.newGen = nextGen;
        args.sectorSrc = 0;
        args.sectorNum = 0;
        args.eraseOnly = 1;

        ringSave_runFromStack((const void*)ringSave_norPingPongCore, NOR_PINGPONG_END, gRingSaveNorProto, (NorArgU)&args);
        sNorSlot = nextSlot;
        sNorGen = nextGen;
        return 0;
    }

    {
        BUS_PTR8 sram = SRAM_BASE_PTR;
        u32 size = ringSave_sramSize();
        u32 i;

        ringSave_setSramWait();
        for (i = 0; i < size; i++)
            sram[i] = 0xFFu;

        if (gRingSaveBackend == RING_SAVE_BATTERYLESS && gRingSaveNorProto != NOR_PROTO_NONE)
            ringSave_runFromStack((const void*)ringSave_norFlushCore, NOR_FLUSH_END, gRingSaveNorProto, size);
    }

    return 0;
}

#endif /* MKSC_RING */
