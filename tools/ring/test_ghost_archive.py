#!/usr/bin/env python3
"""Verify LZSS Multi-Ghost Archive (4 ghosts per 4 KiB Flash64 sector) and US+EU BPS1 patch zero-leak round-trips."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/release'))
from bps import apply_bps, create_bps, verify_no_rom_leak


HARNESS = r'''
#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <assert.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef int8_t s8;
typedef int16_t s16;
typedef int32_t s32;
typedef uint32_t bool32;
#define TRUE 1
#define FALSE 0
#define MKSC_RING 1

#include "ringGhostArchive.h"

int main(void) {
    static u8 sector[RING_GHOST_SECTOR_SIZE];
    static u8 ghosts[4][4000];
    static u8 decoded[4000];
    ringGhost_initSector(sector, 0x0020);
    assert(ringGhost_isArchiveSector(sector));
    assert(ringGhost_count(sector) == 0);

    /* Generate 4 realistic MKSC Time Trial ghost streams (header + steering runs + zero tail). */
    for (int g = 0; g < 4; g++) {
        memset(ghosts[g], 0, sizeof(ghosts[g]));
        ghosts[g][0] = (u8)(0x50 + g);
        ghosts[g][1] = (u8)(g * 3);
        for (int i = 16; i < 1400; i++) {
            /* Typical MKSC input runs: long stretches of gas + gentle steering */
            ghosts[g][i] = (u8)(((i / (12 + g * 3)) % 5) + g * 16);
        }
        bool32 ok = ringGhost_store(sector, (u8)(g * 5), (u8)g, (u32)(3600 + g * 123),
                                    ghosts[g], sizeof(ghosts[g]));
        assert(ok);
    }

    assert(ringGhost_count(sector) == 4);
    ringGhost_finalizeSectorChecksum(sector);

    /* Verify MKSC native sector checksum: (sum of u16 words[1..2047]) ^ 0x2CB4 == words[0] */
    u16 sum = 0;
    for (int i = 2; i < RING_GHOST_SECTOR_SIZE; i += 2) {
        u16 w = (u16)(sector[i] | ((u16)sector[i + 1] << 8));
        sum = (u16)(sum + w);
    }
    u16 stored = (u16)(sector[0] | ((u16)sector[1] << 8));
    assert((u16)(sum ^ 0x2CB4u) == stored);

    /* Verify all 4 ghosts round-trip byte-for-byte identically! */
    for (int g = 0; g < 4; g++) {
        memset(decoded, 0xAA, sizeof(decoded));
        u32 n = ringGhost_load(sector, (u8)(g * 5), decoded, sizeof(decoded));
        assert(n == sizeof(ghosts[g]));
        assert(memcmp(decoded, ghosts[g], sizeof(ghosts[g])) == 0);
    }

    /* Verify in-place upsert replaces track 5 while keeping tracks 0, 10, 15 bit-exact! */
    ghosts[1][20] ^= 0x5A;
    assert(ringGhost_upsert(sector, 5, 1, 3555, ghosts[1], sizeof(ghosts[1])));
    assert(ringGhost_count(sector) == 4);
    for (int g = 0; g < 4; g++) {
        memset(decoded, 0xAA, sizeof(decoded));
        u32 n = ringGhost_load(sector, (u8)(g * 5), decoded, sizeof(decoded));
        assert(n == sizeof(ghosts[g]));
        assert(memcmp(decoded, ghosts[g], sizeof(ghosts[g])) == 0);
    }

    const RingGhostPackHeader* hdr = (const RingGhostPackHeader*)(sector + RING_GHOST_LOG_HDR_SIZE);
    printf("PASS Multi-Ghost Archive: 4 x 4000B ghosts packed into %u / 4096 bytes (%.1fx ratio), upsert + checksum OK, bit-exact round-trip!\n",
           hdr->dataEnd, 16000.0 / (double)hdr->dataEnd);
    return 0;
}
'''


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--rom', type=Path, default=ROOT / 'mksc-ring.gba')
    p.add_argument('--sym', type=Path, default=ROOT / 'mksc-ring.sym')
    p.add_argument('--base-rom', type=Path, default=ROOT / 'baserom.gba')
    a = p.parse_args()

    # 1. Verify GBA ROM contains compiled ringGhostArchive + native save hook symbols
    sym_text = a.sym.read_text()
    for fn in ('ringGhost_compress', 'ringGhost_decompress', 'ringGhost_store',
               'ringGhost_upsert', 'ringGhost_load', 'ringGhost_hookWrite',
               'ringGhost_hookFindTrack', 'ringGhost_hookPickSaveSlot',
               'ringGhost_hookLoadSlot'):
        assert fn in sym_text, f'Missing {fn} in {a.sym}'

    # 2. Compile and run host unit test against src/ringGhostArchive.c
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        # Provide minimal stub headers so src/ringGhostArchive.c compiles identically on host
        (td / 'common.h').write_text('#include <stdint.h>\ntypedef uint8_t u8; typedef uint16_t u16; typedef uint32_t u32; typedef int8_t s8; typedef int16_t s16; typedef int32_t s32; typedef uint32_t bool32;\n#define TRUE 1\n#define FALSE 0\n')
        (td / 'gba').mkdir()
        (td / 'gba/gba.h').write_text('')
        (td / 'gba/types.h').write_text('')
        harness = td / 'harness.c'
        harness.write_text(HARNESS)
        exe = td / 'test_ghost'
        subprocess.run(['gcc', '-O2', '-DMKSC_RING=1', '-DHOST_GHOST_TEST=1',
                        f'-I{td}', f'-I{ROOT / "include"}',
                        str(harness), str(ROOT / 'src/ringGhostArchive.c'), '-o', str(exe)], check=True)
        res = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
        print(res.stdout.strip())

    # 3. Verify US (AMKE) + EU (AMKP) zero-leak BPS1 patch generation & round-trip reconstruction
    base_us = a.base_rom.read_bytes()
    base_eu_arr = bytearray(base_us)
    base_eu_arr[0xAF] = ord('P')
    base_eu_arr[0xBD] = (-(sum(base_eu_arr[0xA0:0xBD]) + 0x19)) & 0xFF
    base_eu = bytes(base_eu_arr)
    assert hashlib.sha1(base_eu).hexdigest() == '2cdfc94cbe7a7f4efe00d98dd33ebb5f50cf91f0'

    target = a.rom.read_bytes()
    us_bps = create_bps(base_us, target)
    assert apply_bps(base_us, us_bps) == target
    verify_no_rom_leak(us_bps, base_us, min_run=32)

    eu_bps = create_bps(base_eu, target)
    assert apply_bps(base_eu, eu_bps) == target
    verify_no_rom_leak(eu_bps, base_eu, min_run=32)

    print(f'PASS US+EU BPS1 Zero-Leak Verification: US={len(us_bps)}B, EU={len(eu_bps)}B (both bit-exact, zero ROM leaks)')


if __name__ == '__main__':
    main()
