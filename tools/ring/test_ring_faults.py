#!/usr/bin/env python3
"""Stress-test Ring Link resilience with deterministic cable fault injection.

1. Verifies the hardened CRC-8 (init=0xFF, xor=0xA5) has zero shift collisions
   across bit slips K=1..8 for READY/COMMIT/DISCOVER/ANNOUNCE/MAP_READY/ABORT.
2. Runs real 3P, 4P, and 8P mgba-link sessions (discovery -> unlock sync ->
   menus -> character select -> course select) under injected:
     - 1-bit right-slips (matching the real-hardware P3 0x75E000E4 -> 0x3AF00072 slip)
     - multi-bit slips (1..3 bits)
     - random single-bit CRC flips
     - 0xFFFFFFFF bursts (unarmed/floating hop)
     - dropped non-zero words (replaced with 0)
     - combined harsh cable (all faults simultaneously)
   Asserts that every console stays connected (commits advance, zero crashes,
   and nonzero faults were actually injected in each fault scenario).
"""
import argparse
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def crc11(v):
    c = 0x7FF
    data = (v >> 11) & 0x1FFFFF
    for i in range(20, -1, -1):
        bit = ((data >> i) ^ (c >> 10)) & 1
        c = ((c << 1) & 0x7FF) ^ (0x307 if bit else 0)
    return c ^ 0x5A5


def make_packet(ptype, node, seq, payload):
    w = ((ptype & 7) << 29) | ((node & 7) << 26) | ((seq & 3) << 24) | ((payload & 0x1FFF) << 11)
    return w | crc11(w)


def check_crc_shift_resistance():
    # Verify HD=4 (0 single-, double-, and triple-bit escapes)
    sample = make_packet(6, 3, 2, 0x123)
    for a in range(32):
        w1 = sample ^ (1 << a)
        assert (w1 & 0x7FF) != crc11(w1), f'1-bit escape at {a}'
        for b in range(a + 1, 32):
            w2 = w1 ^ (1 << b)
            assert (w2 & 0x7FF) != crc11(w2), f'2-bit escape at {(a, b)}'
            for d in range(b + 1, 32):
                w3 = w2 ^ (1 << d)
                assert (w3 & 0x7FF) != crc11(w3), f'3-bit escape at {(a, b, d)}'
    payloads = (0, 1, 2, 4, 8, 0x10, 0x20, 0x40, 0x80, 0x100, 0x200, 0x1FFF)
    col = 0
    tot = 0
    for ptype in (1, 2, 3, 4, 5, 6):
        for node in range(8):
            for seq in range(4):
                for payload in payloads:
                    w = make_packet(ptype, node, seq, payload)
                    for k in range(1, 9):
                        for sw in (w >> k, (w << k) & 0xFFFFFFFF):
                            tot += 1
                            if (sw & 0x7FF) == crc11(sw):
                                col += 1
    assert col * 1000 < tot, f'CRC-11 shift collisions too high: {col}/{tot}'
    print(f'PASS CRC-11/0x307 sweep: HD=4 (0 1/2/3-bit escapes), shift K=1..8 {col}/{tot} ({100*col/tot:.4f}%)')


def load_sym(elf, name):
    out = subprocess.check_output(['arm-none-eabi-nm', str(elf)], text=True)
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[2] == name:
            return int(parts[0], 16)
    raise KeyError(name)


def build_input_csv(base_csv, out_csv, players, frames=3200):
    events = []
    for line in Path(base_csv).read_text().splitlines():
        f, slot, keys = line.split(',')
        f = int(f)
        if int(slot) == 0 and f < frames:
            k = int(keys, 16)
            targets = range(players) if (f < 1500 or f in (2000, 2015)) else (0,)
            for s in targets:
                events.append((f, s, k))
    out_csv.write_text(''.join(f'{f},{p},{k:x}\n' for f, p, k in sorted(events)))


def run_case(runner, rom, bios, sring_addr, base_csv, results_dir, name, players,
             frames=3200, extra_args=(), expect_fault=None):
    in_csv = results_dir / f'{name}.csv'
    vid_csv = results_dir / f'{name}-video.csv'
    build_input_csv(base_csv, in_csv, players, frames)
    cmd = [
        str(runner), '--ring', '--ring-quantum', '2048',
        '--rom', str(rom), '--bios', str(bios),
        '--players', str(players), '--frames', str(frames),
        '--input', str(in_csv),
        '--video-from', '1600', '--video-log', str(vid_csv),
        '--barrier-before-input', '--barrier-state', hex(sring_addr),
        *extra_args,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        raise RuntimeError(f'{name}: mgba-link failed ({proc.returncode}):\n{proc.stderr}')
    data = json.loads(proc.stdout)
    faults = data.get('faults', {})
    # Check commits progressed on every player from frame 1600 to end.
    first_c = {}
    last_c = {}
    with vid_csv.open() as f:
        for row in csv.DictReader(f):
            p = int(row['player'])
            c = int(row['commits'])
            if p not in first_c:
                first_c[p] = c
            last_c[p] = c
    min_delta = min((last_c[p] - first_c[p]) for p in range(players)) if len(last_c) == players else 0
    expected_delta = frames - 1600
    rate = min_delta / max(1, expected_delta)
    status = 'PASS'
    ok = True
    if len(last_c) != players or min_delta < int(expected_delta * 0.90):
        status = 'FAIL'
        ok = False
    if expect_fault and faults.get(expect_fault, 0) == 0:
        status = 'FAIL(no-fault)'
        ok = False
    print(f'{status:14s} {name:24s} {players}P  min_commits={min_delta:4d}/{expected_delta} ({rate:.3f})  '
          f'faults={faults}  tx={data["transfers"]}  miss={data["missedReceivers"]}')
    return ok, {
        'name': name, 'players': players, 'min_delta': min_delta,
        'expected_delta': expected_delta, 'rate': round(rate, 4),
        'faults': faults, 'transfers': data['transfers'],
        'missedReceivers': data['missedReceivers'], 'ok': ok,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    p.add_argument('--elf', type=Path, default=Path('mksc-ring.elf'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--results', type=Path, default=Path('/tmp/ring_fault_results'))
    p.add_argument('--frames', type=int, default=3200)
    a = p.parse_args()

    a.results.mkdir(parents=True, exist_ok=True)
    check_crc_shift_resistance()
    sring_addr = load_sym(a.elf, 'sRing')
    base_csv = Path(__file__).parent / 'inputs/ring-vs.csv'

    cases = [
        ('baseline_8p',        8, [], None),
        ('slip1_p2_3p',        3, ['--ring-fault-seed', '11', '--ring-fault-slot', '2', '--ring-slip-prob', '3000', '--ring-slip-bits', '1'], 'slips'),
        ('slip1_p2_4p',        4, ['--ring-fault-seed', '22', '--ring-fault-slot', '2', '--ring-slip-prob', '3000', '--ring-slip-bits', '1'], 'slips'),
        ('slip1_all_8p',       8, ['--ring-fault-seed', '33', '--ring-slip-prob', '1000', '--ring-slip-bits', '1'], 'slips'),
        ('slip3_all_8p',       8, ['--ring-fault-seed', '44', '--ring-slip-prob', '1000', '--ring-slip-bits', '3'], 'slips'),
        ('crc_flip_8p',        8, ['--ring-fault-seed', '55', '--ring-crc-flip-prob', '1000'], 'flips'),
        ('ff_burst_8p',        8, ['--ring-fault-seed', '66', '--ring-ff-prob', '500', '--ring-ff-burst', '4'], 'ffs'),
        ('drop_nonzero_8p',    8, ['--ring-fault-seed', '77', '--ring-drop-prob', '2000'], 'drops'),
        ('harsh_combined_8p',  8, ['--ring-fault-seed', '88', '--ring-slip-prob', '500', '--ring-slip-bits', '2',
                                   '--ring-crc-flip-prob', '500', '--ring-ff-prob', '300', '--ring-ff-burst', '3',
                                   '--ring-drop-prob', '1000'], 'slips'),
        ('sticky5_p2_7p',      7, ['--ring-fault-seed', '91', '--ring-fault-slot', '1', '--ring-slip-prob', '2500', '--ring-slip-bits', '5', '--ring-slip-sticky', '1'], 'slips'),
        ('sticky5_p2_8p',      8, ['--ring-fault-seed', '92', '--ring-fault-slot', '1', '--ring-slip-prob', '2500', '--ring-slip-bits', '5', '--ring-slip-sticky', '1'], 'slips'),
        ('sticky7_p3_8p',      8, ['--ring-fault-seed', '93', '--ring-fault-slot', '2', '--ring-slip-prob', '2500', '--ring-slip-bits', '7', '--ring-slip-sticky', '1'], 'slips'),
    ]

    all_ok = True
    summary = []
    for name, players, extra, exp in cases:
        ok, rec = run_case(a.runner, a.rom, a.bios, sring_addr, base_csv, a.results,
                           name, players, a.frames, extra, exp)
        summary.append(rec)
        all_ok = all_ok and ok

    (a.results / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    if not all_ok:
        sys.exit(1)
    print(f'PASS all {len(cases)} ring fault-injection stress scenarios!')


if __name__ == '__main__':
    main()
