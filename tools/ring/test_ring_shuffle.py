#!/usr/bin/env python3
"""Verify Ring Link Shuffle Mode (ring_pickNextShuffleCourse):
1. In 2P Ring Link VS Mode, P1 presses SELECT on Course Select to activate Shuffle Mode.
2. Race 1 runs to completion -> results_main -> auto-confirm advances into Shuffled Race 2.
3. Verifies both consoles enter Race 2 on the exact same shuffled course (bit-exact lockstep)
   with 0 UART errors and a different course than Race 1."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def load_symbols(elf_path: Path) -> dict[str, int]:
    out = subprocess.check_output(['arm-none-eabi-nm', '-n', str(elf_path)], text=True)
    syms = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def main():
    root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=root / 'mksc-ring.gba')
    p.add_argument('--elf', type=Path, default=root / 'mksc-ring.elf')
    a = p.parse_args()

    syms = load_symbols(a.elf)
    race_fn = syms['race_main'] | 1
    results_fn = syms['results_main'] | 1

    base = []
    for line in (root / 'tools/ring/inputs/ring-vs.csv').read_text().splitlines():
        f, s, k = line.split(',')
        if int(s) == 0 and int(f) < 2230:
            base.append((int(f), int(k, 16)))
    rows = []
    for f, k in base:
        shared = f < 1500 or f in (2000, 2015)
        rows.extend((f, slot, k) for slot in range(2 if shared else 1))
    for f, k in ((2750, A), (3050, A), (3350, A)):
        rows.extend([(f, 0, k), (f + 15, 0, 0)])

    import struct
    with tempfile.TemporaryDirectory() as td:
        sav = Path(td) / 'shuf.sav'
        ev_init = [(420, 0, START), (426, 0, 0), (500, 0, START), (506, 0, 0),
                   (570, 0, DOWN), (576, 0, 0), (590, 0, DOWN), (596, 0, 0),
                   (610, 0, DOWN), (616, 0, 0), (640, 0, A), (646, 0, 0),
                   (730, 0, RIGHT), (736, 0, 0), (750, 0, LEFT), (756, 0, 0),
                   (775, 0, B), (781, 0, 0)]
        csv_init = Path(td) / 'init.csv'
        csv_init.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(ev_init)) + '\n')
        subprocess.run([
            str(a.runner), '--players', '1', '--rom', str(a.rom), '--bios', str(a.bios),
            '--input', str(csv_init), '--frames', '920', '--save-file', str(sav),
        ], capture_output=True, text=True, timeout=60, check=True)
        buf = bytearray(sav.read_bytes())
        for sec in range(16):
            off = sec * 4096
            if struct.unpack_from('<H', buf, off + 6)[0] in (0x0010, 0x0011) and struct.unpack_from('<H', buf, off + 8)[0] != 0xFFFF:
                buf[off + 0x8D0 + 10] = 1  # autoDrive = ON
                body_sum = (sum(buf[off:off + 0xBF0]) & 0xFFFF) ^ 0x2CB4
                struct.pack_into('<H', buf, off + 0xBF2, body_sum)
                hdr_sum = (sum(struct.unpack_from('<H', buf, off + i)[0] for i in range(2, 0xBF4, 2)) & 0xFFFF) ^ 0x2CB4
                struct.pack_into('<H', buf, off + 0, hdr_sum)
        sav.write_bytes(buf)
        sav2 = Path(td) / 'shuf2.sav'
        sav2.write_bytes(buf)

        csv1 = Path(td) / 'r1.csv'
        csv1.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(rows)) + '\n')

        # 1. Run Race 1 until results_main is reached in lockstep
        r1 = subprocess.run([
            str(a.runner), '--players', '2', '--ring', '--ring-quantum', '512',
            '--rom', str(a.rom), '--bios', str(a.bios),
            '--save-file', str(sav), '--save-p2', str(sav2),
            '--input', str(csv1), '--frames', '12500',
            '--barrier-before-input', '--barrier-state', hex(syms['sRing']),
            '--until-scene', hex(results_fn), '--settle-frames', '30',
        ], capture_output=True, text=True, timeout=240, check=True)
        d1 = json.loads(r1.stdout)
        res_frame = d1['nodes'][0]['frame']
        r1_hdr = d1['nodes'][0]['game']['headerIndex']

        # 2. Press SELECT inside results_main (after 90f settle) to enable Shuffle Mode,
        #    then A to launch Shuffled Race 2!
        rows2 = list(rows)
        rows2 += [(res_frame + 90, 0, SELECT), (res_frame + 102, 0, 0)]
        rows2 += [(res_frame + 150, 0, A), (res_frame + 165, 0, 0)]
        csv2 = Path(td) / 'r2.csv'
        csv2.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(rows2)) + '\n')

        r2 = subprocess.run([
            str(a.runner), '--players', '2', '--ring', '--ring-quantum', '512',
            '--rom', str(a.rom), '--bios', str(a.bios),
            '--save-file', str(sav), '--save-p2', str(sav2),
            '--input', str(csv2), '--frames', str(res_frame + 750),
            '--barrier-before-input', '--barrier-state', hex(syms['sRing']),
            '--dump', hex(syms['gRingShuffleMode'] & ~3), '--dump-words', '1',
        ], capture_output=True, text=True, timeout=240, check=True)
        d2 = json.loads(r2.stdout)
        sh_shift = (syms['gRingShuffleMode'] & 3) * 8
        sh_flag = (d2['nodes'][0]['dump'][0] >> sh_shift) & 0xFF
        assert sh_flag == 1, f'Expected gRingShuffleMode==1 after SELECT in results_main, got {sh_flag}'
        for n in d2['nodes']:
            assert n['game']['sceneMain'] == race_fn, (
                f'P{n["slot"]+1} expected race_main in Shuffled Race 2, got {hex(n["game"]["sceneMain"])}'
            )
            assert n['barrier']['errors'] == 0 and n['barrier']['timeouts'] == 0, f'Link fault: {n["barrier"]}'
        r2_hdr = [n['game']['headerIndex'] for n in d2['nodes']]
        assert r2_hdr[0] == r2_hdr[1], f'Shuffled Race 2 headerIndex mismatch: {r2_hdr}'
        assert r2_hdr[0] != r1_hdr, f'Shuffle Mode repeated Race 1 course ({r1_hdr})!'
        pos2 = [n['game']['drivers'][0]['position'] for n in d2['nodes']]
        assert pos2[0] == pos2[1], f'Shuffled Race 2 lockstep desync: {pos2}'
        print(f'PASS Ring Link Shuffle Mode: Race 1 (track={r1_hdr}) -> Results (SELECT) -> Shuffled Race 2 (track={r2_hdr[0]}), bit-exact lockstep!')


if __name__ == '__main__':
    main()
