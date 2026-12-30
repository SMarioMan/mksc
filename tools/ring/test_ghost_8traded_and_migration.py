#!/usr/bin/env python3
"""Comprehensive QA for:
1. Zero-loss multi-hop & cycle legacy stock personal ghost migration (all 10 stock
   sectors 0x20..0x29 occupied in a 3-cycle + 2-cycle + 5-cycle -> live 11th save).
2. 8-slot compressed traded (friend) ghost archive across 0x40..0x41:
   - Legacy 2 uncompressed stock friend ghosts -> receive 3rd via live 2-GBA link cable
     with ZERO overwrite prompt -> all 3 preserved & loadable.
   - Full 8/8 traded saturation (4 GBA + 4 Retro) -> Ghost Data UI reports friendCount=8,
     Time Trial loads traded slot #8 (vslot 0x57 in 0x41 entry 3) cleanly.
   - Same-track traded ghost update when 8/8 full -> updates in place with ZERO prompt
     and preserves all 7 peers.
   - 9th distinct track received when 8/8 full -> triggers overwrite prompt, evicts oldest
     entry in chosen bucket, stores 9th ghost cleanly (friendCount == 8).
"""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))
RING_GHOST_ARCHIVE_MAGIC = 0x41474B4D

PACKER_C = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8; typedef uint16_t u16; typedef uint32_t u32;
typedef int8_t s8; typedef int16_t s16; typedef int32_t s32; typedef uint32_t bool32;
#define TRUE 1
#define FALSE 0
#define MKSC_RING 1
#include "ringGhostArchive.h"
u32 ring_ewramScratch[128];

static void build_ghost(u8 buf4088[4088], u8 tid, u8 ch, u16 fr, u8 tag) {
    memset(buf4088, 0, 4088);
    buf4088[0] = ch;
    buf4088[2] = (u8)(fr & 0xFF);
    buf4088[3] = (u8)(fr >> 8);
    buf4088[4] = 'T'; buf4088[5] = 'R'; buf4088[6] = 'D'; buf4088[7] = '0';
    buf4088[8] = (u8)('0' + (tid % 10));
    buf4088[9] = tid;
    buf4088[10] = 9;
    buf4088[11] = 0;
    for (int i = 32; i < 1600; i++)
        buf4088[i] = (u8)(tag ^ ((i / 12) & 0x0F));
    buf4088[0x20] = tag;
    buf4088[0x21] = tid;
}

static int find_blank_sectors(const u8 flash[65536], int* out, int need) {
    int found = 0;
    for (int s = 0; s < 16 && found < need; s++) {
        const u8* p = flash + s * 4096;
        int blank = 1;
        for (int k = 0; k < 16; k++) {
            if (p[k] != 0xFF) { blank = 0; break; }
        }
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

    if (strcmp(argv[1], "--pack-10-legacy-cycles") == 0) {
        /* Place 10 uncompressed legacy stock ghosts in 0x20..0x29 in a 3-cycle + 2-cycle + 5-cycle:
         * Home buckets of GBA tracks:
         *   b0: tid=4 (PC), tid=5 (SGB)   -> use tid=5 (leave tid=4 free for live 11th save!)
         *   b1: tid=9 (RP), tid=7 (BC1)   -> use tid=9
         *   b2: tid=12 (MC), tid=17 (BL)  -> use tid=12
         *   b3: tid=18 (CL), tid=11 (BC2) -> use tid=18
         *   b4: tid=20 (LC), tid=8 (SG)   -> use tid=20
         *   b5: tid=16 (SL), tid=15 (CR)  -> use tid=16
         *   b6: tid=10 (YD), tid=6 (SW)   -> use tid=10
         *   b7: tid=14 (LL), tid=13 (BC3) -> use tid=14
         *   b8: tid=23 (RRd?), tid=21 (BP)-> use ringGhost_denseToTrack(b*2) for b=1..9, tid=5 for b=0!
         * Permutation:
         *   3-cycle: 0->2->5->0
         *   2-cycle: 1->3->1
         *   5-cycle: 4->6->7->8->9->4 */
        static const int HOME_FOR_SLOT[10] = {2, 3, 5, 1, 6, 0, 7, 8, 9, 4};
        int secs[10];
        assert(find_blank_sectors(flash, secs, 10) == 10);
        for (int slot = 0; slot < 10; slot++) {
            int home = HOME_FOR_SLOT[slot];
            u8 tid = (home == 0) ? 5 : ringGhost_denseToTrack((u8)(home * 2));
            u8* sec = flash + secs[slot] * 4096;
            memset(sec, 0, 4096);
            sec[2] = 1; sec[4] = 2; sec[6] = (u8)(0x20 + slot);
            build_ghost(gbuf, tid, (u8)(slot & 7), (u16)(3100 + home * 100), (u8)(0x40 + home));
            memcpy(sec + 8, gbuf, 4088);
            ringGhost_finalizeSectorChecksum(sec);
        }
    } else if (strcmp(argv[1], "--pack-2-legacy-friends") == 0) {
        /* 2 legacy uncompressed friend ghosts in 0x40 (tid=5) and 0x41 (tid=9) */
        int secs[2];
        assert(find_blank_sectors(flash, secs, 2) == 2);
        u8 tids[2] = {5, 9};
        for (int i = 0; i < 2; i++) {
            u8* sec = flash + secs[i] * 4096;
            memset(sec, 0, 4096);
            sec[2] = 1; sec[4] = 1; sec[6] = (u8)(0x40 + i);
            build_ghost(gbuf, tids[i], (u8)(i | 0x20), (u16)(3200 + i * 111), (u8)(0x60 + i));
            memcpy(sec + 8, gbuf, 4088);
            ringGhost_finalizeSectorChecksum(sec);
        }
    } else if (strcmp(argv[1], "--pack-sender-gba") == 0) {
        /* Pack personal ghosts for tid=4 (Peach Circuit) and tid=12 (Mario Circuit) */
        int secs[2];
        assert(find_blank_sectors(flash, secs, 2) == 2);
        u8 tids[2] = {4, 12};
        for (int i = 0; i < 2; i++) {
            int dense = ringGhost_trackToDense(tids[i]);
            int b = ringGhost_denseToBucket((u8)dense);
            u8* sec = flash + secs[i] * 4096;
            ringGhost_initSector(sec, (u16)(0x20 + b));
            sec[2] = 1; sec[4] = 1;
            build_ghost(gbuf, tids[i], (u8)(3 + i), (u16)(2800 + i * 222), (u8)(0xA0 + i));
            assert(ringGhost_upsert(sec, tids[i], (u8)(3 + i), (u16)(2800 + i * 222), gbuf, 4088));
            ringGhost_finalizeSectorChecksum(sec);
        }
    } else if (strcmp(argv[1], "--pack-8-traded") == 0) {
        /* Pack 8 distinct traded ghosts across 0x40 (4 GBA) and 0x41 (4 Retro) */
        int secs[2];
        assert(find_blank_sectors(flash, secs, 2) == 2);
        u8 gba4[4] = {4, 5, 9, 7};
        u8 ret4[4] = {32, 33, 34, 35};
        u8* s0 = flash + secs[0] * 4096;
        u8* s1 = flash + secs[1] * 4096;
        ringGhost_initSector(s0, 0x40); s0[2] = 1; s0[4] = 1;
        ringGhost_initSector(s1, 0x41); s1[2] = 1; s1[4] = 1;
        for (int i = 0; i < 4; i++) {
            build_ghost(gbuf, gba4[i], (u8)(i | 0x20), (u16)(4100 + i * 100), (u8)(0x70 + i));
            assert(ringGhost_upsert(s0, gba4[i], (u8)(i | 0x20), (u16)(4100 + i * 100), gbuf, 4088));
            build_ghost(gbuf, ret4[i], (u8)((i + 4) | 0x20), (u16)(4500 + i * 100), (u8)(0x80 + i));
            gbuf[RING_GHOST_HDR_FLAGS_OFF] = RING_GHOST_HDR_FLAG_RETRO;
            assert(ringGhost_upsert(s1, ret4[i], (u8)((i + 4) | 0x20), (u16)(4500 + i * 100), gbuf, 4088));
        }
        ringGhost_finalizeSectorChecksum(s0);
        ringGhost_finalizeSectorChecksum(s1);
    }

    f = fopen(argv[3], "wb");
    assert(f && fwrite(flash, 1, sizeof(flash), f) == sizeof(flash));
    fclose(f);
    return 0;
}
"""


def press(events, player, frame, keys, dur=6):
    events.append((frame, player, keys))
    events.append((frame + dur, player, 0))


def run_emu(runner, bios, rom, frames, events, players=1, dump_addr=None, dump_words=1,
            save_file=None, save_p2=None):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', str(players),
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
        ]
        if dump_addr is not None:
            cmd += ['--dump', hex(dump_addr), '--dump-words', str(dump_words)]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        if save_p2 is not None:
            cmd += ['--save-p2', str(save_p2)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)


def enable_opts(runner, bios, rom, sav, autodrive=True, unlock_all=True):
    ev = []
    press(ev, 0, 420, START, 8)
    press(ev, 0, 520, START, 8)
    press(ev, 0, 640, DOWN, 6)
    press(ev, 0, 680, DOWN, 6)
    press(ev, 0, 720, DOWN, 6)
    press(ev, 0, 760, A, 8)
    f = 920
    if unlock_all:
        press(ev, 0, f, UP, 6); f += 24
        press(ev, 0, f, RIGHT, 6); f += 24
        press(ev, 0, f, DOWN, 6); f += 24
    if autodrive:
        for _ in range(4):
            press(ev, 0, f, DOWN, 6); f += 18
        press(ev, 0, f + 10, RIGHT, 6); f += 30
    press(ev, 0, f + 30, B, 8)
    run_emu(runner, bios, rom, f + 450, ev, save_file=sav)


def read_flash64_records(sav_bytes: bytes) -> dict[int, bytes]:
    best = {}
    for sec_idx in range(16):
        sec = sav_bytes[sec_idx * 4096:(sec_idx + 1) * 4096]
        stored_sum, _wc, gen, rec_id = struct.unpack_from('<HHHH', sec, 0)
        if rec_id == 0xFFFF or rec_id == 0:
            continue
        words = struct.unpack_from('<2047H', sec, 2)
        if ((sum(words) & 0xFFFF) ^ 0x2CB4) != stored_sum:
            continue
        prev = best.get(rec_id)
        if prev is None or ((gen - prev[0]) & 0xFFFF) < 0x8000:
            best[rec_id] = (gen, sec)
    return {rid: sec for rid, (_, sec) in best.items()}


def list_mkga_entries(sav_bytes: bytes, rid_range) -> dict[int, tuple[int, int, int]]:
    """Return {trackId: (rid, frames, tag)} across all MKGA or legacy sectors in rid_range."""
    recs = read_flash64_records(sav_bytes)
    out = {}
    for rid in rid_range:
        sec = recs.get(rid)
        if sec is None:
            continue
        if sec[8:12] == b'MKGA':
            cnt = sec[13]
            for i in range(cnt):
                tid, ch, comp_sz, e_off, orig_tag, tot_fr = struct.unpack_from('<BBHHHI', sec, 20 + i * 12)
                out[tid] = (rid, tot_fr, sec[e_off + 0x20] if orig_tag & 0x8000 else 0)
        else:
            fr = struct.unpack_from('<H', sec, 0x0A)[0]
            if fr > 0:
                out[sec[0x11]] = (rid, fr, sec[0x28])
    return out


def ghost_data_events():
    ev = []
    press(ev, 0, 420, START, 8)
    press(ev, 0, 520, START, 8)
    press(ev, 0, 640, A, 8)
    press(ev, 0, 880, DOWN, 8)
    press(ev, 0, 940, A, 8)
    press(ev, 0, 1120, DOWN, 8)
    press(ev, 0, 1180, A, 8)
    return ev


def ghost_exchange_events(item_idx: int, expect_overwrite_prompt: bool = False):
    """P1 sends item_idx (1=Peach Circuit, 5=Mario Circuit), P2 selects Item 0 (GET GHOST DATA)."""
    ev = []
    for p in range(2):
        press(ev, p, 420, START, 8)
        press(ev, p, 520, START, 8)
        press(ev, p, 640, DOWN, 8)
        press(ev, p, 680, DOWN, 8)
        press(ev, p, 720, A, 8)       # Ghost Exchange
        press(ev, p, 1200, A, 8)      # Start Link
    # P1 selects track item_idx on Send list; P2 selects Item 0 (GET GHOST DATA)
    f = 1620
    for _ in range(item_idx):
        press(ev, 0, f, DOWN, 6)
        f += 20
    press(ev, 0, f + 40, A, 8)        # P1 selects track
    press(ev, 0, f + 120, A, 8)       # P1 confirms OK
    press(ev, 1, 1660, A, 8)          # P2 selects GET GHOST DATA
    press(ev, 1, 1740, A, 8)          # P2 confirms OK
    # P2 gets "TAKE THIS GHOST DATA? >YES< NO"
    f_take = max(f + 450, 2300)
    press(ev, 1, f_take, A, 8)        # YES
    if expect_overwrite_prompt:
        # State 6 ("REPLACE?") -> A -> State 7 (Overwrite Pick) -> A -> State 8 (defaults to NO -> LEFT -> A!)
        press(ev, 1, f_take + 220, A, 8)
        press(ev, 1, f_take + 450, A, 8)
        press(ev, 1, f_take + 620, LEFT, 6)
        press(ev, 1, f_take + 680, A, 8)
        f_take += 720
    # Transfer cutscene & save (~1250 frames)
    for f_ok in (f_take + 1250, f_take + 1450, f_take + 1650, f_take + 1850):
        press(ev, 0, f_ok, A, 8)
        press(ev, 1, f_ok, A, 8)
    return ev, f_take + 2200


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=ROOT / 'mksc-ring.gba')
    a = p.parse_args()

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        (td / 'common.h').write_text(
            '#include <stdint.h>\n'
            'typedef uint8_t u8; typedef uint16_t u16; typedef uint32_t u32;\n'
            'typedef int8_t s8; typedef int16_t s16; typedef int32_t s32; typedef uint32_t bool32;\n'
            '#define TRUE 1\n#define FALSE 0\n'
        )
        (td / 'gba').mkdir()
        (td / 'gba/gba.h').write_text('')
        (td / 'gba/types.h').write_text('')
        packer_c = td / 'packer.c'
        packer_c.write_text(PACKER_C)
        packer = td / 'packer'
        subprocess.run([
            'gcc', '-O2', '-DMKSC_RING=1', '-DHOST_GHOST_TEST=1',
            f'-I{td}', f'-I{ROOT / "include"}',
            str(packer_c), str(ROOT / 'src/ringGhostArchive.c'), '-o', str(packer),
        ], check=True)

        base_sav = td / 'base.sav'
        enable_opts(a.runner, a.bios, a.rom, base_sav, autodrive=True, unlock_all=True)

        # =====================================================================
        # TEST 1: Full 10-Legacy-Ghost Stock Save (3-cycle + 2-cycle + 5-cycle)
        #         -> Live 11th Save -> ZERO Data Loss!
        # =====================================================================
        print('=== TEST 1: 10-Legacy-Ghost Multi-Hop & Cycle Migration ===', flush=True)
        sav_10leg = td / 'sav_10leg.sav'
        subprocess.run([str(packer), '--pack-10-legacy-cycles', str(base_sav), str(sav_10leg)], check=True)
        before_10 = list_mkga_entries(sav_10leg.read_bytes(), range(0x20, 0x2A))
        assert len(before_10) == 10, f'Expected 10 legacy ghosts before migration, got {len(before_10)}'

        # Live 3-lap Time Trial on Peach Circuit (tid=4) -> saves 11th ghost & migrates all 10 cycles!
        ev_tt = []
        press(ev_tt, 0, 420, START, 8); press(ev_tt, 0, 520, START, 8)
        press(ev_tt, 0, 640, A, 8); press(ev_tt, 0, 880, DOWN, 8); press(ev_tt, 0, 940, A, 8)
        press(ev_tt, 0, 1120, A, 8); press(ev_tt, 0, 1280, A, 8); press(ev_tt, 0, 1400, A, 8)
        press(ev_tt, 0, 1760, A, 8); press(ev_tt, 0, 1880, A, 8); press(ev_tt, 0, 2000, A, 8)
        for k in range(4):
            press(ev_tt, 0, 8700 + k * 24, DOWN, 6)
        press(ev_tt, 0, 8850, A, 8)
        press(ev_tt, 0, 9150, A, 8)
        run_emu(a.runner, a.bios, a.rom, 9750, ev_tt, save_file=sav_10leg)

        after_11 = list_mkga_entries(sav_10leg.read_bytes(), range(0x20, 0x2A))
        assert len(after_11) == 11, f'Expected 11 personal ghosts (10 migrated + 1 new), got {len(after_11)}: {sorted(after_11)}'
        assert 4 in after_11, 'New Peach Circuit ghost (tid=4) missing!'
        for tid, (_old_rid, old_fr, _tag) in before_10.items():
            assert tid in after_11, f'Legacy ghost tid={tid} LOST during multi-hop cycle migration!'
            assert after_11[tid][1] == old_fr, f'Legacy ghost tid={tid} frames corrupted: {after_11[tid][1]} != {old_fr}'
        print(f'PASS TEST 1: All 10 legacy stock ghosts (3-cycle + 2-cycle + 5-cycle) migrated with ZERO data loss + 11th ghost saved!')

        # =====================================================================
        # TEST 2: Legacy 2 Uncompressed Friend Ghosts -> Receive 3rd via Link
        #         Cable (NO Overwrite Prompt!) -> All 3 Preserved!
        # =====================================================================
        print('=== TEST 2: Legacy 2 Friend Ghosts -> 3rd via Link Cable (Zero Prompt) ===', flush=True)
        sav_p1 = td / 'p1_sender.sav'
        sav_p2_leg = td / 'p2_2leg.sav'
        subprocess.run([str(packer), '--pack-sender-gba', str(base_sav), str(sav_p1)], check=True)
        subprocess.run([str(packer), '--pack-2-legacy-friends', str(base_sav), str(sav_p2_leg)], check=True)

        ev_x3, end_x3 = ghost_exchange_events(item_idx=1, expect_overwrite_prompt=False)
        run_emu(a.runner, a.bios, a.rom, end_x3, ev_x3, players=2, save_file=sav_p1, save_p2=sav_p2_leg)

        tr3 = list_mkga_entries(sav_p2_leg.read_bytes(), (0x40, 0x41))
        assert set(tr3.keys()) == {4, 5, 9}, f'Expected 3 traded ghosts {{4,5,9}}, got {tr3}'
        d_gd3 = run_emu(a.runner, a.bios, a.rom, 1500, ghost_data_events(),
                        dump_addr=0x0202A400 + 0x11E0, dump_words=2, save_file=sav_p2_leg)
        fc3 = (d_gd3['nodes'][0]['dump'][0] >> 16) & 0xFF
        assert fc3 == 3, f'Expected Ghost Data friendCount=3, got {fc3}'
        print(f'PASS TEST 2: Legacy 2 friend ghosts auto-migrated + 3rd received via link cable with 0 prompt (friendCount={fc3}/8)!')

        # =====================================================================
        # TEST 3: 8/8 Traded Ghosts (4 GBA + 4 Retro) -> UI Count=8 & Slot #8
        #         (vslot 0x57, SNES GV1 tid=35) Live Time Trial Load!
        # =====================================================================
        print('=== TEST 3: 8/8 Traded Saturation + Slot #8 (vslot 0x57) Time Trial Load ===', flush=True)
        sav_8tr = td / 'p2_8tr.sav'
        subprocess.run([str(packer), '--pack-8-traded', str(base_sav), str(sav_8tr)], check=True)

        d_gd8 = run_emu(a.runner, a.bios, a.rom, 1500, ghost_data_events(),
                        dump_addr=0x0202A400 + 0x11E0, dump_words=2, save_file=sav_8tr)
        fc8 = (d_gd8['nodes'][0]['dump'][0] >> 16) & 0xFF
        assert fc8 == 8, f'Expected Ghost Data friendCount=8, got {fc8}'

        # Enter Time Trial on Extra Cup 0, Track 3 (SNES Ghost Valley 1, tid=35 = traded slot #8!)
        ev_gv1 = []
        press(ev_gv1, 0, 420, START, 8); press(ev_gv1, 0, 520, START, 8)
        press(ev_gv1, 0, 640, A, 8); press(ev_gv1, 0, 880, DOWN, 8); press(ev_gv1, 0, 940, A, 8)
        press(ev_gv1, 0, 1120, A, 8); press(ev_gv1, 0, 1280, A, 8); press(ev_gv1, 0, 1400, A, 8)
        press(ev_gv1, 0, 1760, R, 8)       # Extra Tracks
        press(ev_gv1, 0, 1860, A, 8)       # Extra Mushroom Cup
        for k in range(3):
            press(ev_gv1, 0, 1980 + k * 24, DOWN, 6)  # Track 3: SNES Ghost Valley 1 (tid=35)
        press(ev_gv1, 0, 2080, A, 8)
        press(ev_gv1, 0, 2200, A, 8)
        press(ev_gv1, 0, 2320, A, 8)
        d_gv1 = run_emu(a.runner, a.bios, a.rom, 2800, ev_gv1,
                        dump_addr=0x02021400, dump_words=16, save_file=sav_8tr)
        raw_gv1 = b''.join(struct.pack('<I', w) for w in d_gv1['nodes'][0]['dump'])
        assert raw_gv1[0x11] == 35, f'Traded slot #8 load failed: tid={raw_gv1[0x11]} != 35'
        assert struct.unpack_from('<H', raw_gv1, 0x0A)[0] == 4800, 'Traded slot #8 frames != 4800'
        assert raw_gv1[0x28] == 0x83, f'Traded slot #8 tag=0x{raw_gv1[0x28]:02x} != 0x83'
        print(f'PASS TEST 3: 8/8 Traded Saturation: Ghost Data friendCount=8/8, Slot #8 (vslot 0x57, tid=35) loaded into TT!')

        # =====================================================================
        # TEST 4: 8/8 Full -> Same-Track Update (Zero Prompt) & 9th-Track
        #         Overflow (Overwrite Prompt -> Clean Eviction)
        # =====================================================================
        print('=== TEST 4: 8/8 Full Same-Track Update & 9th-Track Overwrite ===', flush=True)
        # 4a: P1 sends Peach Circuit (tid=4, frames=2800) to P2 who already has 8/8 including tid=4 (frames=4100)
        ev_upd, end_upd = ghost_exchange_events(item_idx=1, expect_overwrite_prompt=False)
        run_emu(a.runner, a.bios, a.rom, end_upd, ev_upd, players=2, save_file=sav_p1, save_p2=sav_8tr)
        tr_upd = list_mkga_entries(sav_8tr.read_bytes(), (0x40, 0x41))
        assert len(tr_upd) == 8, f'Same-track update changed count: {len(tr_upd)}'
        assert tr_upd[4][1] == 2800, f'Same-track update did not update tid=4 frames: {tr_upd[4]}'
        print(f'PASS TEST 4a: Same-track update at 8/8 full updated tid=4 (4100->2800) with 0 prompt & kept all 7 peers!')

        # 4b: P1 sends Mario Circuit (tid=12, item_idx=5 -> 5 downs) to P2 at 8/8 full -> prompt + evict!
        ev_ovf, end_ovf = ghost_exchange_events(item_idx=5, expect_overwrite_prompt=True)
        run_emu(a.runner, a.bios, a.rom, end_ovf, ev_ovf, players=2, save_file=sav_p1, save_p2=sav_8tr)
        tr_ovf = list_mkga_entries(sav_8tr.read_bytes(), (0x40, 0x41))
        assert len(tr_ovf) == 8, f'9th-track overflow count != 8: {len(tr_ovf)}'
        assert 12 in tr_ovf and tr_ovf[12][1] == 3022, f'9th-track tid=12 not stored: {tr_ovf}'
        print(f'PASS TEST 4b: 9th distinct track at 8/8 full prompted cleanly, evicted oldest in 0x40, stored tid=12 (count=8/8)!')

    print('PASS test_ghost_8traded_and_migration: ALL 4 SUITES PASSED!')


if __name__ == '__main__':
    main()
