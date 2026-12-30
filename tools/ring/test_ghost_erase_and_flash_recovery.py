#!/usr/bin/env python3
"""Component 4 QA: Boot Erase-All-Ghosts (L+R+B+START), Flash64 Fallback & Lowest-Wear Rotation.

1. Live GBA Boot Erase-All-Data (L + R + B + START -> save_markAllGhostsErased):
   - Packs a save with 4 personal ghosts in bucket 0 (0x20) + 8 traded ghosts in 0x40/0x41.
   - Boots holding L+R+B+START, confirms Erase All Data -> verifies all MKGA personal & traded
     sectors are cleanly wiped on Flash64 and Ghost Data reports 0/40 personal + 0/8 traded!
2. Flash64 Corrupt Primary Sector -> Fallback Recovery (flashStorage_readFallbackRecord):
   - Injects a Flash64 save with an intact gen=5 personal ghost (tid=4, 3777fr) AND a
     checksum-corrupted gen=6 copy of recordId 0x20; boots live on GBA into Time Trial and
     asserts flashStorage_readFallbackRecord seamlessly recovers gen=5!
3. Flash64 Lowest-Wear Sector Rotation (flashStorage_findLowestWearSector):
   - Populates all 16 Flash64 sectors with valid records and staggered writeCounts, leaving
     one specific sector with the lowest writeCount, performs a live Options save, and asserts
     flashStorage_findLowestWearSector selected that exact lowest-wear sector.
"""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))
MKGA_MAGIC = 0x41474B4D

PACKER_C = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <assert.h>
#include <stdint.h>

typedef uint8_t u8; typedef uint16_t u16; typedef uint32_t u32;
typedef int8_t s8; typedef int16_t s16; typedef int32_t s32;
typedef uint32_t bool32;
#define TRUE 1
#define FALSE 0

u8 ring_ewramScratch[16384];

#include "ringGhostArchive.h"

static void build_ghost(u8 buf4088[4088], u8 tid, u8 ch, u16 frames, u8 tag) {
    memset(buf4088, 0, 4088);
    buf4088[0] = ch;
    buf4088[1] = 0;
    buf4088[2] = (u8)(frames & 0xFF);
    buf4088[3] = (u8)(frames >> 8);
    buf4088[4] = 'Q'; buf4088[5] = 'A'; buf4088[6] = 'T'; buf4088[7] = 'S'; buf4088[8] = 'T';
    buf4088[9] = tid;
    buf4088[10] = 9;
    for (int i = 32; i < 1200; i++) buf4088[i] = (u8)(tag ^ ((i / 10) & 0x0F));
    buf4088[0x20] = tag;
}

static int find_blank_sectors(const u8 flash[65536], int* out, int need) {
    int found = 0;
    for (int s = 0; s < 16 && found < need; s++) {
        const u8* p = flash + s * 4096;
        int blank = 1;
        for (int k = 0; k < 16; k++) if (p[k] != 0xFF) { blank = 0; break; }
        if (blank) out[found++] = s;
    }
    return found;
}

int main(int argc, char** argv) {
    static u8 flash[65536];
    static u8 gbuf[4088];
    FILE* f = fopen(argv[2], "rb");
    assert(f && fread(flash, 1, sizeof(flash), f) == sizeof(flash));
    fclose(f);

    if (strcmp(argv[1], "--pack-full-erase") == 0) {
        int secs[3];
        assert(find_blank_sectors(flash, secs, 3) == 3);
        u8* sb0 = flash + secs[0] * 4096;
        ringGhost_initSector(sb0, 0x20); sb0[2] = 1; sb0[4] = 1;
        u8 tids[4] = {4, 5, 32, 33};
        for (int i = 0; i < 4; i++) {
            build_ghost(gbuf, tids[i], (u8)i, (u16)(3100 + i * 111), (u8)(0x50 + i));
            if (tids[i] >= 32) gbuf[1] = RING_GHOST_HDR_FLAG_RETRO;
            assert(ringGhost_upsert(sb0, tids[i], (u8)i, (u16)(3100 + i * 111), gbuf, 4088));
        }
        ringGhost_finalizeSectorChecksum(sb0);

        u8 gba4[4] = {4, 5, 9, 7};
        u8 ret4[4] = {32, 33, 34, 35};
        u8* s0 = flash + secs[1] * 4096;
        u8* s1 = flash + secs[2] * 4096;
        ringGhost_initSector(s0, 0x40); s0[2] = 1; s0[4] = 1;
        ringGhost_initSector(s1, 0x41); s1[2] = 1; s1[4] = 1;
        for (int i = 0; i < 4; i++) {
            build_ghost(gbuf, gba4[i], (u8)(i | 0x20), (u16)(4100 + i * 100), (u8)(0x70 + i));
            assert(ringGhost_upsert(s0, gba4[i], (u8)(i | 0x20), (u16)(4100 + i * 100), gbuf, 4088));
            build_ghost(gbuf, ret4[i], (u8)((i + 4) | 0x20), (u16)(4500 + i * 100), (u8)(0x80 + i));
            gbuf[1] = RING_GHOST_HDR_FLAG_RETRO;
            assert(ringGhost_upsert(s1, ret4[i], (u8)((i + 4) | 0x20), (u16)(4500 + i * 100), gbuf, 4088));
        }
        ringGhost_finalizeSectorChecksum(s0);
        ringGhost_finalizeSectorChecksum(s1);
    } else if (strcmp(argv[1], "--pack-corrupt-fallback") == 0) {
        int secs[2];
        assert(find_blank_sectors(flash, secs, 2) == 2);
        u8* s5 = flash + secs[0] * 4096;
        u8* s6 = flash + secs[1] * 4096;
        memset(s5, 0, 4096);
        s5[2] = 1; s5[4] = 5; s5[6] = 0x20;
        build_ghost(gbuf, 4, 2, 3777, 0xAB);
        memcpy(s5 + 8, gbuf, 4088);
        ringGhost_finalizeSectorChecksum(s5);
        /* Corrupt gen=6 copy of same recordId 0x20 */
        memcpy(s6, s5, 4096);
        s6[4] = 6;
        s6[10] = 0x99; s6[11] = 0x99;
        s6[0] ^= 0xFF;
    } else if (strcmp(argv[1], "--pack-staggered-wear") == 0) {
        /* Fill all remaining blank sectors with stale gen=1 records & high writeCounts (50..80),
         * except ONE designated victim sector with writeCount=2 so findLowestWearSector picks it! */
        int blanks[16];
        int nb = find_blank_sectors(flash, blanks, 16);
        assert(nb >= 2);
        for (int i = 0; i < nb; i++) {
            u8* sec = flash + blanks[i] * 4096;
            memset(sec, 0, 4096);
            u16 wc = (i == nb - 1) ? 2 : (u16)(50 + i * 3);
            sec[2] = (u8)(wc & 0xFF); sec[3] = (u8)(wc >> 8);
            sec[4] = 1; sec[5] = 0; /* old gen */
            sec[6] = 0x00; sec[7] = 0x00; /* superseded main save copy */
            ringGhost_finalizeSectorChecksum(sec);
        }
        printf("LOWEST_WEAR_SEC=%d\n", blanks[nb - 1]);
    }

    f = fopen(argv[3], "wb");
    assert(f && fwrite(flash, 1, sizeof(flash), f) == sizeof(flash));
    fclose(f);
    return 0;
}
"""


def press(ev, f, k, dur=8):
    ev.append((f, 0, k))
    ev.append((f + dur, 0, 0))


def run_1p(runner: Path, bios: Path, rom: Path, frames: int, ev, save_file=None, dump_addr=None, dump_words=1):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(ev)) + '\n')
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
        ]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        if dump_addr is not None:
            cmd += ['--dump', hex(dump_addr), '--dump-words', str(dump_words)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)


def read_flash64_records(sav_bytes: bytes) -> dict[int, bytes]:
    best = {}
    for s in range(16):
        sec = sav_bytes[s * 4096:(s + 1) * 4096]
        if all(b == 0xFF for b in sec[:16]):
            continue
        stored, _wc, gen, rid = struct.unpack_from('<HHHH', sec, 0)
        words = struct.unpack_from('<2047H', sec, 2)
        if ((sum(words) & 0xFFFF) ^ 0x2CB4) != stored:
            continue
        prev = best.get(rid)
        if prev is None or ((gen - prev[0]) & 0xFFFF) < 0x8000:
            best[rid] = (gen, sec)
    return {rid: sec for rid, (_, sec) in best.items()}


def list_mkga_entries(sav_bytes: bytes, rid_range) -> dict[int, int]:
    recs = read_flash64_records(sav_bytes)
    out = {}
    for rid in rid_range:
        sec = recs.get(rid)
        if sec is None:
            continue
        magic = struct.unpack_from('<I', sec, 8)[0]
        if magic == MKGA_MAGIC:
            cnt = sec[13]
            for i in range(cnt):
                tid, _ch, _csz, _off, _orig, fr = struct.unpack_from('<BBHHHI', sec, 20 + i * 12)
                out[tid] = fr
        else:
            fr = struct.unpack_from('<H', sec, 0x0A)[0]
            if fr != 0:
                out[sec[0x11]] = fr
    return out


def make_base_save(runner: Path, bios: Path, rom: Path, sav: Path):
    ev = []
    press(ev, 420, START, 8); press(ev, 520, START, 8)
    press(ev, 640, DOWN, 6); press(ev, 680, DOWN, 6); press(ev, 720, DOWN, 6); press(ev, 760, A, 8)
    press(ev, 960, B, 8)
    run_1p(runner, bios, rom, 1400, ev, save_file=sav)
    assert sav.exists() and sav.stat().st_size == 65536


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=ROOT / 'mksc-ring.gba')
    a = p.parse_args()

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        packer = td / 'packer'
        (td / 'packer.c').write_text(PACKER_C)
        (td / 'common.h').write_text(
            '#include <stdint.h>\n'
            'typedef uint8_t u8; typedef uint16_t u16; typedef uint32_t u32;\n'
            'typedef int8_t s8; typedef int16_t s16; typedef int32_t s32; typedef uint32_t bool32;\n'
            '#define TRUE 1\n#define FALSE 0\n'
        )
        (td / 'gba').mkdir()
        (td / 'gba/gba.h').write_text('')
        (td / 'gba/types.h').write_text('')
        subprocess.run([
            'gcc', '-O2', '-DMKSC_RING=1', '-DHOST_GHOST_TEST=1',
            f'-I{td}', f'-I{ROOT / "include"}',
            str(td / 'packer.c'), str(ROOT / 'src/ringGhostArchive.c'), '-o', str(packer),
        ], check=True)

        base_sav = td / 'base.sav'
        make_base_save(a.runner, a.bios, a.rom, base_sav)

        # TEST 1: Boot L+R+B+START -> Erase All Data (save_markAllGhostsErased)
        print('=== TEST 1: Boot L+R+B+START Erase All Ghosts (Personal + 8-Traded) ===', flush=True)
        sav_er = td / 'full_erase.sav'
        subprocess.run([str(packer), '--pack-full-erase', str(base_sav), str(sav_er)], check=True)
        assert len(list_mkga_entries(sav_er.read_bytes(), (0x20,))) == 4
        assert len(list_mkga_entries(sav_er.read_bytes(), (0x40, 0x41))) == 8
        # Hold L+R+B+START past BIOS (0..420) -> 'Erase all data?' -> LEFT+A (YES) twice!
        ev_er = [(0, 0, L | R | B | START), (420, 0, 0)]
        press(ev_er, 500, LEFT, 8)
        press(ev_er, 540, A, 8)
        press(ev_er, 640, LEFT, 8)
        press(ev_er, 680, A, 8)
        run_1p(a.runner, a.bios, a.rom, 1500, ev_er, save_file=sav_er)
        p_after = list_mkga_entries(sav_er.read_bytes(), range(0x20, 0x2A))
        t_after = list_mkga_entries(sav_er.read_bytes(), (0x40, 0x41))
        assert len(p_after) == 0, f'Personal ghosts not erased: {p_after}'
        assert len(t_after) == 0, f'Traded ghosts not erased: {t_after}'
        print('PASS TEST 1: Boot L+R+B+START cleanly erased all personal (4->0) and traded (8->0) MKGA ghosts!', flush=True)

        # TEST 2: Flash64 Corrupt Primary Sector -> Fallback Recovery (flashStorage_readFallbackRecord)!
        print('=== TEST 2: Flash64 Corrupt Primary Sector -> Fallback Recovery (gen=5) ===', flush=True)
        sav_fb = td / 'corrupt_fb.sav'
        subprocess.run([str(packer), '--pack-corrupt-fallback', str(base_sav), str(sav_fb)], check=True)
        ev_tt = []
        press(ev_tt, 420, START, 8); press(ev_tt, 520, START, 8)
        press(ev_tt, 640, A, 8); press(ev_tt, 880, DOWN, 8); press(ev_tt, 940, A, 8)
        press(ev_tt, 1120, A, 8); press(ev_tt, 1280, A, 8); press(ev_tt, 1400, A, 8)
        press(ev_tt, 1760, A, 8); press(ev_tt, 1880, A, 8); press(ev_tt, 2000, A, 8)
        d_fb = run_1p(a.runner, a.bios, a.rom, 2600, ev_tt, save_file=sav_fb, dump_addr=0x02020400, dump_words=12)
        raw_fb = b''.join(struct.pack('<I', w) for w in d_fb['nodes'][0]['dump'])
        assert raw_fb[0x11] == 4, f'Fallback ghost tid={raw_fb[0x11]} != 4'
        assert struct.unpack_from('<H', raw_fb, 0x0A)[0] == 3777, 'Fallback ghost frames != 3777'
        print('PASS TEST 2: Corrupted gen=6 primary sector fell back cleanly to intact gen=5 (tid=4, 3777fr)!', flush=True)

        # TEST 3: Flash64 Lowest-Wear Sector Rotation (flashStorage_findLowestWearSector)!
        print('=== TEST 3: Flash64 Lowest-Wear Sector Rotation (16/16 Populated) ===', flush=True)
        sav_wear = td / 'wear.sav'
        res_w = subprocess.run([str(packer), '--pack-staggered-wear', str(base_sav), str(sav_wear)],
                               capture_output=True, text=True, check=True)
        victim_sec = int(res_w.stdout.strip().split('=')[1])
        before_wc = struct.unpack_from('<H', sav_wear.read_bytes(), victim_sec * 4096 + 2)[0]
        assert before_wc == 2
        ev_opt = []
        press(ev_opt, 420, START, 8); press(ev_opt, 520, START, 8)
        press(ev_opt, 640, DOWN, 6); press(ev_opt, 680, DOWN, 6); press(ev_opt, 720, DOWN, 6); press(ev_opt, 760, A, 8)
        press(ev_opt, 940, RIGHT, 6)   # Toggle row 0 so Options flushes to Flash64!
        press(ev_opt, 1000, B, 8)
        run_1p(a.runner, a.bios, a.rom, 1500, ev_opt, save_file=sav_wear)
        after_bytes = sav_wear.read_bytes()
        after_wc, after_gen, after_rid = struct.unpack_from('<HHH', after_bytes, victim_sec * 4096 + 2)
        assert after_rid == 0x10, (
            f'Expected lowest-wear sector {victim_sec} written with ringSettings (rid=0x10), '
            f'got rid={hex(after_rid)} wc={after_wc}'
        )
        print(f'PASS TEST 3: flashStorage_findLowestWearSector chose lowest-wear sector {victim_sec} (rid=0x10, wc={after_wc})!', flush=True)

    print('PASS test_ghost_erase_and_flash_recovery: ALL 3 SUITES PASSED!')


if __name__ == '__main__':
    main()
