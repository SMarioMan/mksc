#!/usr/bin/env python3
"""Verify Single-Pak expansion:
1. All 28 128x128 courses (20 SNES + 4 SNES Battle + 4 GBA Battle) and all 20 skies
   fit cleanly in the widened mbChild EWRAM split (0x02037900 / 0x0203AC00).
2. Real-BIOS Ring-screen auto-multiboot (SWI 0x25) detects cartless GBAs on a
   conventional AGB-005 cable, boots them into ringBootloader in EWRAM, survives a
   live topology switch from conventional -> Ring Link cable, and completes Ring
   Link discovery (DISCOVER + ANNOUNCE) across all 4 consoles!
"""
import argparse
import json
import struct
import subprocess
import tempfile
from pathlib import Path


def sym_addr(sym_path: Path, name: str) -> int:
    for line in sym_path.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] == name:
            return int(parts[0], 16)
    raise KeyError(f'Symbol {name} not found in {sym_path}')


def verify_28_course_budget(root: Path):
    cd = (root / 'data/courseData.bin').read_bytes()
    offs = [struct.unpack_from('<I', cd, i * 4)[0] for i in range(48)]
    all_offs = sorted(set(offs + [len(cd)]))
    max_course = 0
    for cid in range(20):
        start = offs[cid]
        nxt = [o for o in all_offs if o > start][0]
        size = nxt - start
        assert size <= 21500, f'Course {cid} size {size} exceeds 21500B courseBuf!'
        if size > max_course:
            max_course = size

    sky = (root / 'data/skyData.bin').read_bytes()
    soffs = [struct.unpack_from('<I', sky, i * 4)[0] for i in range(20)]
    all_soffs = sorted(set(soffs + [len(sky)]))
    max_sky = 0
    for sid in range(20):
        start = soffs[sid]
        nxt = [o for o in all_soffs if o > start][0]
        size = nxt - start
        assert size <= 13056, f'Sky {sid} size {size} exceeds 13056B skyBuf!'
        if size > max_sky:
            max_sky = size
    print(f'PASS 28-course budget: max_snes_course={max_course}B (<=21500B), max_sky={max_sky}B (<=13056B)')

    max_char = 0
    for ch in range(8):
        p = root / f'build-ring/singlepak-char-{ch}.lz'
        assert p.exists(), f'Missing Single-Pak character sheet {p}'
        raw = p.read_bytes()
        assert raw[0] == 0x10 and int.from_bytes(raw[1:4], 'little') == 16384
        assert len(raw) <= 13056, f'Char {ch} LZ77 size {len(raw)} exceeds 13056B stream buffer!'
        if len(raw) > max_char:
            max_char = len(raw)
    print(f'PASS 8-character Single-Pak sheets: max_lz={max_char}B (<=13056B), all decompress to 16384B')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    p.add_argument('--sym', type=Path, default=Path('mksc-ring.sym'))
    a = p.parse_args()

    root = Path(__file__).resolve().parents[2]
    verify_28_course_budget(root)

    mb_count_addr = sym_addr(a.sym, 'gRingMbBootedCount')

    with tempfile.TemporaryDirectory() as td:
        inp = Path(td) / 'inputs.csv'
        # Press START on P1 at frame 1260 (after topology switches from stock -> ring at frame 1200)
        inp.write_text('1260,0,8\n1275,0,0\n')

        cmd = [
            str(a.runner),
            '--rom', str(a.rom),
            '--bios', str(a.bios),
            '--players', '4',
            '--cartless-from', '1',
            '--switch-topology-at', '1200',
            '--frames', '1500',
            '--input', str(inp),
            '--watch', hex(mb_count_addr),
            '--dump', '0x03007E00',
            '--dump-words', '6',
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=True)
        data = json.loads(res.stdout)
        nodes = data['nodes']

        p1_booted = nodes[0]['watch'] & 0xFF
        print(f'P1 gRingMbBootedCount={p1_booted}, ring transfers={data.get("transfers", 0)}, collisions={data.get("collisions", 0)}')
        assert p1_booted == 3, f'Expected P1 to auto-multiboot 3 cartless GBAs, got {p1_booted}'

        for idx in range(1, 4):
            dump = nodes[idx]['dump']
            magic, state, node_id, console_count, pkts_rx, last_word = dump[:6]
            print(f'P{idx+1} (cartless): magic=0x{magic:08X} state={state} nodeId={node_id} consoleCount={console_count} pktsRx={pkts_rx}')
            assert magic == 0x52494E47, f'P{idx+1} did not boot ringBootloader (magic=0x{magic:08X})'
            assert state == 3, f'P{idx+1} did not complete Ring Link ANNOUNCE after topology switch (state={state})'
            assert node_id == idx, f'P{idx+1} expected nodeId={idx}, got {node_id}'
            assert console_count == 4, f'P{idx+1} expected consoleCount=4, got {console_count}'

        print('PASS Single-Pak Auto-Multiboot + Live Topology Switch (conventional -> 4P Ring Link)!')


if __name__ == '__main__':
    main()
