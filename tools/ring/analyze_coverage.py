#!/usr/bin/env python3
"""Formal instruction- & function-level code coverage analyzer for MKSC Definitive Edition.

Reads the 530 KiB PC-execution bitmap written by mgba-link (via MKSC_COVERAGE_FILE)
and maps every executed ROM / IWRAM / EWRAM instruction back to mod object files
and functions (including static functions) using mksc-ring.elf and mksc-ring.map.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import subprocess

COV_ROM_BYTES = 8 * 1024 * 1024 // 16
COV_IWRAM_BYTES = 32 * 1024 // 16
COV_EWRAM_BYTES = 256 * 1024 // 16
COV_TOTAL_BYTES = COV_ROM_BYTES + COV_IWRAM_BYTES + COV_EWRAM_BYTES

MOD_OBJECTS = {
    'src/ringLink.o',
    'src/ringOptions.o',
    'src/ringSettings.o',
    'src/ringSave.o',
    'src/ringGhostArchive.o',
    'src/ringGhostWorld.o',
    'src/ringTimeTrial.o',
    'src/ringSinglePak.o',
    'src/ringMirror.o',
    'src/ringBattleAi.o',
    'src/ringAutoDrive.o',
    'src/ringRumble.o',
    'src/ringColor.o',
    'src/ringIdentity.O3.o',
    'src/ringMap.O3.o',
    'src/ringProjection.O3.o',
    'src/ringSoundControl.O3.o',
    'src/ringTarget.O3.o',
    'src/ringSessionState.o',
    'src/battleBalloons.o',
    'src/flashStorage.o',
}

STOCK_APPENDIX_OBJECTS = {
    'src/save.o',
}

ALL_TRACKED_OBJECTS = MOD_OBJECTS | STOCK_APPENDIX_OBJECTS


def is_pc_hit(bitmap: bytes, pc: int) -> bool:
    if (pc & 0xFF800000) == 0x08000000:
        idx = (pc & 0x007FFFFE) >> 1
        return bool(bitmap[idx >> 3] & (1 << (idx & 7)))
    if (pc & 0xFFFF8000) == 0x03000000:
        idx = (pc & 0x00007FFE) >> 1
        return bool(bitmap[COV_ROM_BYTES + (idx >> 3)] & (1 << (idx & 7)))
    if (pc & 0xFFFC0000) == 0x02000000:
        idx = (pc & 0x0003FFFE) >> 1
        return bool(bitmap[COV_ROM_BYTES + COV_IWRAM_BYTES + (idx >> 3)] & (1 << (idx & 7)))
    return False


def parse_map_ranges(map_path: Path) -> list[tuple[int, int, str]]:
    """Extract (start_addr, end_addr, obj_name) for all text/iwram sections of tracked objects."""
    ranges = []
    pat = re.compile(
        r'^\s*(?:\.text\S*|\.ring_irq\S*|iwram_code\S*)?\s+'
        r'0x0*([0-9a-fA-F]+)\s+0x([0-9a-fA-F]+)\s+(src/\S+\.o)\s*$'
    )
    for line in map_path.read_text(errors='replace').splitlines():
        m = pat.match(line)
        if not m:
            continue
        addr = int(m.group(1), 16)
        size = int(m.group(2), 16)
        obj = m.group(3)
        if obj in ALL_TRACKED_OBJECTS and size > 0:
            if (addr & 0xFF000000) in (0x08000000, 0x03000000):
                ranges.append((addr, addr + size, obj))
    ranges.sort()
    return ranges


def find_obj(ranges: list[tuple[int, int, str]], addr: int) -> str | None:
    lo, hi = 0, len(ranges) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        s, e, obj = ranges[mid]
        if addr < s:
            hi = mid - 1
        elif addr >= e:
            lo = mid + 1
        else:
            return obj
    return None


def analyze(elf_path: Path, map_path: Path, cov_path: Path, out_json: Path | None):
    bitmap = cov_path.read_bytes()
    assert len(bitmap) == COV_TOTAL_BYTES, f'Bad coverage bitmap size: {len(bitmap)}'
    ranges = parse_map_ranges(map_path)

    out = subprocess.check_output(['arm-none-eabi-objdump', '-d', str(elf_path)], text=True)

    fn_hdr_re = re.compile(r'^([0-9a-fA-F]+)\s+<([^>]+)>:\s*$')
    ins_re = re.compile(r'^\s*([0-9a-fA-F]+):\s+[0-9a-fA-F]+\s+(?:[0-9a-fA-F]+\s+)?(\S+)')

    cur_fn = None
    cur_obj = None
    fn_stats = {}  # (obj, fn) -> {'addr': int, 'total': int, 'hit': int}
    file_stats = defaultdict(lambda: {'total_ins': 0, 'hit_ins': 0, 'total_fns': 0, 'hit_fns': 0})

    for line in out.splitlines():
        m = fn_hdr_re.match(line)
        if m:
            addr = int(m.group(1), 16)
            name = m.group(2)
            obj = find_obj(ranges, addr)
            if obj and not name.startswith('CSWTCH.'):
                cur_fn = name
                cur_obj = obj
                fn_stats[(obj, name)] = {'addr': addr, 'total': 0, 'hit': 0}
            else:
                cur_fn = None
                cur_obj = None
            continue

        if not cur_fn:
            continue
        im = ins_re.match(line)
        if not im:
            continue
        pc = int(im.group(1), 16)
        mnem = im.group(2)
        if mnem.startswith('.') or mnem in ('nop',):
            continue
        st = fn_stats[(cur_obj, cur_fn)]
        st['total'] += 1
        if is_pc_hit(bitmap, pc):
            st['hit'] += 1

    for (obj, fn), st in fn_stats.items():
        if st['total'] == 0:
            continue
        fs = file_stats[obj]
        fs['total_ins'] += st['total']
        fs['hit_ins'] += st['hit']
        fs['total_fns'] += 1
        if st['hit'] > 0:
            fs['hit_fns'] += 1

    mod_files = {o: v for o, v in file_stats.items() if o in MOD_OBJECTS}
    appendix_files = {o: v for o, v in file_stats.items() if o in STOCK_APPENDIX_OBJECTS}

    total_ins = sum(v['total_ins'] for v in mod_files.values())
    hit_ins = sum(v['hit_ins'] for v in mod_files.values())
    total_fns = sum(v['total_fns'] for v in mod_files.values())
    hit_fns = sum(v['hit_fns'] for v in mod_files.values())

    print(f'\n=== MKSC Definitive Edition Pure Mod Code Coverage Summary ===')
    print(f'Pure Mod Instructions: {hit_ins}/{total_ins} ({100.0 * hit_ins / max(1, total_ins):.1f}%)')
    print(f'Pure Mod Functions:    {hit_fns}/{total_fns} ({100.0 * hit_fns / max(1, total_fns):.1f}%)\n')
    print(f'{"File":28s} {"Funcs":>10s} {"Func%":>7s} {"Instrs":>12s} {"Ins%":>7s}')
    print('-' * 70)
    for obj in sorted(mod_files.keys(), key=lambda o: mod_files[o]['hit_ins'] / max(1, mod_files[o]['total_ins'])):
        fs = mod_files[obj]
        fp = 100.0 * fs['hit_fns'] / max(1, fs['total_fns'])
        ip = 100.0 * fs['hit_ins'] / max(1, fs['total_ins'])
        print(f'{obj:28s} {fs["hit_fns"]:4d}/{fs["total_fns"]:<5d} {fp:6.1f}% {fs["hit_ins"]:5d}/{fs["total_ins"]:<6d} {ip:6.1f}%')

    if appendix_files:
        print('\n--- Appendix: Stock-Derived / Mixed Objects (excluded from pure mod total) ---')
        for obj in sorted(appendix_files.keys()):
            fs = appendix_files[obj]
            fp = 100.0 * fs['hit_fns'] / max(1, fs['total_fns'])
            ip = 100.0 * fs['hit_ins'] / max(1, fs['total_ins'])
            print(f'{obj:28s} {fs["hit_fns"]:4d}/{fs["total_fns"]:<5d} {fp:6.1f}% {fs["hit_ins"]:5d}/{fs["total_ins"]:<6d} {ip:6.1f}%')

    uncovered_fns = [
        (obj, fn, st) for (obj, fn), st in sorted(fn_stats.items())
        if obj in MOD_OBJECTS and st['total'] > 0 and st['hit'] == 0
    ]
    partial_fns = [
        (obj, fn, st) for (obj, fn), st in sorted(fn_stats.items())
        if obj in MOD_OBJECTS and st['total'] >= 15 and 0 < st['hit'] and (st['hit'] / st['total']) < 0.60
    ]

    print(f'\n=== Uncovered Pure Mod Functions (0% executed, count={len(uncovered_fns)}) ===')
    for obj, fn, st in sorted(uncovered_fns, key=lambda x: (-x[2]['total'], x[0], x[1])):
        print(f'  {obj:26s} {fn:42s} ({st["total"]:4d} ins @ {hex(st["addr"])})')

    print(f'\n=== Low-Coverage Pure Mod Functions (<60%, >=15 ins, count={len(partial_fns)}) ===')
    for obj, fn, st in sorted(partial_fns, key=lambda x: (x[2]['hit'] / x[2]['total'], -x[2]['total']))[:40]:
        pct = 100.0 * st['hit'] / st['total']
        print(f'  {obj:26s} {fn:42s} {st["hit"]:4d}/{st["total"]:<4d} ({pct:4.1f}%)')

    if out_json:
        out_json.write_text(json.dumps({
            'overall': {'hit_ins': hit_ins, 'total_ins': total_ins, 'hit_fns': hit_fns, 'total_fns': total_fns},
            'files': dict(mod_files),
            'appendix': dict(appendix_files),
            'uncovered_fns': [
                {'file': o, 'func': f, 'ins': s['total'], 'addr': hex(s['addr'])}
                for o, f, s in uncovered_fns
            ],
            'partial_fns': [
                {'file': o, 'func': f, 'hit': s['hit'], 'total': s['total'], 'pct': round(100.0 * s['hit'] / s['total'], 1)}
                for o, f, s in partial_fns
            ],
        }, indent=2))


def main():
    root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--elf', type=Path, default=root / 'mksc-ring.elf')
    p.add_argument('--map', type=Path, default=root / 'mksc-ring.map')
    p.add_argument('--cov', type=Path, required=True)
    p.add_argument('--json', type=Path, default=None)
    a = p.parse_args()
    analyze(a.elf, a.map, a.cov, a.json)


if __name__ == '__main__':
    main()
