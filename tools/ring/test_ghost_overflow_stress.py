#!/usr/bin/env python3
"""Brutal ARM7TDMI stress test for Ghost Archive Two-Stage Tuple+LZSS compression,
Dynamic Bucket Spillover (0x20..0x29), All-40 Input-Dense Ghosts, and Byte-Aware
Traded Ghost Spillover & Eviction (0x40/0x41)."""
import argparse
import json
import subprocess
from pathlib import Path


HARNESS_C = r'''
#include "common.h"
#include "ringGhostArchive.h"

/* Minimal Flash64 16-sector (64 KiB) mock backing store in EWRAM. */
#define MOCK_SECTORS 16u
static u8 sFlash[MOCK_SECTORS][4096];
static s8 sTocPlayer[10];
static s8 sTocTraded[2];
static u8 sNextPhys;

/* Symbols expected by src/ringGhostArchive.c */
u32 ring_ewramScratch[128];

/* Mock flashStorage_gState at 0x02032B50? No, ringGhostArchive.c references
 * flashStorage_readRecord / flashStorage_writeRecord / ReadFlash / flashStorage_gState. */
typedef struct {
    u8 initialized;
    u8 pad[3];
    s8 sectorByRecord[0x48];
} MockFlashState;

/* Provide minimal gFlashStorage / ReadFlash / flashStorage_* stubs matching ringGhostArchive.c */
u8 gFlashStorage[64];

void ReadFlash(u16 sectorNum, u32 offset, u8* dest, u32 size)
{
    u32 i;
    if (sectorNum >= MOCK_SECTORS || offset + size > 4096u)
        return;
    for (i = 0; i < size; i++)
        dest[i] = sFlash[sectorNum][offset + i];
}

static s8* recSlotPtr(u16 recId)
{
    if (recId >= 0x20u && recId <= 0x29u)
        return &sTocPlayer[recId - 0x20u];
    if (recId == 0x40u || recId == 0x41u)
        return &sTocTraded[recId - 0x40u];
    return 0;
}

bool32 flashStorage_readRecord(u16 recordId, u8* dst)
{
    s8* p = recSlotPtr(recordId);
    u32 i;
    if (!p || *p < 0)
        return FALSE;
    for (i = 0; i < 4096u; i++)
        dst[i] = sFlash[(u32)*p][i];
    return TRUE;
}

bool32 flashStorage_writeRecord(u16 recordId, u8* src)
{
    s8* p = recSlotPtr(recordId);
    u32 i;
    if (!p)
        return FALSE;
    if (*p < 0)
    {
        if (sNextPhys >= MOCK_SECTORS)
            return FALSE;
        *p = (s8)(sNextPhys++);
    }
    ringGhost_finalizeSectorChecksum(src);
    for (i = 0; i < 4096u; i++)
        sFlash[(u32)*p][i] = src[i];
    /* Keep gFlashStorage TOC mirrors in sync for tocPlayerSector/tocTradedSector */
    if (recordId >= 0x20u && recordId <= 0x29u)
        *(volatile s8*)(0x02032B50u + 0x0Eu + (recordId - 0x20u)) = *p;
    else if (recordId == 0x40u || recordId == 0x41u)
        *(volatile s8*)(0x02032B50u + 0x18u + (recordId - 0x40u)) = *p;
    return TRUE;
}

/* Stubs for stock symbols referenced by UI helpers in ringGhostArchive.c */
s32 sub_805C680(u8* dst, u8 slot) { (void)dst; (void)slot; return 1; }
bool32 flashStorage_readFallbackRecord(u16 recId, u8* dst) { return flashStorage_readRecord(recId, dst); }
u16 gSaveData[128];
u8 gMobileExtraData[64];
bool32 ringSettings_unlockAll(void) { return TRUE; }
u8 gRingMirrorMode;

static void resetFlash(void)
{
    u32 s, i;
    for (s = 0; s < MOCK_SECTORS; s++)
        for (i = 0; i < 4096u; i++)
            sFlash[s][i] = 0xFFu;
    for (i = 0; i < 10u; i++)
    {
        sTocPlayer[i] = -1;
        *(volatile s8*)(0x02032B50u + 0x0Eu + i) = -1;
    }
    for (i = 0; i < 2u; i++)
    {
        sTocTraded[i] = -1;
        *(volatile s8*)(0x02032B50u + 0x18u + i) = -1;
    }
    *(volatile u8*)0x030023DCu = 1u; /* flashReady() = TRUE */
    sNextPhys = 0u;
}

/* Deterministic PRNG for synthetic input-dense ghosts */
static u32 sRng;
static u32 nextRng(void)
{
    sRng = sRng * 1664525u + 1013904223u;
    return sRng;
}

/* Build a valid 4096-byte MKSC ghost sector:
 * mode 0 = realistic high-density driving (numTuples in 900..1100, 10 realistic button combos,
 *          realistic steering/drift bursts that repeat across laps -> Tuple+LZSS friendly)
 * mode 1 = adversarial worst-case max-entropy (1,351 tuples, 24 distinct button combos,
 *          random durations 1..254 -> genuinely incompressible past ~1,400-1,800 B!) */
static void buildSyntheticGhost(u8* buf4096, u8 trackId, u32 seed, u32 numTuples, u32 adversarial)
{
    static const u16 realisticKeys[10] = {
        0x0001, 0x0011, 0x0021, 0x0101, 0x0111, 0x0121, 0x0201, 0x0211, 0x0221, 0x0003
    };
    u32 i, pos;
    u32 totalFrames = 0u;

    for (i = 0; i < 4096u; i++)
        buf4096[i] = 0u;

    sRng = seed;
    buf4096[0x08] = (u8)(seed & 7u); /* charId */
    buf4096[0x11] = trackId;
    buf4096[0x12] = 9u;              /* mkscGhostVer = 9 */
    buf4096[0x14] = (u8)'T';
    buf4096[0x15] = (u8)'S';
    buf4096[0x16] = (u8)'T';

    if (numTuples > 1350u)
        numTuples = 1350u;

    pos = 40u; /* 8-byte log hdr + 32-byte ghost hdr */
    for (i = 0; i < numTuples; i++)
    {
        u16 k;
        u8 dur;
        if (!adversarial)
        {
            /* Realistic 3-lap driving: repeating cornering sequences with slight lap jitter */
            u32 lapIdx = i % 340u;
            u32 h = (lapIdx * 2654435761u) ^ (seed * 97u);
            if ((nextRng() & 15u) == 0u) h ^= nextRng();
            k = realisticKeys[h % 10u];
            dur = (u8)(1u + ((h >> 8) % 14u));
        }
        else
        {
            /* Adversarial max-entropy: 24 distinct key combos + full 1..254 duration range */
            u32 r = nextRng();
            k = (u16)(1u | ((r & 0x1Fu) << 4) | ((r & 0x06u) << 7));
            dur = (u8)(1u + ((r >> 16) % 254u));
        }
        buf4096[pos++] = (u8)(k & 0xFFu);
        buf4096[pos++] = (u8)(k >> 8);
        buf4096[pos++] = dur;
        totalFrames += dur;
    }
    /* Strict MKSC terminator (0, 0, 0xFF) */
    buf4096[pos++] = 0u;
    buf4096[pos++] = 0u;
    buf4096[pos++] = 0xFFu;

    if (totalFrames > 60000u)
        totalFrames = 60000u;
    buf4096[0x0A] = (u8)(totalFrames & 0xFFu);
    buf4096[0x0B] = (u8)(totalFrames >> 8);
}

static bool32 memEq(const u8* a, const u8* b, u32 n)
{
    u32 i;
    for (i = 0; i < n; i++)
        if (a[i] != b[i]) return FALSE;
    return TRUE;
}

static u8 sGhostSrc[4096];
static u8 sGhostOut[4096];
static u8 sGhostSaved[40];

#define FAIL(code, a, b) do { \
    res[0] = 0xBAD00000u | (u32)(code); \
    res[1] = (u32)(a); \
    res[2] = (u32)(b); \
    for (;;) {} \
} while (0)

int main(void)
{
    volatile u32* res = (volatile u32*)0x02000000;
    u32 t, i;
    u32 savedRealistic = 0u;
    u32 savedAdversarial = 0u;
    u32 lzUsedCount = 0u;
    u32 spilledCount = 0u;

    /* ===== TEST 1: Single home-bucket overflow (4 adversarial 1,351-tuple ghosts in bucket 0) ===== */
    resetFlash();
    {
        static const u8 b0Tracks[4] = { 4u, 5u, 32u, 33u }; /* all map to homeBucket 0 */
        for (i = 0; i < 4u; i++)
        {
            buildSyntheticGhost(sGhostSrc, b0Tracks[i], 0x100u + i * 31u, 1351u, 1u);
            if (!ringGhost_hookWrite(0x20u, sGhostSrc))
                FAIL(1, i, b0Tracks[i]);
        }
        /* Verify all 4 exist, headers match, full payloads roundtrip bit-for-bit, and >=1 spilled! */
        for (i = 0; i < 4u; i++)
        {
            u8 trk = b0Tracks[i];
            s32 dense = ringGhost_trackToDense(trk);
            u8 vslot = (u8)(RING_GHOST_VSLOT_BASE + (u32)dense);
            u8 hdr32[32];
            buildSyntheticGhost(sGhostSrc, trk, 0x100u + i * 31u, 1351u, 1u);
            if (ringGhost_hookFindTrack(trk) != (s32)vslot)
                FAIL(2, i, trk);
            if (ringGhost_hookReadHeader(hdr32, vslot) != 0)
                FAIL(3, i, trk);
            if (!memEq(hdr32, sGhostSrc + 8u, 32u))
                FAIL(4, i, trk);
            if (!ringGhost_hookLoadBySlot(vslot, sGhostOut))
                FAIL(5, i, trk);
            if (!memEq(sGhostOut + 8u, sGhostSrc + 8u, 4088u))
                FAIL(6, i, trk);
        }
        /* Bucket 0 alone cannot hold 4 adversarial 1,351-tuple ghosts -> must have spilled to >=2 sectors */
        if (sNextPhys < 2u)
            FAIL(7, sNextPhys, 2u);
        /* Overwrite a spilled ghost (b0Tracks[3]) with a smaller ghost and verify zero duplicates across all 10 sectors */
        buildSyntheticGhost(sGhostSrc, b0Tracks[3], 0x777u, 200u, 0u);
        if (!ringGhost_hookWrite(0x20u, sGhostSrc))
            FAIL(8, b0Tracks[3], 0u);
        {
            u32 b, copies = 0u;
            for (b = 0; b < 10u; b++)
            {
                if (sTocPlayer[b] >= 0)
                {
                    const RingGhostPackHeader* h = (const RingGhostPackHeader*)(sFlash[(u32)sTocPlayer[b]] + 8u);
                    u32 e;
                    for (e = 0; e < h->entryCount; e++)
                        if (h->entries[e].trackId == b0Tracks[3])
                            copies++;
                }
            }
            if (copies != 1u)
                FAIL(9, b0Tracks[3], copies);
            if (!ringGhost_hookLoadBySlot((u8)(RING_GHOST_VSLOT_BASE + (u32)ringGhost_trackToDense(b0Tracks[3])), sGhostOut) ||
                !memEq(sGhostOut + 8u, sGhostSrc + 8u, 4088u))
                FAIL(9, b0Tracks[3], 99u);
        }
    }

    res[7] = 1u;
    /* ===== TEST 2: All 40 tracks with realistic high-density 1,000-tuple ghosts ===== */
    resetFlash();
    for (t = 0; t < 40u; t++)
    {
        u8 trk = ringGhost_denseToTrack((u8)t);
        res[7] = 0x200u + t;
        buildSyntheticGhost(sGhostSrc, trk, 0x2000u + t * 137u, 1000u, 0u);
        if (!ringGhost_hookWrite((u16)(0x20u + ringGhost_denseToBucket((u8)t)), sGhostSrc))
        {
            const RingGhostPackHeader* h0 = (const RingGhostPackHeader*)(sFlash[(u32)sTocPlayer[0]] + 8u);
            res[3] = h0->entryCount;
            res[4] = h0->dataEnd;
            res[5] = h0->entries[0].compSize;
            res[6] = h0->entries[0].origSize;
            FAIL(10, t, trk);
        }
        savedRealistic++;
    }
    res[7] = 0x250u;
    /* Verify ALL 40/40 roundtrip bit-exact and count Tuple+LZSS usage */
    for (t = 0; t < 40u; t++)
    {
        u8 trk = ringGhost_denseToTrack((u8)t);
        u8 vslot = (u8)(RING_GHOST_VSLOT_BASE + t);
        buildSyntheticGhost(sGhostSrc, trk, 0x2000u + t * 137u, 1000u, 0u);
        if (!ringGhost_hookLoadBySlot(vslot, sGhostOut))
            FAIL(11, t, trk);
        if (!memEq(sGhostOut + 8u, sGhostSrc + 8u, 4088u))
            FAIL(12, t, trk);
    }
    /* Count Tuple+LZSS entries across all 10 sectors */
    for (i = 0; i < 10u; i++)
    {
        if (sTocPlayer[i] >= 0)
        {
            const RingGhostPackHeader* h = (const RingGhostPackHeader*)(sFlash[(u32)sTocPlayer[i]] + 8u);
            u32 e;
            for (e = 0; e < h->entryCount; e++)
            {
                if (h->entries[e].origSize & RING_GHOST_CODEC_TUPLE_LZ)
                    lzUsedCount++;
                if (ringGhost_denseToBucket((u8)ringGhost_trackToDense(h->entries[e].trackId)) != i)
                    spilledCount++;
            }
        }
    }
    if (savedRealistic != 40u || lzUsedCount == 0u)
        FAIL(13, savedRealistic, lzUsedCount);

    res[7] = 0x300u;
    /* ===== TEST 3: All 40 tracks with ADVERSARIAL max-entropy 1,351-tuple ghosts ===== */
    resetFlash();
    for (t = 0; t < 40u; t++)
        sGhostSaved[t] = 0u;
    for (t = 0; t < 40u; t++)
    {
        u8 trk = ringGhost_denseToTrack((u8)t);
        res[7] = 0x300u + t;
        buildSyntheticGhost(sGhostSrc, trk, 0x9000u + t * 251u, 1351u, 1u);
        if (ringGhost_hookWrite((u16)(0x20u + ringGhost_denseToBucket((u8)t)), sGhostSrc))
        {
            sGhostSaved[t] = 1u;
            savedAdversarial++;
        }
    }
    res[7] = 0x350u;
    /* Max-entropy 1,350-tuple ghosts are ~3.5-3.8 KiB each, so at least 10 fit across the
     * 10 sectors (matching stock's 10-sector capacity), and every saved ghost MUST be 100%
     * intact (zero corruption when later adversarial ghosts overflow all 10 sectors)! */
    if (savedAdversarial < 10u)
        FAIL(20, savedAdversarial, 10u);
    for (t = 0; t < 40u; t++)
    {
        if (!sGhostSaved[t]) continue;
        {
            u8 trk = ringGhost_denseToTrack((u8)t);
            u8 vslot = (u8)(RING_GHOST_VSLOT_BASE + t);
            buildSyntheticGhost(sGhostSrc, trk, 0x9000u + t * 251u, 1351u, 1u);
            if (!ringGhost_hookLoadBySlot(vslot, sGhostOut))
                FAIL(21, t, trk);
            if (!memEq(sGhostOut + 8u, sGhostSrc + 8u, 4088u))
                FAIL(22, t, trk);
        }
    }

    res[7] = 0x400u;
    /* ===== TEST 4: Traded ghost byte-aware spillover & eviction (0x40 / 0x41) ===== */
    resetFlash();
    for (i = 0; i < 8u; i++)
    {
        u8 trk = (u8)(4u + i);
        res[7] = 0x400u + i;
        buildSyntheticGhost(sGhostSrc, trk, 0x5000u + i * 73u, 1351u, 1u);
        /* Always target 0x40 to force spillover to 0x41 and then byte-aware eviction! */
        if (!ringGhost_hookWrite(0x40u, sGhostSrc))
            FAIL(30, i, trk);
    }
    /* Verify the newest traded ghost (track 11) is present and bit-exact, and all stored entries decode cleanly */
    {
        u32 fb, foundLatest = 0u, totalTraded = 0u;
        for (fb = 0; fb < 2u; fb++)
        {
            if (sTocTraded[fb] >= 0)
            {
                const RingGhostPackHeader* h = (const RingGhostPackHeader*)(sFlash[(u32)sTocTraded[fb]] + 8u);
                u32 e;
                for (e = 0; e < h->entryCount; e++)
                {
                    u8 trk = h->entries[e].trackId;
                    u8 vslot = (u8)(RING_GHOST_TRADED_VSLOT_BASE + fb * 4u + e);
                    buildSyntheticGhost(sGhostSrc, trk, 0x5000u + (u32)(trk - 4u) * 73u, 1351u, 1u);
                    if (!ringGhost_hookLoadBySlot(vslot, sGhostOut))
                        FAIL(31, fb, e);
                    if (!memEq(sGhostOut + 8u, sGhostSrc + 8u, 4088u))
                        FAIL(32, fb, trk);
                    if (trk == 11u) foundLatest = 1u;
                    totalTraded++;
                }
            }
        }
        if (!foundLatest || totalTraded < 2u)
            FAIL(33, foundLatest, totalTraded);
    }

    res[0] = 0x600DC0DEu;
    res[1] = savedRealistic;
    res[2] = lzUsedCount;
    res[3] = savedAdversarial;
    res[4] = spilledCount;
    for (;;) {}
}
'''


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', required=True, type=Path)
    p.add_argument('--results', type=Path, default=Path('/tmp/ghost_overflow_stress'))
    a = p.parse_args()
    root = Path(__file__).resolve().parents[2]
    a.results.mkdir(parents=True, exist_ok=True)

    (a.results / 'main.c').write_text(HARNESS_C)
    lib = subprocess.check_output(['arm-none-eabi-gcc', '-print-libgcc-file-name'], text=True).strip().rsplit('/', 1)[0]
    cflags = ['-mcpu=arm7tdmi', '-mthumb', '-mthumb-interwork', '-O3', '-std=gnu89',
              '-DMKSC_RING=1', '-fwrapv', '-fno-strict-aliasing', '-ffreestanding', '-fno-builtin',
              '-ffunction-sections', '-fdata-sections',
              '-I' + str(root / 'src'), '-I' + str(root / 'include'), '-I' + str(root / 'lib')]
    cmds = [
        ['arm-none-eabi-as', '-mcpu=arm7tdmi', '-o', str(a.results / 'start.o'), str(root / 'tools/ring-poc/start.s')],
        ['arm-none-eabi-gcc', *cflags, '-c', str(a.results / 'main.c'), '-o', str(a.results / 'main.o')],
        ['arm-none-eabi-gcc', *cflags, '-c', str(root / 'src/ringGhostArchive.c'), '-o', str(a.results / 'ga.o')],
        ['arm-none-eabi-ld', '--gc-sections', '-T', str(root / 'tools/ring-poc/link.ld'),
         '-o', str(a.results / 'ghost_stress.elf'),
         str(a.results / 'start.o'), str(a.results / 'main.o'), str(a.results / 'ga.o'),
         '-L' + lib, '-lgcc'],
        ['arm-none-eabi-objcopy', '-O', 'binary', str(a.results / 'ghost_stress.elf'), str(a.results / 'ghost_stress.gba')],
        [str(root / 'tools/gbafix/gbafix'), str(a.results / 'ghost_stress.gba'), '-p', '-tGHSTRESS', '--silent'],
    ]
    for c in cmds:
        r = subprocess.run(c, cwd=root, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f'Build failed: {c}\n{r.stderr}')

    proc = subprocess.run([
        str(a.runner), '--rom', str(a.results / 'ghost_stress.gba'),
        '--bios', str(a.bios), '--players', '1', '--frames', '6000',
        '--dump', '0x02000000', '--dump-words', '8',
    ], capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    v = json.loads(proc.stdout)['nodes'][0]['dump']
    assert v[0] == 0x600DC0DE, f'FAIL ghost overflow stress: {[hex(x) for x in v[:8]]}'
    print(f'PASS Ghost Overflow & All-40 Stress: 4/4 bucket-0 overflow spilled cleanly, '
          f'{v[1]}/40 high-density 1000-tuple ghosts saved (Tuple+LZSS used on {v[2]}/40, spilled={v[4]}), '
          f'{v[3]}/40 adversarial max-entropy 1351-tuple ghosts saved with 0 corruption on pool-full, '
          f'traded byte-aware spillover & eviction PASS')


if __name__ == '__main__':
    main()
