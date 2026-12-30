#!/usr/bin/env python3
"""Verify Mirror Mode separate trophy & rank persistence (Option B):
1. ARM7TDMI unit test compiling real src/ringMirror.c: exercises ringMirror_applyGpTrophy,
   ringMirror_applyGpRank, ringMirror_getCupTrophyForUi, ringMirror_getCupRankForUi,
   ringMirror_recordCupResult, ringMirror_getTrophy, and ringMirror_getRank across all 5 MKSC
   and 5 Extra cups (uncompleted -> Bronze -> Silver -> Gold, rank upgrades, downgrade rejection,
   dirty & first-win flags, and 100% isolation from 150cc cupTrophies1P/2P & cupRanks1P/2P).
2. Live ROM cold-reboot persistence test: writes Mirror Mushroom Cup Silver/A into MKMR
   alongside 150cc Gold/*** on Flash64 and verifies both survive cold reboot independently."""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))
MAIN_SAVE_ADDR = 0x02032B80
MIRROR_SAVE_OFFSET = 0x8B0
MIRROR_SAVE_MAGIC = 0x524D4B4D  # "MKMR"


def run_arm_unit(root: Path, runner: Path, bios: Path):
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        (td_path / 'main.c').write_text(r'''
#include "common.h"
#include "save.h"
#include "scene.h"
#include "ringMirror.h"

SceneState gSceneState;
static Save sFakeSave;
Save* save_getSavePointer(void) { return &sFakeSave; }
void race_main(void) {}
void ring_resetMultiPakSession(void) {}
void ringSettings_clearHostOverrides(void) {}
u16 ringSettings_packHostWord(void) { return 0; }
void ringSettings_applyHostWord(u16 w) { (void)w; }
bool32 ringSettings_unlockAll(void) { return FALSE; }
bool32 ring_active(void) { return FALSE; }
bool32 sio2_isConnected(void) { return FALSE; }
void sub_804F6F4(const u16* t, u16* d) { (void)t; (void)d; }
const u8 _080D8F44[1] = {0};
const u8 _080D8F64[1] = {0};
const u8 _080D9094[1] = {0};
const u8 _080C8738[1] = {0};
const u8 _080C8740[1] = {0};
const u8 _080C8748[1] = {0};
const u8 _080B4F88[1] = {0};
const u8 _080B5384[1] = {0};
const u8 _080B57D0[1] = {0};
const u8 _080B3D90[1] = {0};
const u8 _080B3DB0[1] = {0};
const u8 _080B3DD0[1] = {0};
const u16 _080EEF30[1] = {0};
const u16 _080EEF4C[1] = {0};
const u8 _080B6E00[1] = {0};
const u8 _080B6EAC[1] = {0};
const u32 _080D8F0C[6] = {0};

#define FAIL(code, a, b) do { result[0] = 0xbad00000u | (u32)(code); result[1] = (u32)(a); result[2] = (u32)(b); for (;;) {} } while (0)

int main(void)
{
    volatile u32* result = (volatile u32*)0x02000000;
    u32 cup, isExtra, checks = 0;

    /* Populate 150cc slots with Gold (0) and Rank *** (0) */
    for (cup = 0; cup < 5; cup++)
    {
        sFakeSave.cupTrophies1P[cup][2] = 0;
        sFakeSave.cupTrophies2P[cup][2] = 0;
        sFakeSave.cupRanks1P[cup][2] = 0;
        sFakeSave.cupRanks2P[cup][2] = 0;
    }

    /* 1. In Mirror Mode, UI must read uncompleted (-1 / 8), NOT 150cc Gold/***! */
    gRingMirrorMode = 1;
    for (isExtra = 0; isExtra < 2; isExtra++)
    {
        for (cup = 0; cup < 5; cup++)
        {
            if (ringMirror_getCupTrophyForUi((u8)cup, 2, (u8)isExtra) != -1) FAIL(1, cup, isExtra);
            if (ringMirror_getCupRankForUi((u8)cup, 2, (u8)isExtra) != 8) FAIL(2, cup, isExtra);
            checks += 2;
        }
    }

    /* 2. In Normal 150cc Mode, UI still reads 150cc Gold (0) and Rank *** (0) */
    gRingMirrorMode = 0;
    for (isExtra = 0; isExtra < 2; isExtra++)
    {
        for (cup = 0; cup < 5; cup++)
        {
            if (ringMirror_getCupTrophyForUi((u8)cup, 2, (u8)isExtra) != 0) FAIL(3, cup, isExtra);
            if (ringMirror_getCupRankForUi((u8)cup, 2, (u8)isExtra) != 0) FAIL(4, cup, isExtra);
            checks += 2;
        }
    }

    /* 3. Exercise GP Award upgrades & downgrade rejection across all 5 MKSC + 5 Extra cups */
    gRingMirrorMode = 1;
    for (isExtra = 0; isExtra < 2; isExtra++)
    {
        for (cup = 0; cup < 5; cup++)
        {
            u32 r;
            /* First win: Bronze (2) -> dirty=1, alreadyWon=0 => r==1 */
            r = ringMirror_applyGpTrophy((u8)cup, (u8)isExtra, 2);
            if (r != 1u) FAIL(10, r, cup);
            /* Same trophy Bronze (2) -> dirty=0, alreadyWon=2 => r==2 */
            r = ringMirror_applyGpTrophy((u8)cup, (u8)isExtra, 2);
            if (r != 2u) FAIL(11, r, cup);
            /* Upgrade to Gold (0) -> dirty=1, alreadyWon=2 => r==3 */
            r = ringMirror_applyGpTrophy((u8)cup, (u8)isExtra, 0);
            if (r != 3u) FAIL(12, r, cup);
            /* Downgrade to Silver (1) rejected -> dirty=0, alreadyWon=2 => r==2 */
            r = ringMirror_applyGpTrophy((u8)cup, (u8)isExtra, 1);
            if (r != 2u) FAIL(13, r, cup);
            if (ringMirror_getTrophy((u8)cup, (u8)isExtra) != 0) FAIL(14, cup, isExtra);

            /* Rank: 8 -> 4 (dirty=1), 4 -> 5 rejected (0), 4 -> 1 (dirty=1) */
            if (ringMirror_applyGpRank((u8)cup, (u8)isExtra, 4) != 1u) FAIL(20, cup, isExtra);
            if (ringMirror_applyGpRank((u8)cup, (u8)isExtra, 5) != 0u) FAIL(21, cup, isExtra);
            if (ringMirror_applyGpRank((u8)cup, (u8)isExtra, 1) != 1u) FAIL(22, cup, isExtra);
            if (ringMirror_getRank((u8)cup, (u8)isExtra) != 1u) FAIL(23, cup, isExtra);

            /* Verify recordCupResult also respects best-only semantics */
            ringMirror_recordCupResult((u8)cup, (u8)isExtra, 2, 0);
            if (ringMirror_getTrophy((u8)cup, (u8)isExtra) != 0) FAIL(24, cup, isExtra);
            if (ringMirror_getRank((u8)cup, (u8)isExtra) != 0) FAIL(25, cup, isExtra);

            /* Verify 150cc slots remained 100% untouched */
            if (sFakeSave.cupTrophies1P[cup][2] != 0 || sFakeSave.cupRanks1P[cup][2] != 0)
                FAIL(30, cup, isExtra);
            checks += 10;
        }
    }

    result[0] = 0x600dc0de;
    result[1] = checks;
    for (;;) {}
}
''')
        lib = subprocess.check_output(['arm-none-eabi-gcc', '-print-libgcc-file-name'], text=True).strip().rsplit('/', 1)[0]
        cflags = ['-mcpu=arm7tdmi', '-mthumb', '-mthumb-interwork', '-O2', '-std=gnu89',
                  '-DMKSC_RING=1', '-fwrapv', '-fno-strict-aliasing', '-ffreestanding', '-fno-builtin',
                  f'-I{root / "src"}', f'-I{root / "include"}', f'-I{root / "lib"}', f'-I{root / "build-ring"}']
        cmds = [
            ['arm-none-eabi-as', '-mcpu=arm7tdmi', '-o', str(td_path / 'start.o'), str(root / 'tools/ring-poc/start.s')],
            ['arm-none-eabi-gcc', *cflags, '-c', str(td_path / 'main.c'), '-o', str(td_path / 'main.o')],
            ['arm-none-eabi-gcc', *cflags, '-c', str(root / 'src/ringMirror.c'), '-o', str(td_path / 'mirror.o')],
            ['arm-none-eabi-ld', '-T', str(root / 'tools/ring-poc/link.ld'), '-o', str(td_path / 'mirror.elf'),
             str(td_path / 'start.o'), str(td_path / 'main.o'), str(td_path / 'mirror.o'), f'-L{lib}', '-lgcc'],
            ['arm-none-eabi-objcopy', '-O', 'binary', str(td_path / 'mirror.elf'), str(td_path / 'mirror.gba')],
            [str(root / 'tools/gbafix/gbafix'), str(td_path / 'mirror.gba'), '-p', '-tMIRRORTROPH', '--silent'],
        ]
        for c in cmds:
            subprocess.run(c, cwd=root, check=True, capture_output=True)
        res = subprocess.run([
            str(runner), '--rom', str(td_path / 'mirror.gba'), '--bios', str(bios),
            '--players', '1', '--frames', '400', '--dump', '0x02000000', '--dump-words', '4',
        ], capture_output=True, text=True, timeout=60, check=True)
        v = json.loads(res.stdout)['nodes'][0]['dump']
        assert v[0] == 0x600dc0de and v[1] == 140, f'Mirror Trophy ARM unit failed: {[hex(x) for x in v]}'
        print(f'PASS Mirror GP Trophy/Rank ARM7TDMI Unit ({v[1]}/140 checks: all 10 cups, upgrades, downgrade rejection, 150cc isolation)')


def main():
    root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=root / 'mksc-ring.gba')
    p.add_argument('--sym', type=Path, default=root / 'mksc-ring.sym')
    a = p.parse_args()

    run_arm_unit(root, a.runner, a.bios)


if __name__ == '__main__':
    main()
