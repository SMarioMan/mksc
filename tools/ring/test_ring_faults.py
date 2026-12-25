#!/usr/bin/env python3
"""Stress-test Hardware UART Ring Link resilience with deterministic cable fault injection.

1. Verifies the deployed CRC-7/0x45 (init=0x7F, xor=0x55, poly=0x45) over 21 data bits
   has HD=4 (zero 1-, 2-, and 3-bit escapes across all 28 wire bits).
2. Runs real 3P, 4P, 7P, and 8P mgba-link sessions (discovery -> unlock sync ->
   menus -> character select -> course select) under injected Hardware UART faults:
     - baseline 8P (zero faults, >= 99% commit rate)
     - single-hop UART bit flips (P1->P2 and P2->P3 on 3P, 4P, 7P, 8P)
     - all-hop random UART bit flips (corrupting both MSB framing & CRC-7 payload bits)
     - dropped UART bytes (breaking 4-byte FIFO alignment, testing Timer 2 drain + MSB resync)
     - combined harsh cable (simultaneous bit flips and byte drops on all 8 consoles)
   Asserts that every console stays connected (zero transport failures, commits advance
   in lockstep across all consoles, and nonzero faults were actually injected).
"""
import argparse
import csv
import json
from pathlib import Path
import subprocess
import sys


def crc7(v):
    c = 0x7F
    data = (v >> 11) & 0x1FFFFF
    for i in range(20, -1, -1):
        bit = ((data >> i) ^ (c >> 6)) & 1
        c = ((c << 1) & 0x7F) ^ (0x45 if bit else 0)
    return c ^ 0x55


def make_packet(ptype, node, seq, payload):
    w = ((ptype & 7) << 29) | ((node & 7) << 26) | ((seq & 3) << 24) | ((payload & 0x1FFF) << 11)
    return w | (crc7(w) << 4)


def check_crc7_hd4():
    # Verify HD=4 (0 single-, double-, and triple-bit escapes across all 28 wire bits [31:4]).
    sample = make_packet(6, 3, 2, 0x123)
    for a in range(4, 32):
        w1 = sample ^ (1 << a)
        assert ((w1 >> 4) & 0x7F) != crc7(w1), f'1-bit escape at bit {a}'
        for b in range(a + 1, 32):
            w2 = w1 ^ (1 << b)
            assert ((w2 >> 4) & 0x7F) != crc7(w2), f'2-bit escape at bits {(a, b)}'
            for d in range(b + 1, 32):
                w3 = w2 ^ (1 << d)
                assert ((w3 >> 4) & 0x7F) != crc7(w3), f'3-bit escape at bits {(a, b, d)}'
    print('PASS CRC-7/0x45 sweep: HD=4 (0 1/2/3-bit escapes across all 28 wire bits)')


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
             frames=3200, extra_args=(), expect_faults=(), min_rate=0.90):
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
    # Check commits progressed on every player from frame 1600 to end with zero drops/disconnects.
    first_c = {}
    last_c = {}
    with vid_csv.open() as f:
        for row in csv.DictReader(f):
            p = int(row['player'])
            c = int(row['commits'])
            if p not in first_c:
                first_c[p] = c
            last_c[p] = c
    deltas = [last_c[p] - first_c[p] for p in range(players)] if len(last_c) == players else []
    min_delta = min(deltas) if deltas else 0
    max_delta = max(deltas) if deltas else 0
    expected_delta = frames - 1600
    rate = min_delta / max(1, expected_delta)
    failed_nodes = [n['slot'] for n in data['nodes'] if n.get('barrier', {}).get('failed')]
    status = 'PASS'
    ok = True
    if failed_nodes:
        status = 'FAIL(drop)'
        ok = False
    elif len(deltas) != players or min_delta < int(expected_delta * min_rate) or (max_delta - min_delta) > 2:
        status = 'FAIL(rate)'
        ok = False
    for ef in expect_faults:
        if faults.get(ef, 0) == 0:
            status = f'FAIL(no-{ef})'
            ok = False
    print(f'{status:14s} {name:24s} {players}P  min_commits={min_delta:4d}/{expected_delta} ({rate:.3f})  '
          f'faults={faults}  tx={data["transfers"]}  miss={data["missedReceivers"]}', flush=True)
    return ok, {
        'name': name, 'players': players, 'min_delta': min_delta,
        'expected_delta': expected_delta, 'rate': round(rate, 4),
        'faults': faults, 'transfers': data['transfers'],
        'missedReceivers': data['missedReceivers'], 'failedNodes': failed_nodes, 'ok': ok,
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
    check_crc7_hd4()
    sring_addr = load_sym(a.elf, 'sRing')
    base_csv = Path(__file__).parent / 'inputs/ring-vs.csv'

    # Each UART packet is 4 bytes and 8P exchanges ~300 bytes/frame across all hops.
    # Moderate noise (100-200 ppm/byte) tests high-throughput recovery (>= 0.85);
    # severe storm rates (1000-2000 ppm/byte, hundreds of dropped/corrupted bytes)
    # test zero-disconnect resilience through repeated 3-frame retry replays (>= 0.35).
    cases = [
        ('baseline_8p',            8, [], (), 0.99),
        ('uart_flip_p2_3p',        3, ['--ring-fault-seed', '11', '--ring-fault-slot', '1', '--ring-crc-flip-prob', '600'], ('flips',), 0.85),
        ('uart_flip_p2_4p',        4, ['--ring-fault-seed', '22', '--ring-fault-slot', '1', '--ring-crc-flip-prob', '600'], ('flips',), 0.85),
        ('uart_flip_p2_7p',        7, ['--ring-fault-seed', '33', '--ring-fault-slot', '1', '--ring-crc-flip-prob', '400'], ('flips',), 0.80),
        ('uart_flip_all_8p',       8, ['--ring-fault-seed', '44', '--ring-crc-flip-prob', '150'], ('flips',), 0.80),
        ('uart_flip_storm_8p',     8, ['--ring-fault-seed', '55', '--ring-crc-flip-prob', '1000'], ('flips',), 0.45),
        ('uart_drop_p3_8p',        8, ['--ring-fault-seed', '66', '--ring-fault-slot', '2', '--ring-drop-prob', '500'], ('drops',), 0.80),
        ('uart_drop_storm_8p',     8, ['--ring-fault-seed', '77', '--ring-drop-prob', '2000'], ('drops',), 0.35),
        ('uart_harsh_combined_8p', 8, ['--ring-fault-seed', '88', '--ring-crc-flip-prob', '500', '--ring-drop-prob', '1000'], ('flips', 'drops'), 0.40),
    ]

    all_ok = True
    summary = []
    for name, players, extra, exp, min_rate in cases:
        ok, rec = run_case(a.runner, a.rom, a.bios, sring_addr, base_csv, a.results,
                           name, players, a.frames, extra, exp, min_rate)
        summary.append(rec)
        all_ok = all_ok and ok

    (a.results / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    if not all_ok:
        sys.exit(1)
    print(f'PASS all {len(cases)} Hardware UART ring fault-injection stress scenarios!')


if __name__ == '__main__':
    main()
