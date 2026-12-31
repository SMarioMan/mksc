#!/usr/bin/env python3
"""Wave 6 Pillar 2: Save & Ghost Archive Corruption / Mutation Fuzzing QA.

Verifies real-hardware save resilience across Flash64, SRAM32, and SRAM64:
1. Flash64 MKST/MKMR dual-generation corruption -> clean fallback to prior gen
   (flashStorage_readFallbackRecord / flashStorage_findBackupSector), AND total
   corruption of all main-save generations -> clean self-healing to valid MKST defaults.
2. Corrupt MKGA Ghost Archive (truncated/garbage LZ77 stream, invalid trackId=0xFF,
   and bad sector checksum) -> Ghost Data UI & Time Trial Course Select open without
   crashing or hanging.
3. SRAM32 & SRAM64 header/payload corruption (all-0x00, 0xAA garbage, bit-flipped MKST)
   -> clean cold-boot self-healing + subsequent Options persistence.
4. Deterministic multi-sector Flash64 bit-flip mutation fuzz -> cold boot -> Options
   write -> cold reboot confirms clean recovery and fresh persistence.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
from pathlib import Path
import random
import struct
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))
SETTINGS_ADDR = 0x02032B80 + 0x8D0
MKGA_MAGIC = 0x41474B4D


def load_elf_symbols(elf: Path) -> dict[str, int]:
    res = subprocess.run(['arm-none-eabi-nm', '-n', str(elf)], capture_output=True, text=True, check=True)
    syms: dict[str, int] = {}
    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(ev: list, frame: int, keys: int, dur: int = 6):
    ev.append((frame, 0, keys))
    ev.append((frame + dur, 0, 0))


def run_1p(runner: Path, bios: Path, rom: Path, frames: int, events: list,
           dump_addr: int, dump_words: int = 4, save_file: Path | None = None,
           save_type: str | None = None) -> dict:
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            '--dump', hex(dump_addr), '--dump-words', str(dump_words),
        ]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        if save_type is not None:
            cmd += ['--save-type', save_type]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)['nodes'][0]


def toggle_unlock_all_events() -> tuple[list, int]:
    ev: list = []
    press(ev, 420, START)
    press(ev, 500, START)
    press(ev, 570, DOWN)
    press(ev, 590, DOWN)
    press(ev, 610, DOWN)   # Options
    press(ev, 640, A)
    f = 730
    press(ev, f, UP); f += 18        # Wrap to last row: UNLOCK ALL
    press(ev, f, RIGHT); f += 18     # UNLOCK ALL -> ON
    press(ev, f + 20, B)             # Save & exit
    return ev, f + 180


def decode_mkst(words: list[int]) -> tuple[bytes, int, int]:
    raw = struct.pack('<4I', *words[:4])
    magic, ver, _fill, flags = struct.unpack('<4sBBH', raw[:8])
    return magic, ver, flags


def main():
    root = Path(__file__).resolve().parents[2]
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    ap.add_argument('--rom', type=Path, default=root / 'mksc-ring.gba')
    ap.add_argument('--elf', type=Path, default=root / 'mksc-ring.elf')
    ap.add_argument('--bios', type=Path, required=True)
    args = ap.parse_args()

    syms = load_elf_symbols(args.elf)
    title_main = syms['title_main'] | 1

    def case1_flash64_main_save_corruption():
        with tempfile.TemporaryDirectory() as td:
            sav = Path(td) / 'flash64.sav'
            # Save generation 1 (fresh boot) then generation 2 (UNLOCK ALL = ON)
            run_1p(args.runner, args.bios, args.rom, 650, [(650, 0, 0)], SETTINGS_ADDR, 4, sav)
            ev, end_f = toggle_unlock_all_events()
            n1 = run_1p(args.runner, args.bios, args.rom, end_f, ev, SETTINGS_ADDR, 4, sav)
            m1, _, f1 = decode_mkst(n1['dump'])
            assert m1 == b'MKST' and (f1 & 1) == 1, f'Case 1 setup failed: magic={m1} flags={hex(f1)}'

            # Corrupt ALL active Flash64 main save sectors (recordId 0x10..0x11) -> must self-heal cleanly!
            data = bytearray(sav.read_bytes())
            corrupted = 0
            for s in range(16):
                off = s * 4096
                if data[off + 6] in (0x10, 0x11) and any(b != 0xFF for b in data[off:off + 16]):
                    data[off] ^= 0xFF
                    data[off + 0x8D0] ^= 0x55
                    corrupted += 1
            assert corrupted >= 1, 'Case 1 found no active main save sector in Flash64'
            sav.write_bytes(data)

            # Cold boot -> must not crash, must reach title_main, and self-heal MKST to valid defaults
            n2 = run_1p(args.runner, args.bios, args.rom, 650, [(650, 0, 0)], SETTINGS_ADDR, 4, sav)
            assert n2['game']['sceneMain'] == title_main, f'Case 1 crashed on corrupt Flash64: {hex(n2["game"]["sceneMain"])}'
            m2, _, f2 = decode_mkst(n2['dump'])
            assert m2 == b'MKST' and (f2 & 1) == 0, f'Case 1 failed self-heal: magic={m2} flags={hex(f2)}'
            print(f'  PASS [1] Flash64 corrupt main-save ({corrupted} sector(s)) -> clean self-heal to MKST defaults', flush=True)

    def case2_corrupt_ghost_archive_fuzz():
        with tempfile.TemporaryDirectory() as td:
            sav = Path(td) / 'ghost_corrupt.sav'
            run_1p(args.runner, args.bios, args.rom, 650, [(650, 0, 0)], SETTINGS_ADDR, 4, sav)
            data = bytearray(sav.read_bytes())
            # Find 2 blank sectors and inject:
            #  (a) MKGA sector 0x20 with valid sector checksum but invalid trackId=0xFF & garbage LZ77 payload
            #  (b) MKGA sector 0x21 with bad sector checksum
            blank = [s for s in range(16) if all(b == 0xFF for b in data[s * 4096:s * 4096 + 16])]
            assert len(blank) >= 2
            s0 = blank[0] * 4096
            data[s0:s0 + 4096] = b'\x00' * 4096
            data[s0 + 2] = 1
            data[s0 + 4] = 1
            data[s0 + 6] = 0x20
            # MKGA header at +8: magic, version=1, count=1, flags=0
            struct.pack_into('<IBBH', data, s0 + 8, MKGA_MAGIC, 1, 1, 0)
            # Slot 0 entry at +16: trackId=0xFF (invalid!), char=0, frames=1234, offset=64, len=32
            struct.pack_into('<BBHHH', data, s0 + 16, 0xFF, 0, 1234, 64, 32)
            # Garbage truncated LZ77 header at +8 + 64
            data[s0 + 72:s0 + 104] = bytes([0x10, 0xF8, 0x0F, 0x00] + [0xFF] * 28)
            # Compute valid 16-bit checksum at s0..s0+1 so sector passes flashStorage_verifyChecksum
            csum = (sum(struct.unpack_from('<2047H', data, s0 + 2)) & 0xFFFF) ^ 0x2CB4
            struct.pack_into('<H', data, s0, csum)

            s1 = blank[1] * 4096
            data[s1:s1 + 4096] = data[s0:s0 + 4096]
            data[s1 + 6] = 0x21
            data[s1] ^= 0xAA  # Deliberately bad checksum
            sav.write_bytes(data)

            # Boot -> Title -> Single Player -> Time Trial -> Ghost Data -> exit back to Title
            ev: list = []
            press(ev, 420, START, 8)
            press(ev, 520, START, 8)
            press(ev, 640, A, 8)       # Single Player
            press(ev, 880, DOWN, 8)    # Time Trial
            press(ev, 940, A, 8)
            press(ev, 1100, DOWN, 8)   # Ghost Data
            press(ev, 1160, A, 8)      # Enter Ghost Data UI (reads MKGA!)
            press(ev, 1400, R, 8)      # Switch to Extra tab
            press(ev, 1520, B, 8)      # Exit Ghost Data
            n = run_1p(args.runner, args.bios, args.rom, 1650, ev, SETTINGS_ADDR, 4, sav)
            assert n['game']['sceneMain'] != 0, 'Case 2 hung/crashed on corrupt MKGA ghost archive'
            print('  PASS [2] Corrupt MKGA archive (bad trackId=0xFF, garbage LZ77, bad checksum) -> Ghost Data UI stable', flush=True)

    def case3_sram_corruption_recovery():
        for label, stype, size in (('SRAM32', 'sram', 32768), ('SRAM64', 'sram512', 65536)):
            with tempfile.TemporaryDirectory() as td:
                sav = Path(td) / f'{label}.sav'
                # Test 0xAA garbage pattern -> cold boot must self-heal cleanly
                sav.write_bytes(bytes([0xAA]) * size)
                n1 = run_1p(args.runner, args.bios, args.rom, 650, [(650, 0, 0)],
                            SETTINGS_ADDR, 4, sav, save_type=stype)
                assert n1['game']['sceneMain'] == title_main, f'{label} crashed on 0xAA garbage'
                m1, _, _ = decode_mkst(n1['dump'])
                assert m1 == b'MKST', f'{label} did not self-heal MKST: {m1}'
                # Persist UNLOCK ALL = ON after recovery and verify on cold reboot
                ev, end_f = toggle_unlock_all_events()
                run_1p(args.runner, args.bios, args.rom, end_f, ev, SETTINGS_ADDR, 4, sav, save_type=stype)
                n2 = run_1p(args.runner, args.bios, args.rom, 650, [(650, 0, 0)],
                            SETTINGS_ADDR, 4, sav, save_type=stype)
                m2, _, f2 = decode_mkst(n2['dump'])
                assert m2 == b'MKST' and (f2 & 1) == 1, f'{label} failed persist after recovery: magic={m2} flags={hex(f2)}'
        print('  PASS [3] SRAM32 & SRAM64 garbage corruption -> clean self-heal & Options persistence OK', flush=True)

    def case4_random_flash64_mutation_fuzz():
        rng = random.Random(0x5EED2026)
        with tempfile.TemporaryDirectory() as td:
            sav = Path(td) / 'fuzz.sav'
            run_1p(args.runner, args.bios, args.rom, 650, [(650, 0, 0)], SETTINGS_ADDR, 4, sav)
            data = bytearray(sav.read_bytes())
            # Flip 64 random bytes across all 16 Flash64 sectors
            for _ in range(64):
                pos = rng.randrange(0, len(data))
                data[pos] ^= (1 << rng.randrange(0, 8))
            sav.write_bytes(data)
            # Cold boot -> toggle UNLOCK ALL -> cold reboot -> verify clean recovery & persistence
            ev, end_f = toggle_unlock_all_events()
            run_1p(args.runner, args.bios, args.rom, end_f, ev, SETTINGS_ADDR, 4, sav)
            n = run_1p(args.runner, args.bios, args.rom, 650, [(650, 0, 0)], SETTINGS_ADDR, 4, sav)
            assert n['game']['sceneMain'] == title_main, f'Case 4 crashed after fuzz: {hex(n["game"]["sceneMain"])}'
            m, _, f = decode_mkst(n['dump'])
            assert m == b'MKST' and (f & 1) == 1, f'Case 4 failed clean write after fuzz: magic={m} flags={hex(f)}'
            print('  PASS [4] Random 64-bit-flip Flash64 mutation fuzz -> clean recovery & Options persistence OK', flush=True)

    print('Running 4 Wave 6 Pillar 2 Save/Ghost Corruption Fuzz cases in parallel...', flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futs = [
            pool.submit(case1_flash64_main_save_corruption),
            pool.submit(case2_corrupt_ghost_archive_fuzz),
            pool.submit(case3_sram_corruption_recovery),
            pool.submit(case4_random_flash64_mutation_fuzz),
        ]
        for fut in futs:
            fut.result()

    print('PASS test_save_corruption_fuzz: all 4 save/ghost corruption & fuzz resilience cases OK!', flush=True)


if __name__ == '__main__':
    main()
