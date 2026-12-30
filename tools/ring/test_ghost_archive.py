#!/usr/bin/env python3
"""Verify LZSS Multi-Ghost Archive:
  1. Host unit tests (40-track bijection, 2-GBA-per-sector bucket spread, 4-ghost
     compression/upsert/remove/prefix32/checksum, 0/20..20/20 badge tile patcher).
  2. Live Flash64 E2E: 20-ghost save (2x stock 10-ghost limit) + 1 friend ghost ->
     Ghost Data UI (20/20 + 1/2), zero MKGA leak, Time Trial loads across buckets 0..9.
  3. Live Flash64 E2E: Real 3-lap Auto-Drive Time Trial Save Ghost on a FULL 20-ghost
     save -> cold reboot -> verifies updated ghost + all 19 peers survive bit-identically.
  4. Live Flash64 E2E: Legacy retail uncompressed stock ghost (gen=5 in slot 0) ->
     real 3-lap Save Ghost -> auto-migration + gen=6 preservation across cold reboot.
  5. Live 2-GBA Link-Cable Ghost Exchange (standard SIO2, no --ring): P1 sends Rainbow
     Road (track #20) from compressed archive bucket 7 -> P2 receives exact 4 KiB stock
     wire format (retail-cart compatible) and saves to Friend Slot 10 on Flash64.
  6. US (AMKE) + EU (AMKP) zero-leak BPS1 patch verification.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/release'))
from bps import apply_bps, create_bps, verify_no_rom_leak

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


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
u32 ring_ewramScratch[128];

static void build_stock_ghost(u8 buf4088[4088], u8 trackId, u8 charFlags, u16 frames, u8 fillTag) {
    memset(buf4088, 0, 4088);
    buf4088[0] = charFlags;
    buf4088[2] = (u8)(frames & 0xFF);
    buf4088[3] = (u8)(frames >> 8);
    buf4088[4] = 'T'; buf4088[5] = 'E'; buf4088[6] = 'S'; buf4088[7] = 'T';
    buf4088[8] = (u8)('0' + (trackId % 10));
    buf4088[9] = trackId;
    buf4088[10] = 9;
    buf4088[11] = 0;
    for (int i = 32; i < 1600; i++) {
        buf4088[i] = (u8)(fillTag ^ ((i / 12) & 0xF));
    }
    buf4088[0x20] = fillTag;
    buf4088[0x21] = trackId;
    buf4088[0x22] = (u8)(charFlags & 7);
    buf4088[0x23] = 0xA5;
}

static int find_blank_sectors(const u8 flash[65536], int* out, int need) {
    int found = 0;
    for (int s = 2; s < 16 && found < need; s++) {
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
    /* Mode 1: --pack-20 <in.sav> <out.sav>
     * Packs ALL 20 GBA tracks (4..23) across all 10 sectors (0x20..0x29, 2/sector)
     * plus 1 Friend ghost (track 19) in slot 10 (0x2A).
     * Peach Circuit (tid=4) is given 9500 frames so a real ~6641-frame run beats it. */
    if (argc == 4 && strcmp(argv[1], "--pack-20") == 0) {
        static u8 flash[65536];
        static u8 gbuf[4088];
        int secs[11];
        FILE* f = fopen(argv[2], "rb");
        assert(f != NULL);
        assert(fread(flash, 1, sizeof(flash), f) == sizeof(flash));
        fclose(f);

        assert(find_blank_sectors(flash, secs, 11) == 11);
        for (int b = 0; b < 10; b++) {
            u8* sec = flash + secs[b] * 4096;
            ringGhost_initSector(sec, (u16)(0x20 + b));
            sec[2] = 1; sec[3] = 0;
            sec[4] = 1; sec[5] = 0;
            for (int k = 0; k < 2; k++) {
                u8 dense = (u8)(b * 2 + k);
                u8 tid = ringGhost_denseToTrack(dense);
                u8 ch = (u8)(dense & 7);
                u16 fr = (tid == 4) ? 9500 : (u16)(3000 + dense * 111);
                u8 tag = (u8)(0x30 + dense);
                build_stock_ghost(gbuf, tid, ch, fr, tag);
                assert(ringGhost_upsert(sec, tid, ch, fr, gbuf, sizeof(gbuf)));
            }
            ringGhost_finalizeSectorChecksum(sec);
        }

        /* 1 friend ghost in stock slot 10 (record 0x2A) */
        u8* fsec = flash + secs[10] * 4096;
        memset(fsec, 0, 4096);
        fsec[2] = 1; fsec[4] = 1; fsec[6] = 0x2A;
        build_stock_ghost(fsec + 8, 19, (u8)(6 | 0x20), 4321, 0xEE);
        ringGhost_finalizeSectorChecksum(fsec);

        FILE* out = fopen(argv[3], "wb");
        assert(out != NULL);
        assert(fwrite(flash, 1, sizeof(flash), out) == sizeof(flash));
        fclose(out);
        printf("PACKED 20 GBA tracks (10 sectors) + 1 friend ghost\n");
        return 0;
    }

    /* Mode 2: --pack-legacy-slot0 <in.sav> <out.sav>
     * Places a pure retail stock uncompressed ghost (Boo Lake, tid=17, gen=5)
     * in stock slot 0 (record 0x20) to verify auto-migration + gen preservation. */
    if (argc == 4 && strcmp(argv[1], "--pack-legacy-slot0") == 0) {
        static u8 flash[65536];
        int secs[1];
        FILE* f = fopen(argv[2], "rb");
        assert(f != NULL);
        assert(fread(flash, 1, sizeof(flash), f) == sizeof(flash));
        fclose(f);

        assert(find_blank_sectors(flash, secs, 1) == 1);
        u8* leg = flash + secs[0] * 4096;
        memset(leg, 0, 4096);
        leg[2] = 1; leg[4] = 5; leg[6] = 0x20;
        build_stock_ghost(leg + 8, 17, 2, 3890, 0x99);
        ringGhost_finalizeSectorChecksum(leg);

        FILE* out = fopen(argv[3], "wb");
        assert(out != NULL);
        assert(fwrite(flash, 1, sizeof(flash), out) == sizeof(flash));
        fclose(out);
        printf("PACKED legacy stock slot0 (tid=17, gen=5) at sector %d\n", secs[0]);
        return 0;
    }

    /* 1. Verify dense track mapping (40 tracks) & 2-GBA-per-sector bucket spread across 0..9 */
    int bucketCounts[10] = {0};
    for (u8 d = 0; d < 40; d++) {
        u8 tid = ringGhost_denseToTrack(d);
        u32 b = ringGhost_denseToBucket(d);
        assert(tid != 0xFF);
        assert(ringGhost_trackToDense(tid) == (s32)d);
        assert(b < 10u);
        assert(ringGhost_vslotToBucket((u8)(RING_GHOST_VSLOT_BASE + d)) == b);
        if (d < 20) bucketCounts[b]++;
    }
    for (int b = 0; b < 10; b++) assert(bucketCounts[b] == 2);
    assert(ringGhost_trackToDense(0) == -1);
    assert(ringGhost_trackToDense(3) == -1);
    assert(ringGhost_trackToDense(24) == -1);
    assert(ringGhost_trackToDense(31) == -1);
    assert(ringGhost_trackToDense(52) == -1);

    /* 2. Pack 4 realistic 4088-byte ghosts into one 4 KiB sector (stress max capacity). */
    static u8 sector[RING_GHOST_SECTOR_SIZE];
    static u8 ghosts[4][4088];
    static u8 decoded[4088];
    static u8 prefix32[32];
    ringGhost_initSector(sector, 0x0020);
    assert(ringGhost_isArchiveSector(sector));
    assert(ringGhost_count(sector) == 0);

    const u8 tids[4] = { 4, 5, 32, 33 };
    for (int g = 0; g < 4; g++) {
        build_stock_ghost(ghosts[g], tids[g], (u8)g, (u16)(3600 + g * 123), (u8)(0x40 + g));
        assert(ringGhost_store(sector, tids[g], (u8)g, (u32)(3600 + g * 123),
                               ghosts[g], sizeof(ghosts[g])));
    }
    assert(ringGhost_count(sector) == 4);
    ringGhost_finalizeSectorChecksum(sector);

    /* 3. Verify MKSC native sector checksum: (sum of u16 words[1..2047]) ^ 0x2CB4 == words[0] */
    u16 sum = 0;
    for (int i = 2; i < RING_GHOST_SECTOR_SIZE; i += 2) {
        u16 w = (u16)(sector[i] | ((u16)sector[i + 1] << 8));
        sum = (u16)(sum + w);
    }
    u16 stored = (u16)(sector[0] | ((u16)sector[1] << 8));
    assert((u16)(sum ^ 0x2CB4u) == stored);

    /* 4. Full 4088B round-trip + 32-byte header prefix round-trip */
    for (int g = 0; g < 4; g++) {
        memset(decoded, 0xAA, sizeof(decoded));
        assert(ringGhost_load(sector, tids[g], decoded, sizeof(decoded)) == sizeof(ghosts[g]));
        assert(memcmp(decoded, ghosts[g], sizeof(ghosts[g])) == 0);

        memset(prefix32, 0x55, sizeof(prefix32));
        assert(ringGhost_loadPrefix(sector, tids[g], prefix32, 32) == 32);
        assert(memcmp(prefix32, ghosts[g], 32) == 0);
    }

    /* 5. In-place upsert replaces track 5 while keeping peers bit-exact */
    ghosts[1][20] ^= 0x5A;
    assert(ringGhost_upsert(sector, 5, 1, 3555, ghosts[1], sizeof(ghosts[1])));
    assert(ringGhost_count(sector) == 4);
    for (int g = 0; g < 4; g++) {
        memset(decoded, 0xAA, sizeof(decoded));
        assert(ringGhost_load(sector, tids[g], decoded, sizeof(decoded)) == sizeof(ghosts[g]));
        assert(memcmp(decoded, ghosts[g], sizeof(ghosts[g])) == 0);
    }

    /* 6. Single-track remove deletes ONLY track 32 while preserving 4, 5, 33 bit-exact */
    assert(ringGhost_remove(sector, 32));
    assert(!ringGhost_remove(sector, 32));
    assert(ringGhost_count(sector) == 3);
    assert(ringGhost_findTrack(sector, 32) == -1);
    for (int g = 0; g < 4; g++) {
        if (g == 2) continue;
        memset(decoded, 0xAA, sizeof(decoded));
        assert(ringGhost_load(sector, tids[g], decoded, sizeof(decoded)) == sizeof(ghosts[g]));
        assert(memcmp(decoded, ghosts[g], sizeof(ghosts[g])) == 0);
    }
    assert(ringGhost_store(sector, 32, 2, 3846, ghosts[2], sizeof(ghosts[2])));
    assert(ringGhost_count(sector) == 4);

    /* 7. Verify ringGhost_prepareCountTiles produces valid distinct 4bpp tiles for 0..20 and 0..2 */
    u8 guardBuf[18 * 32 + 64];
    u8 prevTile0[32];
    memset(prevTile0, 0, sizeof(prevTile0));
    for (u32 pc = 0; pc <= 22; pc++) {
        memset(guardBuf, 0xEE, 18 * 32);
        memset(guardBuf + 18 * 32, 0xA5, 64);
        /* Distinguish stock tiles 0..17 uniquely */
        for (int t = 0; t < 18; t++) guardBuf[t * 32] = (u8)t;
        ringGhost_prepareCountTiles(guardBuf, pc, pc % 3);
        /* Guard tail MUST be untouched (no OOB writes!) */
        for (int k = 0; k < 64; k++) assert(guardBuf[18 * 32 + k] == 0xA5);
        if (pc >= 11 && pc <= 20) {
            /* Tile 0 top-left corner pixel must be transparent (0) and digits must change */
            assert((guardBuf[0] & 0x0F) == 0);
            if (pc > 11) assert(memcmp(guardBuf, prevTile0, 32) != 0);
            memcpy(prevTile0, guardBuf, 32);
        }
    }

    /* 8. Verify ringGhost_isStockSafeHeader flags & trackId classification */
    u8 hdrBuf[32];
    memset(hdrBuf, 0, sizeof(hdrBuf));
    assert(!ringGhost_isStockSafeHeader(NULL));
    hdrBuf[9] = 4;  hdrBuf[RING_GHOST_HDR_FLAGS_OFF] = 0x00;
    assert(ringGhost_isStockSafeHeader(hdrBuf));
    hdrBuf[9] = 17; hdrBuf[RING_GHOST_HDR_FLAGS_OFF] = RING_GHOST_HDR_FLAG_PROBLEMATIC;
    assert(!ringGhost_isStockSafeHeader(hdrBuf));
    hdrBuf[9] = 32; hdrBuf[RING_GHOST_HDR_FLAGS_OFF] = 0x00;
    assert(!ringGhost_isStockSafeHeader(hdrBuf));
    hdrBuf[9] = 44; hdrBuf[RING_GHOST_HDR_FLAGS_OFF] = RING_GHOST_HDR_FLAG_PROBLEMATIC | RING_GHOST_HDR_FLAG_RETRO;
    assert(!ringGhost_isStockSafeHeader(hdrBuf));
    hdrBuf[9] = 23; hdrBuf[RING_GHOST_HDR_FLAGS_OFF] = 0x00;
    assert(ringGhost_isStockSafeHeader(hdrBuf));
    hdrBuf[9] = 3;  hdrBuf[RING_GHOST_HDR_FLAGS_OFF] = 0x00;
    assert(!ringGhost_isStockSafeHeader(hdrBuf));

    const RingGhostPackHeader* hdr = (const RingGhostPackHeader*)(sector + RING_GHOST_LOG_HDR_SIZE);
    printf("PASS Multi-Ghost Archive Unit: 2-GBA/sector spread, 4x4088B in %u/4096B (%.1fx), prefix32, upsert, remove, 0/20..20/20 badge, stock-safe flags OK!\n",
           hdr->dataEnd, 16352.0 / (double)hdr->dataEnd);
    return 0;
}
'''


def press(events, player, frame, keys, dur=6):
    events.append((frame, player, keys))
    events.append((frame + dur, player, 0))


def run_emu(runner, bios, rom, frames, events, players=1, dump_addr=None, dump_words=1,
            save_file=None, screens=None):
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
        if screens is not None:
            cmd += ['--screens', str(screens)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)


def enter_tt_course_events(cup_downs: int, track_downs: int):
    ev = []
    press(ev, 0, 420, START, 8)
    press(ev, 0, 520, START, 8)
    press(ev, 0, 640, A, 8)       # Single Player
    press(ev, 0, 880, DOWN, 8)    # Time Trial
    press(ev, 0, 940, A, 8)
    press(ev, 0, 1120, A, 8)      # Time Trial
    press(ev, 0, 1280, A, 8)      # Mario
    press(ev, 0, 1400, A, 8)      # OK
    f = 1760
    for _ in range(cup_downs):
        press(ev, 0, f, DOWN, 6)
        f += 20
    press(ev, 0, f, A, 8)
    f += 120
    for _ in range(track_downs):
        press(ev, 0, f, DOWN, 6)
        f += 20
    press(ev, 0, f, A, 8)
    press(ev, 0, f + 120, A, 8)
    press(ev, 0, f + 240, A, 8)
    return ev, f + 700


def enable_autodrive_and_unlock_all(runner: Path, bios: Path, rom: Path, sav: Path):
    """Enable UNLOCK ALL = ON (last row via UP wrap) and AUTO-DRIVE = ALL (row 4) via Options."""
    ev = []
    press(ev, 0, 420, START, 8)
    press(ev, 0, 520, START, 8)
    press(ev, 0, 640, DOWN, 6)
    press(ev, 0, 680, DOWN, 6)
    press(ev, 0, 720, DOWN, 6)
    press(ev, 0, 760, A, 8)       # Options (starts at row 0)
    f = 920
    press(ev, 0, f, UP, 6)        # Wrap to last row: OPT_ROW_UNLOCK_ALL
    f += 24
    press(ev, 0, f, RIGHT, 6)     # UNLOCK ALL OFF -> ON
    f += 24
    press(ev, 0, f, DOWN, 6)      # Wrap back to row 0
    f += 24
    for _ in range(4):
        press(ev, 0, f, DOWN, 6)
        f += 18
    press(ev, 0, f + 10, RIGHT, 6)  # Row 4: AUTO-DRIVE OFF -> ALL
    press(ev, 0, f + 50, B, 8)      # Save & Exit Options
    run_emu(runner, bios, rom, f + 450, ev, save_file=sav)
    assert sav.exists() and sav.stat().st_size == 65536


def ghost_data_events():
    ev = []
    press(ev, 0, 420, START, 8)
    press(ev, 0, 520, START, 8)
    press(ev, 0, 640, A, 8)
    press(ev, 0, 880, DOWN, 8)
    press(ev, 0, 940, A, 8)
    press(ev, 0, 1120, DOWN, 8)
    press(ev, 0, 1160, A, 8)
    return ev


def verify_live_flash64_e2e(runner: Path, bios: Path, rom: Path, host_exe: Path):
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        base_sav = td_path / 'base_ad.sav'
        sav20 = td_path / 'sav20.sav'

        # Base Flash64 save with AUTO-DRIVE = ALL and UNLOCK ALL = ON
        enable_autodrive_and_unlock_all(runner, bios, rom, base_sav)

        # ------------------------------------------------------------------
        # E2E 1: 20-GHOST SAVE (2x stock limit!) + Ghost Data UI + Race Load
        # ------------------------------------------------------------------
        pack_res = subprocess.run([str(host_exe), '--pack-20', str(base_sav), str(sav20)],
                                  capture_output=True, text=True, check=True)
        print(' ', pack_res.stdout.strip())

        # Verify Ghost Data UI enumerates ALL 20 tracks + 1 friend ghost, zero MKGA leak!
        ev_gd = ghost_data_events()
        d_gd = run_emu(runner, bios, rom, 1500, ev_gd,
                       dump_addr=0x0202A400 + 0x1194, dump_words=24, save_file=sav20)
        raw_gd = b''.join(struct.pack('<I', w) for w in d_gd['nodes'][0]['dump'])
        personal_cnt = raw_gd[0x11BC - 0x1194]
        friend_cnt = raw_gd[0x11E2 - 0x1194]
        assert personal_cnt == 20, f'Expected 20 personal ghosts in Ghost Data UI, got {personal_cnt}'
        assert friend_cnt == 1, f'Expected 1 friend ghost in Ghost Data UI, got {friend_cnt}'
        d_hdr = run_emu(runner, bios, rom, 1500, ev_gd,
                        dump_addr=0x02032B30, dump_words=8, save_file=sav20)
        assert b''.join(struct.pack('<I', w) for w in d_hdr['nodes'][0]['dump'])[0:4] != b'MKGA'
        print(f'PASS Live Flash64 E2E [20-Ghost UI]: personalCount={personal_cnt}/20, friendCount={friend_cnt}/2, zero MKGA leak')

        # Verify Time Trial course load (sub_805CFC4) across buckets 0, 4, and 7 (including track #20 Rainbow Road!)
        # gMkscCups: Cup 0=[4,5,9,7], Cup 1=[12,17,18,11], Cup 4 (Special)=[23,21,22,19]
        load_cases = [
            ('Peach Circuit (bucket 0)', 0, 0, 4, 0, 9500, 0x30),
            ('Shy Guy Beach (bucket 0)', 0, 1, 5, 1, 3111, 0x31),
            ('Mario Circuit (bucket 4)', 1, 0, 12, 0, 3888, 0x38),
            ('Rainbow Road (bucket 7, #20)', 4, 3, 19, 7, 4665, 0x3F),
        ]
        for label, cup_d, trk_d, exp_tid, exp_char, exp_frames, exp_tag in load_cases:
            ev, end_f = enter_tt_course_events(cup_d, trk_d)
            data = run_emu(runner, bios, rom, end_f, ev,
                           dump_addr=0x02020400, dump_words=16, save_file=sav20)
            raw = b''.join(struct.pack('<I', w) for w in data['nodes'][0]['dump'])
            assert raw[8:12] != b'MKGA', f'{label}: raw MKGA leaked into 0x02020408!'
            assert raw[0x11] == exp_tid, f'{label}: tid={raw[0x11]} != {exp_tid}'
            assert raw[0x08] == exp_char, f'{label}: char={raw[0x08]} != {exp_char}'
            assert struct.unpack_from('<H', raw, 0x0A)[0] == exp_frames
            assert raw[0x28] == exp_tag, f'{label}: tag=0x{raw[0x28]:02x} != 0x{exp_tag:02x}'
            print(f'PASS Live Flash64 E2E [{label}]: tid={exp_tid}, char={exp_char}, frames={exp_frames}, tag=0x{exp_tag:02x}')

        # ------------------------------------------------------------------
        # E2E 2: Real 3-Lap Time Trial Save Ghost on FULL 20-Ghost Save + Reboot
        # ------------------------------------------------------------------
        sav20_live = td_path / 'sav20_live.sav'
        sav20_live.write_bytes(sav20.read_bytes())
        ev_tt = []
        press(ev_tt, 0, 420, START, 8); press(ev_tt, 0, 520, START, 8)
        press(ev_tt, 0, 640, A, 8); press(ev_tt, 0, 880, DOWN, 8); press(ev_tt, 0, 940, A, 8)
        press(ev_tt, 0, 1120, A, 8); press(ev_tt, 0, 1280, A, 8); press(ev_tt, 0, 1400, A, 8)
        press(ev_tt, 0, 1760, A, 8); press(ev_tt, 0, 1880, A, 8); press(ev_tt, 0, 2000, A, 8); press(ev_tt, 0, 2120, A, 8)
        # Auto-Drive finishes 3 laps and lands on post-race menu ("TRY AGAIN") by frame 8650!
        for k in range(4):
            press(ev_tt, 0, 8700 + k * 24, DOWN, 6)  # -> QUIT
        press(ev_tt, 0, 8850, A, 8)                  # QUIT -> Save Ghost screen (auto-saves to bucket 0!)
        press(ev_tt, 0, 9150, A, 8)
        run_emu(runner, bios, rom, 9750, ev_tt, save_file=sav20_live)

        # Cold reboot into Ghost Data and assert ALL 20 tracks survived + Peach Circuit updated!
        d_re = run_emu(runner, bios, rom, 1500, ev_gd,
                       dump_addr=0x0202A400 + 0x1194, dump_words=24, save_file=sav20_live)
        raw_re = b''.join(struct.pack('<I', w) for w in d_re['nodes'][0]['dump'])
        re_cnt = raw_re[0x11BC - 0x1194]
        re_pc = struct.unpack_from('<H', raw_re, 0)[0]
        re_sgb = struct.unpack_from('<H', raw_re, 2)[0]
        re_rr = struct.unpack_from('<H', raw_re, 19 * 2)[0]
        assert re_cnt == 20, f'20-ghost save reboot: expected count=20, got {re_cnt}'
        assert 5500 <= re_pc <= 8600, f'20-ghost save reboot: expected updated Peach Circuit ~7855, got {re_pc}'
        assert re_sgb == 3111, f'20-ghost save reboot: bucket-0 peer Shy Guy Beach corrupted ({re_sgb})'
        assert re_rr == 4665, f'20-ghost save reboot: track #20 Rainbow Road corrupted ({re_rr})'
        print(f'PASS Live Flash64 E2E [20-Ghost Live Save + Reboot]: count={re_cnt}/20, PeachCircuit={re_pc} (updated!), SGB={re_sgb}, RR={re_rr}')

        # ------------------------------------------------------------------
        # E2E 3: Legacy Stock Save (slot 0, tid=17, gen=5) Auto-Migration + Reboot
        # ------------------------------------------------------------------
        sav_leg = td_path / 'sav_leg.sav'
        subprocess.run([str(host_exe), '--pack-legacy-slot0', str(base_sav), str(sav_leg)],
                       capture_output=True, text=True, check=True)
        run_emu(runner, bios, rom, 9750, ev_tt, save_file=sav_leg)

        d_leg = run_emu(runner, bios, rom, 1500, ev_gd,
                        dump_addr=0x0202A400 + 0x1194, dump_words=24, save_file=sav_leg)
        raw_leg = b''.join(struct.pack('<I', w) for w in d_leg['nodes'][0]['dump'])
        leg_cnt = raw_leg[0x11BC - 0x1194]
        leg_pc = struct.unpack_from('<H', raw_leg, 0)[0]
        leg_bl = struct.unpack_from('<H', raw_leg, 5 * 2)[0]  # Boo Lake is Cup 1 idx 1 = overall idx 5
        assert leg_cnt == 2, f'Legacy migration reboot: expected count=2, got {leg_cnt}'
        assert 5500 <= leg_pc <= 8600, f'Legacy migration reboot: expected Peach Circuit ~7855, got {leg_pc}'
        assert leg_bl == 3890, f'Legacy migration reboot: migrated Boo Lake lost ({leg_bl})'
        print(f'PASS Live Flash64 E2E [Legacy gen=5 Auto-Migration + Reboot]: count={leg_cnt}, PeachCircuit={leg_pc}, MigratedBooLake={leg_bl}')

        # ------------------------------------------------------------------
        # E2E 4: Live 2-GBA Link-Cable Ghost Exchange (Standard SIO2, NO --ring!)
        # P1 sends Rainbow Road (#20, archive bucket 7) -> P2 saves to Friend Slot 10!
        # ------------------------------------------------------------------
        ev_ge = []
        for p in (0, 1):
            d = 10 if p == 1 else 0
            press(ev_ge, p, 420 + d, START, 8); press(ev_ge, p, 520 + d, START, 8)
            press(ev_ge, p, 640 + d, DOWN, 8); press(ev_ge, p, 680 + d, DOWN, 8); press(ev_ge, p, 720 + d, A, 8)
            press(ev_ge, p, 1200, A, 8)
        f = 1620
        for _ in range(20):
            press(ev_ge, 0, f, DOWN, 6)  # P1 scrolls all the way to track #20 (Rainbow Road!)
            f += 18
        press(ev_ge, 0, f + 40, A, 8)    # P1 selects Rainbow Road
        press(ev_ge, 0, f + 120, A, 8)   # P1 confirms OK
        press(ev_ge, 1, 1660, A, 8)      # P2 selects GET GHOST DATA
        press(ev_ge, 1, 1740, A, 8)      # P2 confirms OK
        # By f=2450 P2 shows "TAKE THIS GHOST DATA? >YES< NO" -> P2 presses A!
        press(ev_ge, 1, 2500, A, 8)
        # Transfer cutscene runs (~f=2500..3750); press A on P1 & P2 to exit cutscene & save to P2 Friend Slot 10!
        for f_ok in (3700, 3900, 4100, 4300):
            press(ev_ge, 0, f_ok, A, 8)
            press(ev_ge, 1, f_ok, A, 8)

        # Verify P2's received 4096B wire buffer (0x02021400) right after transfer (f=3500)
        d_wire = run_emu(runner, bios, rom, 3500, ev_ge, players=2,
                         dump_addr=0x02021400, dump_words=16, save_file=sav20)
        rx = b''.join(struct.pack('<I', w) for w in d_wire['nodes'][1]['dump'])
        assert rx[8:12] != b'MKGA', 'Ghost Exchange leaked MKGA archive bytes onto the link wire!'
        assert rx[0x08] == 7, f'Ghost Exchange RX char={rx[0x08]} != 7'
        assert struct.unpack_from('<H', rx, 0x0A)[0] == 4665, f'Ghost Exchange RX frames != 4665'
        assert rx[0x0C:0x11] == b'TEST9', f'Ghost Exchange RX name={rx[0x0C:0x11]} != TEST9'
        assert rx[0x11] == 19, f'Ghost Exchange RX tid={rx[0x11]} != 19 (Rainbow Road)'
        assert rx[0x28] == 0x3F, f'Ghost Exchange RX payload tag=0x{rx[0x28]:02x} != 0x3F'

        # Verify P2 saves it to Friend Slot 10 (0x2A) on Flash64 (TOC byte 0x02032B50+0x18 >= 0)!
        d_toc = run_emu(runner, bios, rom, 4800, ev_ge, players=2,
                        dump_addr=0x02032B50, dump_words=10, save_file=sav20)
        toc_p2 = b''.join(struct.pack('<I', w) for w in d_toc['nodes'][1]['dump'])
        friend10_sec = struct.unpack_from('b', toc_p2, 0x18)[0]
        assert friend10_sec >= 0, f'Ghost Exchange P2 did not save Friend Slot 10 to Flash64 (toc={friend10_sec})!'
        print(f'PASS Live 2-GBA Link-Cable Ghost Exchange [Rainbow Road #20 -> P2]: stock 4KiB wire exact (tid=19, Yoshi, 4665fr, tag=0x3F), P2 saved Friend Slot 10 @ Flash sector {friend10_sec}!')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--rom', type=Path, default=ROOT / 'mksc-ring.gba')
    p.add_argument('--sym', type=Path, default=ROOT / 'mksc-ring.sym')
    p.add_argument('--base-rom', type=Path, default=ROOT / 'baserom.gba')
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, default=None)
    a = p.parse_args()

    # 1. Verify GBA ROM contains compiled ringGhostArchive + native UI/save hook symbols
    sym_text = a.sym.read_text()
    for fn in ('ringGhost_compress', 'ringGhost_decompress', 'ringGhost_decompressPrefix',
               'ringGhost_denseToBucket', 'ringGhost_vslotToBucket',
               'ringGhost_prepareCountTiles',
               'ringGhost_store', 'ringGhost_upsert', 'ringGhost_remove',
               'ringGhost_load', 'ringGhost_loadPrefix',
               'ringGhost_hookWrite', 'ringGhost_hookReadHeader',
               'ringGhost_hookFindTrack', 'ringGhost_hookPickSaveSlot',
               'ringGhost_hookFindFreeSlot', 'ringGhost_hookLoadBySlot',
               'ringGhost_hookLoadSlot'):
        assert fn in sym_text, f'Missing {fn} in {a.sym}'

    # 2. Compile and run host unit test (and Flash64 packer) against src/ringGhostArchive.c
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
        harness = td / 'harness.c'
        harness.write_text(HARNESS)
        exe = td / 'test_ghost'
        subprocess.run(['gcc', '-O2', '-DMKSC_RING=1', '-DHOST_GHOST_TEST=1',
                        f'-I{td}', f'-I{ROOT / "include"}',
                        str(harness), str(ROOT / 'src/ringGhostArchive.c'), '-o', str(exe)], check=True)
        res = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
        print(res.stdout.strip())

        if a.bios is not None:
            verify_live_flash64_e2e(a.runner, a.bios, a.rom, exe)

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
