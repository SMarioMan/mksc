#include "gba/gba.h"
#include "gba/flash_internal.h"
#include "ringSave.h"

#define SRAM_BASE_PTR ((vu8*)0x0E000000)
#define ROM_BASE_U16  ((vu16*)0x08000000)
#define ROM_SLOT_U8   ((const vu8*)RING_SAVE_ROM_SLOT_ADDR)

#define NOR_PROTO_NONE          0
#define NOR_PROTO_INTEL         1
#define NOR_PROTO_AMD_STD       2 /* word offsets 0x555 / 0x2AA, data 0xAA / 0x55 */
#define NOR_PROTO_AMD_EXT       3 /* word offsets 0x5555 / 0x2AAA, data 0xAA / 0x55 */
#define NOR_PROTO_AMD_STD_SWAP  4 /* word offsets 0x555 / 0x2AA, D0/D1 swapped 0xA9 / 0x56 */
#define NOR_PROTO_AMD_EXT_SWAP  5 /* word offsets 0x5555 / 0x2AAA, D0/D1 swapped 0xA9 / 0x56 */

#define NOR_CMD_PROBE  0
#define NOR_CMD_FLUSH  1

u8 gRingSaveBackend;
u8 gRingSaveNorProto;
static u32 sRingSaveSize;

extern u16 (*ProgramFlashSector)(u16 sectorNum, u8* src);
extern u16 (*EraseFlashChip)(void);
extern u16 (*EraseFlashSector)(u16 sectorNum);
extern const struct FlashType* gFlash;

static u32 ringSave_sramSize(void)
{
    return sRingSaveSize ? sRingSaveSize : 0x10000u;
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
static int ringSave_hasValidRecord(const vu8* base, u32 totalSize)
{
    u32 sec;
    u32 sectors = totalSize >> 12;

    for (sec = 0; sec < sectors; sec++)
    {
        const vu8* p = base + (sec << 12);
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

/*
 * Self-contained position-independent NOR flash helper copied onto the IWRAM
 * stack before execution so ROM is never read during flash command cycles.
 *
 * cmd == NOR_CMD_PROBE: returns detected NOR_PROTO_* (0 if ROM is read-only).
 * cmd == NOR_CMD_FLUSH: erases 128KB block at RING_SAVE_ROM_SLOT_ADDR and
 *                       programs `len` bytes from SRAM into it using `proto`.
 */
__attribute__((noinline, optimize("Os")))
static u32 ringSave_norExecCore(u32 cmd, u32 proto, u32 len)
{
    vu16* rom = (vu16*)0x08000000;
    vu16* slot = (vu16*)RING_SAVE_ROM_SLOT_ADDR;
    vu8* sram = (vu8*)0x0E000000;
    u32 timeout;
    u32 i;

    if (cmd == NOR_CMD_PROBE)
    {
        u16 orig0;
        u16 orig1;
        u16 m, d;
        u32 p;

        rom[0] = 0x00F0;
        rom[0] = 0x00FF;
        orig0 = rom[0];
        orig1 = rom[1];

        /* 1. Try Intel / Sharp / Micron StrataFlash (0x0090 -> Read ID, 0x00FF -> Read Array). */
        rom[0] = 0x0090;
        m = rom[0];
        d = rom[1];
        rom[0] = 0x00FF;
        if ((m != orig0 || d != orig1) &&
            (m == 0x0089 || m == 0x008A || m == 0x00B0 || m == 0x0020 || m == 0x001C))
            return NOR_PROTO_INTEL;

        /* 2. Try AMD/Spansion/Macronix/ST/MSP128 variants (standard & D0/D1-swapped). */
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

    if (cmd == NOR_CMD_FLUSH)
    {
        if (proto == NOR_PROTO_INTEL)
        {
            /* Clear status, unlock block, erase 128KB block at slot. */
            slot[0] = 0x0050;
            slot[0] = 0x0060;
            slot[0] = 0x00D0;
            slot[0] = 0x00FF;
            slot[0] = 0x0020;
            slot[0] = 0x00D0;
            for (timeout = 0x800000; timeout != 0; timeout--)
            {
                if (slot[0] & 0x0080)
                    break;
            }
            slot[0] = 0x0050;
            slot[0] = 0x00FF;

            /* Program halfwords from SRAM. */
            for (i = 0; i < (len >> 1); i++)
            {
                u16 val = (u16)(sram[i * 2] | ((u16)sram[i * 2 + 1] << 8));
                if (val == 0xFFFFu)
                    continue;
                slot[i] = 0x0040;
                slot[i] = val;
                for (timeout = 0x20000; timeout != 0; timeout--)
                {
                    if (slot[i] & 0x0080)
                        break;
                }
            }
            slot[0] = 0x00FF;
            return 0;
        }
        else if (proto >= NOR_PROTO_AMD_STD && proto <= NOR_PROTO_AMD_EXT_SWAP)
        {
            u32 a1 = (proto == NOR_PROTO_AMD_STD || proto == NOR_PROTO_AMD_STD_SWAP) ? 0x555u : 0x5555u;
            u32 a2 = (proto == NOR_PROTO_AMD_STD || proto == NOR_PROTO_AMD_STD_SWAP) ? 0x2AAu : 0x2AAAu;
            u16 d1 = (proto == NOR_PROTO_AMD_STD_SWAP || proto == NOR_PROTO_AMD_EXT_SWAP) ? 0x00A9u : 0x00AAu;
            u16 d2 = (proto == NOR_PROTO_AMD_STD_SWAP || proto == NOR_PROTO_AMD_EXT_SWAP) ? 0x0056u : 0x0055u;

            /* Reset & sector erase at slot. */
            rom[0] = 0x00F0;
            rom[a1] = d1;
            rom[a2] = d2;
            rom[a1] = 0x0080;
            rom[a1] = d1;
            rom[a2] = d2;
            slot[0] = 0x0030;
            /* Wait >100 us (tSEA is 50 us on S29GL/MSP128) before polling status. */
            for (timeout = 2048; timeout != 0; timeout--)
                __asm__ volatile("nop");
            for (timeout = 0x800000; timeout != 0; timeout--)
            {
                u16 s1 = slot[0];
                u16 s2 = slot[0];
                if (((s1 ^ s2) & 0x0040u) == 0 && s2 == 0xFFFFu)
                    break;
            }
            rom[0] = 0x00F0;

            /* Program halfwords from SRAM. */
            for (i = 0; i < (len >> 1); i++)
            {
                u16 val = (u16)(sram[i * 2] | ((u16)sram[i * 2 + 1] << 8));
                if (val == 0xFFFFu)
                    continue;
                rom[a1] = d1;
                rom[a2] = d2;
                rom[a1] = 0x00A0;
                slot[i] = val;
                __asm__ volatile("nop");
                for (timeout = 0x20000; timeout != 0; timeout--)
                {
                    u16 s1 = slot[i];
                    u16 s2 = slot[i];
                    if (((s1 ^ s2) & 0x0040u) == 0 && s2 == val)
                        break;
                }
            }
            rom[0] = 0x00F0;
            return 0;
        }
    }

    return 0;
}

__attribute__((noinline))
static void ringSave_norExecCoreEnd(void)
{
}

static u32 ringSave_runNorFromStack(u32 cmd, u32 proto, u32 len)
{
    u16 codeBuf[512];
    u32 srcAddr = (u32)ringSave_norExecCore & ~1u;
    u32 endAddr = (u32)ringSave_norExecCoreEnd & ~1u;
    u32 halfwords = (endAddr - srcAddr) >> 1;
    u32 i;
    u16 savedIme;
    u16 savedWait;
    u32 (*fn)(u32, u32, u32);
    u32 result;

    if (halfwords == 0 || halfwords > 512)
        return 0;

    for (i = 0; i < halfwords; i++)
        codeBuf[i] = ((const u16*)srcAddr)[i];

    fn = (u32 (*)(u32, u32, u32))((u32)codeBuf | ((u32)ringSave_norExecCore & 1u));

    savedIme = REG_IME;
    REG_IME = 0;
    {
        u16 savedTm0 = REG_TM0CNT_H;
        u16 savedTm1 = REG_TM1CNT_H;
        REG_TM0CNT_H = (u16)(savedTm0 & ~TIMER_ENABLE);
        REG_TM1CNT_H = (u16)(savedTm1 & ~TIMER_ENABLE);

        savedWait = REG_WAITCNT;
        /* Safe slow waitstates with prefetch disabled for NOR flash commands. */
        REG_WAITCNT = (savedWait & ~(WAITCNT_SRAM_MASK | WAITCNT_WS0_N_MASK | (1 << 4) | WAITCNT_PREFETCH_ENABLE))
                      | WAITCNT_SRAM_8 | WAITCNT_WS0_N_8 | WAITCNT_WS0_S_2;

        result = fn(cmd, proto, len);

        REG_WAITCNT = savedWait;
        REG_TM0CNT_H = savedTm0;
        REG_TM1CNT_H = savedTm1;
    }
    REG_IME = savedIme;
    return result;
}

u16 ringSave_detectFallback(void)
{
    vu8* sram = SRAM_BASE_PTR;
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
        gRingSaveBackend = RING_SAVE_NONE;
        gRingSaveNorProto = NOR_PROTO_NONE;
        sRingSaveSize = 0;
        return 1;
    }

    /* Distinguish 32 KB SRAM (mirrors at +0x8000) from 64 KB SRAM. */
    orig8k = sram[0x8000];
    sram[0x8000] = (u8)(orig8k ^ 0x5Au);
    if (sram[0] != orig0)
    {
        sram[0x8000] = orig8k;
        sRingSaveSize = 0x8000u;
        gRingSaveBackend = RING_SAVE_SRAM32;
    }
    else
    {
        sram[0x8000] = orig8k;
        sRingSaveSize = 0x10000u;
        gRingSaveBackend = RING_SAVE_SRAM64;
    }

    /* Probe cart ROM chip for writable NOR flash (batteryless bootleg cart). */
    gRingSaveNorProto = (u8)ringSave_runNorFromStack(NOR_CMD_PROBE, 0, 0);
    if (gRingSaveNorProto != NOR_PROTO_NONE)
    {
        gRingSaveBackend = RING_SAVE_BATTERYLESS;
        /* If SRAM lost power (no valid records), restore from ROM save slot. */
        if (!ringSave_hasValidRecord(sram, sRingSaveSize) &&
            ringSave_hasValidRecord(ROM_SLOT_U8, sRingSaveSize))
        {
            for (i = 0; i < sRingSaveSize; i++)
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
    vu8* sram = SRAM_BASE_PTR;
    u8* out = (u8*)dest;
    u32 mask = ringSave_sramSize() - 1u;
    u32 addr = (((u32)sectorNum << 12) + offset) & mask;
    u32 i;

    ringSave_setSramWait();
    for (i = 0; i < size; i++)
    {
        out[i] = sram[addr];
        addr = (addr + 1u) & mask;
    }
}

u32 ringSave_verifySector(u16 sectorNum, u8* src)
{
    vu8* sram = SRAM_BASE_PTR;
    u32 mask = ringSave_sramSize() - 1u;
    u32 base = ((u32)sectorNum << 12) & mask;
    u32 i;

    ringSave_setSramWait();
    for (i = 0; i < 0x1000u; i++)
    {
        if (sram[(base + i) & mask] != src[i])
            return (u32)(sram + ((base + i) & mask));
    }
    return 0;
}

u16 ringSave_programSector(u16 sectorNum, u8* src)
{
    vu8* sram = SRAM_BASE_PTR;
    u32 size = ringSave_sramSize();
    u32 mask = size - 1u;
    u32 base = ((u32)sectorNum << 12) & mask;
    u32 i;

    ringSave_setSramWait();
    for (i = 0; i < 0x1000u; i++)
        sram[(base + i) & mask] = src[i];

    if (gRingSaveBackend == RING_SAVE_BATTERYLESS && gRingSaveNorProto != NOR_PROTO_NONE)
        ringSave_runNorFromStack(NOR_CMD_FLUSH, gRingSaveNorProto, size);

    return 0;
}

u16 ringSave_eraseSector(u16 sectorNum)
{
    vu8* sram = SRAM_BASE_PTR;
    u32 mask = ringSave_sramSize() - 1u;
    u32 base = ((u32)sectorNum << 12) & mask;
    u32 i;

    ringSave_setSramWait();
    for (i = 0; i < 0x1000u; i++)
        sram[(base + i) & mask] = 0xFFu;
    return 0;
}

u16 ringSave_eraseChip(void)
{
    vu8* sram = SRAM_BASE_PTR;
    u32 size = ringSave_sramSize();
    u32 i;

    ringSave_setSramWait();
    for (i = 0; i < size; i++)
        sram[i] = 0xFFu;

    if (gRingSaveBackend == RING_SAVE_BATTERYLESS && gRingSaveNorProto != NOR_PROTO_NONE)
        ringSave_runNorFromStack(NOR_CMD_FLUSH, gRingSaveNorProto, size);

    return 0;
}
