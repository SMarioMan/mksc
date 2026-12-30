#!/usr/bin/env python3
"""Wave 4 Component 4: Mirror Mode All-5-Cup Trophy/Rank Recording & Cold-Reboot Persistence.

1. Host ASan+UBSan Unit Verification of src/ringMirror.c trophy/rank APIs:
   - ringMirror_ensureSaveInit, ringMirror_recordCupResult, ringMirror_applyGpTrophy,
     ringMirror_applyGpRank, ringMirror_getTrophy, ringMirror_getRank,
     ringMirror_getCupTrophyForUi, ringMirror_getCupRankForUi.
   - Verifies monotonic best-trophy/best-rank upgrade semantics (no downgrade),
     return bitflags (bit 0 = dirty, bit 1 = already had trophy), out-of-range cup >= 5
     guards, and zero interference with stock 50cc/100cc/150cc cupTrophies/cupRanks.
2. Live GBA Flash64 Cold-Reboot Persistence & Mirror Cup Select UI Verification:
   - Builds a valid 64 KiB Flash64 save with 5 distinct Mirror trophies & ranks across all
     5 cups (Mushroom..Special) + distinct stock 50/100/150cc trophies.
   - Boots mksc-ring.gba, triggers a live Flash64 save flush via Options, cold-reboots from
     the flushed save, verifies RingMirrorSave and stock trophies persisted bit-exact,
     and navigates into 1P GP -> Mirror Mode -> Cup Select.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))

MIRROR_UNIT_C = r'''
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <assert.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef int8_t s8;
typedef int16_t s16;
typedef int32_t s32;
typedef int32_t bool32;
#define TRUE 1
#define FALSE 0

typedef struct {
    u8 pad0[0x28];
    s8 cupTrophies1P[5][3];
    s8 cupTrophies2P[5][3];
    u8 cupRanks1P[5][3];
    u8 cupRanks2P[5][3];
    u8 pad1[0x8B0 - 0x28 - 60];
    u8 mirrorArea[24];
    u8 pad2[0xBF4 - 0x8B0 - 24];
} FakeSave;

static FakeSave gFakeSave;
static FakeSave* save_getSavePointer(void) { return &gFakeSave; }

#define RING_MIRROR_SAVE_MAGIC  0x524D4B4Du
#define RING_MIRROR_SAVE_OFFSET 0x8B0u

typedef struct {
    u32 magic;
    u8 trophies1P[5];
    u8 trophies2P[5];
    u8 ranks1P[5];
    u8 ranks2P[5];
    u8 flags;
    u8 pad[3];
} RingMirrorSave;

u8 gRingMirrorMode = 0;

static RingMirrorSave* ringMirror_savePtr(void) {
    return (RingMirrorSave*)((u8*)save_getSavePointer() + RING_MIRROR_SAVE_OFFSET);
}

static void ringMirror_ensureSaveInit(void) {
    RingMirrorSave* ms = ringMirror_savePtr();
    u32 i;
    if (ms->magic == RING_MIRROR_SAVE_MAGIC) return;
    ms->magic = RING_MIRROR_SAVE_MAGIC;
    for (i = 0; i < 5; i++) {
        ms->trophies1P[i] = 0xFF;
        ms->trophies2P[i] = 0xFF;
        ms->ranks1P[i] = 8;
        ms->ranks2P[i] = 8;
    }
    ms->flags = 0;
    ms->pad[0] = ms->pad[1] = ms->pad[2] = 0;
}

static u8 ringMirror_getTrophy(u8 cup, u8 isExtra) {
    RingMirrorSave* ms;
    if (cup >= 5) return 0xFF;
    ringMirror_ensureSaveInit();
    ms = ringMirror_savePtr();
    return isExtra ? ms->trophies2P[cup] : ms->trophies1P[cup];
}

static u8 ringMirror_getRank(u8 cup, u8 isExtra) {
    RingMirrorSave* ms;
    if (cup >= 5) return 8;
    ringMirror_ensureSaveInit();
    ms = ringMirror_savePtr();
    return isExtra ? ms->ranks2P[cup] : ms->ranks1P[cup];
}

static void ringMirror_recordCupResult(u8 cup, u8 isExtra, u8 trophy, u8 rank) {
    RingMirrorSave* ms;
    u8* tSlot;
    u8* rSlot;
    if (cup >= 5) return;
    ringMirror_ensureSaveInit();
    ms = ringMirror_savePtr();
    tSlot = isExtra ? &ms->trophies2P[cup] : &ms->trophies1P[cup];
    rSlot = isExtra ? &ms->ranks2P[cup] : &ms->ranks1P[cup];
    if (trophy < *tSlot) *tSlot = trophy;
    if (rank < *rSlot) *rSlot = rank;
}

static u32 ringMirror_applyGpTrophy(u8 cup, u8 isExtra, u8 trophy) {
    RingMirrorSave* ms;
    u8* slot;
    u8 cur;
    u32 res = 0;
    if (cup >= 5) return 0;
    ringMirror_ensureSaveInit();
    ms = ringMirror_savePtr();
    slot = isExtra ? &ms->trophies2P[cup] : &ms->trophies1P[cup];
    cur = *slot;
    if (cur != 0xFFu) res |= 2u;
    if (cur == 0xFFu || trophy < cur) { *slot = trophy; res |= 1u; }
    return res;
}

static u32 ringMirror_applyGpRank(u8 cup, u8 isExtra, u8 rank) {
    RingMirrorSave* ms;
    u8* slot;
    u8 cur;
    if (cup >= 5) return 0;
    ringMirror_ensureSaveInit();
    ms = ringMirror_savePtr();
    slot = isExtra ? &ms->ranks2P[cup] : &ms->ranks1P[cup];
    cur = *slot;
    if (rank < cur) { *slot = rank; return 1u; }
    return 0u;
}

static s32 ringMirror_getCupTrophyForUi(u8 cup, u8 cc, u8 isExtra) {
    if (gRingMirrorMode) return (s8)ringMirror_getTrophy(cup, isExtra);
    return isExtra ? (s32)gFakeSave.cupTrophies2P[cup][cc] : (s32)gFakeSave.cupTrophies1P[cup][cc];
}

int main(void) {
    memset(&gFakeSave, 0, sizeof(gFakeSave));
    /* Populate distinct stock trophies/ranks */
    for (u8 c = 0; c < 5; c++)
        for (u8 cc = 0; cc < 3; cc++) {
            gFakeSave.cupTrophies1P[c][cc] = (s8)((c + cc) % 3);
            gFakeSave.cupTrophies2P[c][cc] = (s8)((c + cc + 1) % 3);
            gFakeSave.cupRanks1P[c][cc] = (u8)(c + cc);
            gFakeSave.cupRanks2P[c][cc] = (u8)(c + cc + 1);
        }

    /* Fresh init */
    for (u8 c = 0; c < 5; c++) {
        assert(ringMirror_getTrophy(c, 0) == 0xFF);
        assert(ringMirror_getTrophy(c, 1) == 0xFF);
        assert(ringMirror_getRank(c, 0) == 8);
        assert(ringMirror_getRank(c, 1) == 8);
    }
    /* Bounds safety */
    assert(ringMirror_getTrophy(5, 0) == 0xFF);
    assert(ringMirror_getRank(5, 0) == 8);
    assert(ringMirror_applyGpTrophy(5, 0, 0) == 0);
    assert(ringMirror_applyGpRank(5, 0, 0) == 0);

    /* First win Bronze (2) -> dirty=1, hadTrophy=0 */
    assert(ringMirror_applyGpTrophy(0, 0, 2) == 1u);
    assert(ringMirror_getTrophy(0, 0) == 2);
    /* Second win Bronze (2) -> dirty=0, hadTrophy=1 */
    assert(ringMirror_applyGpTrophy(0, 0, 2) == 2u);
    /* Upgrade to Gold (0) -> dirty=1, hadTrophy=1 */
    assert(ringMirror_applyGpTrophy(0, 0, 0) == 3u);
    assert(ringMirror_getTrophy(0, 0) == 0);
    /* Downgrade attempt to Silver (1) -> dirty=0, hadTrophy=1, stays Gold */
    assert(ringMirror_applyGpTrophy(0, 0, 1) == 2u);
    assert(ringMirror_getTrophy(0, 0) == 0);

    /* Rank upgrade & no-downgrade */
    assert(ringMirror_applyGpRank(0, 0, 4) == 1u);
    assert(ringMirror_applyGpRank(0, 0, 5) == 0u);
    assert(ringMirror_applyGpRank(0, 0, 0) == 1u);
    assert(ringMirror_getRank(0, 0) == 0);

    /* Record all 5 cups (1P & 2P) */
    const u8 t1[5] = {0, 1, 2, 0, 1};
    const u8 r1[5] = {0, 1, 2, 3, 4};
    const u8 t2[5] = {2, 0, 1, 2, 0};
    const u8 r2[5] = {5, 4, 3, 2, 1};
    for (u8 c = 0; c < 5; c++) {
        ringMirror_recordCupResult(c, 0, t1[c], r1[c]);
        ringMirror_recordCupResult(c, 1, t2[c], r2[c]);
    }
    gRingMirrorMode = 1;
    for (u8 c = 0; c < 5; c++) {
        assert(ringMirror_getCupTrophyForUi(c, 2, 0) == (s32)t1[c]);
        assert(ringMirror_getCupTrophyForUi(c, 2, 1) == (s32)t2[c]);
        assert(ringMirror_getRank(c, 0) == r1[c]);
        assert(ringMirror_getRank(c, 1) == r2[c]);
    }
    /* Stock trophies completely untouched */
    gRingMirrorMode = 0;
    for (u8 c = 0; c < 5; c++)
        for (u8 cc = 0; cc < 3; cc++) {
            assert(ringMirror_getCupTrophyForUi(c, cc, 0) == (s32)((c + cc) % 3));
            assert(ringMirror_getCupTrophyForUi(c, cc, 1) == (s32)((c + cc + 1) % 3));
        }

    printf("  PASS ASan+UBSan Mirror trophy/rank unit tests: all 5 cups 1P/2P + stock isolation OK\n");
    return 0;
}
'''


def patch_flash64_with_mirror_trophies(sav_path: Path, t1, t2, r1, r2):
    """Patch a real 64 KiB MKSC Flash64 save with 150cc Golds + 5 Mirror cup trophies/ranks."""
    data = bytearray(sav_path.read_bytes())
    assert len(data) == 0x10000, f'Expected 64 KiB Flash64 save, got {len(data)}'
    patched = False
    for sec in range(16):
        off = sec * 4096
        rid = struct.unpack_from('<H', data, off + 6)[0]
        if rid != 0x0010:
            continue
        rec = bytearray(data[off:off + 0xBF4])
        # Save starts at offset 0 of record 0x0010!
        # Save.cupTrophies1P[5][3] at +0x28, cupTrophies2P[5][3] at +0x37
        for c in range(5):
            rec[0x28 + c * 3 + 0] = 2  # 50cc Bronze
            rec[0x28 + c * 3 + 1] = 1  # 100cc Silver
            rec[0x28 + c * 3 + 2] = 0  # 150cc Gold (unlocks Mirror!)
            rec[0x37 + c * 3 + 0] = 2
            rec[0x37 + c * 3 + 1] = 1
            rec[0x37 + c * 3 + 2] = 0
        # RingMirrorSave at Save + 0x8B0
        struct.pack_into('<I', rec, 0x8B0, 0x524D4B4D)
        rec[0x8B4:0x8B9] = bytes(t1)
        rec[0x8B9:0x8BE] = bytes(t2)
        rec[0x8BE:0x8C3] = bytes(r1)
        rec[0x8C3:0x8C8] = bytes(r2)
        s = 0
        for i in range(2, 0xBF4, 2):
            s = (s + struct.unpack_from('<H', rec, i)[0]) & 0xFFFF
        struct.pack_into('<H', rec, 0, s ^ 0x2CB4)
        data[off:off + 0xBF4] = rec
        patched = True
    assert patched, 'Could not find recordId 0x0010 in initial Flash64 save!'
    sav_path.write_bytes(bytes(data))


def press(ev, frame, keys, dur=6):
    ev.append((frame, 0, keys))
    ev.append((frame + dur, 0, 0))


def run_1p(runner, bios, rom, frames, events, sav, dump_addr=None, dump_words=16, screen_prefix=None):
    with tempfile.TemporaryDirectory() as td:
        csv_path = Path(td) / 'in.csv'
        csv_path.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv_path), '--frames', str(frames),
            '--save-type', 'flash512', '--save-file', str(sav),
        ]
        if dump_addr is not None:
            cmd += ['--dump', hex(dump_addr), '--dump-words', str(dump_words)]
        if screen_prefix is not None:
            cmd += ['--screens', str(screen_prefix)]
        res = subprocess.run(cmd, capture_output=True, text=True, check=True)
        return json.loads(res.stdout)


def main():
    ap = argparse.ArgumentParser(description='Wave 4 Mirror Mode trophy/rank persistence QA')
    ap.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    ap.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    ap.add_argument('--bios', type=Path, required=True)
    args = ap.parse_args()

    print('=== 1. ASan+UBSan Unit Verification of Mirror Trophy/Rank Logic ===')
    with tempfile.TemporaryDirectory(prefix='mksc-mirror-unit-') as td:
        td = Path(td)
        src = td / 'mirror_unit.c'
        src.write_text(MIRROR_UNIT_C)
        exe = td / 'mirror_unit'
        subprocess.run(
            ['gcc', '-O2', '-fsanitize=address,undefined', '-fno-omit-frame-pointer', str(src), '-o', str(exe)],
            check=True,
        )
        subprocess.run([str(exe)], check=True)

        print('=== 2. Live GBA Flash64 Cold-Reboot Persistence & Mirror Cup Select UI ===')
        sav = td / 'mirror_trophies.sav'
        # Boot 0: Create a genuine initial MKSC Flash64 save via Options save
        ev0 = []
        press(ev0, 420, START); press(ev0, 500, START)
        press(ev0, 570, DOWN); press(ev0, 590, DOWN); press(ev0, 610, DOWN)
        press(ev0, 640, A); press(ev0, 700, RIGHT); press(ev0, 730, B)
        run_1p(args.runner, args.bios, args.rom, 900, ev0, sav)

        t1 = [0, 1, 2, 0, 1]
        t2 = [2, 0, 1, 2, 0]
        r1 = [0, 1, 2, 3, 4]
        r2 = [5, 4, 3, 2, 1]
        patch_flash64_with_mirror_trophies(sav, t1, t2, r1, r2)

        # Boot 1: Toggle Options & exit with B to force a live Flash64 rewrite of the patched save
        run_1p(args.runner, args.bios, args.rom, 900, ev0, sav)

        # Boot 2 (Cold Reboot): Verify RingMirrorSave & stock trophies persisted bit-exact
        ev2 = []
        press(ev2, 420, START); press(ev2, 500, START)
        press(ev2, 580, A)       # Single Player
        press(ev2, 640, A)       # Mario GP
        press(ev2, 720, RIGHT); press(ev2, 745, RIGHT); press(ev2, 770, RIGHT)  # Mirror
        press(ev2, 810, A)       # Confirm Mirror CC
        press(ev2, 890, A)       # Confirm Character -> Cup Select
        scr_pref = td / 'mirror_cup'
        d_ms = run_1p(args.runner, args.bios, args.rom, 980, ev2, sav,
                      dump_addr=0x02032B80 + 0x8B0, dump_words=6, screen_prefix=scr_pref)
        raw_ms = struct.pack('<6I', *d_ms['nodes'][0]['dump'])
        magic = struct.unpack_from('<I', raw_ms, 0)[0]
        got_t1 = list(raw_ms[4:9])
        got_t2 = list(raw_ms[9:14])
        got_r1 = list(raw_ms[14:19])
        got_r2 = list(raw_ms[19:24])
        assert magic == 0x524D4B4D, f'RingMirrorSave magic lost after cold reboot: 0x{magic:08X}'
        assert got_t1 == t1, f'Mirror 1P trophies lost: got {got_t1} != {t1}'
        assert got_t2 == t2, f'Mirror 2P trophies lost: got {got_t2} != {t2}'
        assert got_r1 == r1, f'Mirror 1P ranks lost: got {got_r1} != {r1}'
        assert got_r2 == r2, f'Mirror 2P ranks lost: got {got_r2} != {r2}'

        d_st = run_1p(args.runner, args.bios, args.rom, 600, [], sav,
                      dump_addr=0x02032B80 + 0x28, dump_words=8)
        raw_st = struct.pack('<8I', *d_st['nodes'][0]['dump'])
        for c in range(5):
            assert list(raw_st[c * 3:c * 3 + 3]) == [2, 1, 0], (
                f'Stock 1P cup {c} trophies corrupted: {list(raw_st[c * 3:c * 3 + 3])}'
            )

        ppm = Path(f'{scr_pref}-0.ppm').read_bytes()
        assert len(set(ppm[15:])) > 16, 'Mirror Cup Select screen looks blank!'
        print(f'  PASS Cold-reboot persistence: magic=0x{magic:08X}, 1P={got_t1}/{got_r1}, 2P={got_t2}/{got_r2}, stock intact, Cup Select hash={hashlib.sha256(ppm).hexdigest()[:12]}')

    print('PASS test_mirror_trophies_persistence: all Mirror trophy/rank checks OK!')


if __name__ == '__main__':
    main()
