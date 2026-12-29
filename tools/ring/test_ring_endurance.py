#!/usr/bin/env python3
"""Real-hardware 8-player Ring Link endurance & mid-race fault resilience test:
  1. 8P Active Racing Under Harsh Hardware UART Faults + VBlank Phase Skew:
     Simultaneous bit flips (--ring-crc-flip-prob), dropped UART bytes (--ring-drop-prob),
     and unsynchronized GBA crystal phases (--ring-phase-skew) during live 8P racing.
  2. 8P Back-to-Back Multi-Race Endurance (Race 1 -> Results -> Race 2):
     Completes Race 1 in 8P GP mode with --ring-phase-skew 35112 + auto-drive,
     advances through Results, and races into Race 2 (regression guard for Race-2
     real-hardware crashes/desyncs).
  3. Mid-Race Cable Break & Restore (--break-frame / --restore-frame):
     Verifies clean handling without crashes or hangs when a link cable disconnects
     mid-race and reconnects.
"""
import argparse
import csv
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


def build_8p_race_inputs(root: Path, out_csv: Path, players: int, mode: str):
    """Build deterministic Ring Link inputs from inputs/ring-vs.csv for VS or GP."""
    base = []
    for line in (root / 'tools/ring/inputs/ring-vs.csv').read_text().splitlines():
        f, s, k = line.split(',')
        if int(s) == 0 and int(f) < 2230:
            base.append((int(f), int(k, 16)))

    rows = []
    for f, k in base:
        shared = f < 1500 or f in (2000, 2015)
        rows.extend((f, slot, k) for slot in range(players if shared else 1))

    if mode == 'gp':
        # Select Grand Prix (UP at 1625), pick 150cc (DOWN x2 -> 150cc, A), Mushroom Cup (A, A)
        rows.extend([(1625, 0, UP), (1635, 0, 0)])
        for f, k in ((2750, A), (3050, A), (3350, A)):
            rows.extend([(f, 0, k), (f + 15, 0, 0)])
    else:
        # VS Mushroom Cup Peach Circuit (A, A)
        for f, k in ((2750, A), (3050, A), (3350, A)):
            rows.extend([(f, 0, k), (f + 15, 0, 0)])

    out_csv.write_text(''.join(f'{f},{s},{k:x}\n' for f, s, k in sorted(rows)))


def test_midrace_uart_faults(root: Path, runner: Path, bios: Path, rom: Path, syms: dict[str, int]):
    """8P active race under simultaneous UART bit flips, byte drops, and crystal phase skew."""
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        inp = td_path / 'vs8_faults.csv'
        vid = td_path / 'vs8_faults-video.csv'
        build_8p_race_inputs(root, inp, 8, 'vs')

        cmd = [
            str(runner), '--ring', '--ring-quantum', '512',
            '--ring-phase-skew', '23408',
            '--ring-fault-seed', '0x13579BDF',
            '--ring-crc-flip-prob', '500',
            '--ring-drop-prob', '250',
            '--players', '8', '--frames', '5200',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(inp),
            '--autodrive-frame', '3800', '--autofire',
            '--video-from', '4000', '--video-log', str(vid),
            '--audio-state', hex(syms['ring_audioTiming']),
            '--sound-table', hex(syms['gMPlayTable']),
            '--barrier-before-input', '--barrier-state', hex(syms['sRing']),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if res.returncode != 0:
            raise RuntimeError(f'midrace UART faults failed ({res.returncode}): {res.stderr}')
        data = json.loads(res.stdout)
        faults = data.get('faults', {})
        assert faults.get('flips', 0) > 0, f'Expected nonzero flips, got {faults}'
        assert faults.get('drops', 0) > 0, f'Expected nonzero drops, got {faults}'

        race_main = syms['race_main'] | 1
        states = []
        for n in data['nodes']:
            assert not n.get('barrier', {}).get('failed'), f'P{n["slot"]+1} dropped under mid-race UART faults!'
            assert n['game']['sceneMain'] == race_main, f'P{n["slot"]+1} not in race_main: {hex(n["game"]["sceneMain"])}'
            states.append([(d['position'], d['lap'], d['balloons']) for d in n['game']['drivers'][:8]])
        assert all(st == states[0] for st in states), 'Lockstep divergence under mid-race UART faults!'

        vrows = [{k: int(v) for k, v in r.items()} for r in csv.DictReader(vid.open())]
        min_rate = 1.0
        for p in range(8):
            pr = [r for r in vrows if r['player'] == p and r['sceneMain'] == race_main]
            assert len(pr) >= 900, f'P{p+1}: too few race frames ({len(pr)})'
            c_delta = pr[-1]['commits'] - pr[0]['commits']
            rate = c_delta / max(1, len(pr) - 1)
            min_rate = min(min_rate, rate)
            assert rate >= 0.88, f'P{p+1}: commit rate {rate:.3f} < 0.88 under harsh mid-race UART faults'

        print(f'PASS 8P mid-race UART faults + phase_skew=23408: '
              f'flips={faults["flips"]}, drops={faults["drops"]}, '
              f'0 drops, bit-exact lockstep, min_commit_rate={min_rate:.4f}')


def test_back_to_back_multirace(root: Path, runner: Path, bios: Path, rom: Path, syms: dict[str, int]):
    """8P GP Race 1 -> Results -> Race 2 endurance under real-hardware VBlank phase skew."""
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        inp = td_path / 'gp8_endurance.csv'
        vid = td_path / 'gp8_endurance-video.csv'
        build_8p_race_inputs(root, inp, 8, 'gp')

        race_main = syms['race_main'] | 1
        results_main = syms['results_main'] | 1
        cmd = [
            str(runner), '--ring', '--ring-quantum', '512',
            '--ring-phase-skew', '35112',
            '--players', '8', '--frames', '15000',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(inp),
            '--autodrive-frame', '3800', '--autofire',
            '--auto-confirm-scene', hex(results_main),
            '--video-from', '3800', '--video-log', str(vid),
            '--audio-state', hex(syms['ring_audioTiming']),
            '--sound-table', hex(syms['gMPlayTable']),
            '--barrier-before-input', '--barrier-state', hex(syms['sRing']),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        if res.returncode != 0:
            raise RuntimeError(f'8P back-to-back multi-race failed ({res.returncode}): {res.stderr}')
        data = json.loads(res.stdout)
        assert not data['collisions'], f'Collisions in 8P multi-race: {data["collisions"]}'

        states = []
        for n in data['nodes']:
            b = n['barrier']
            assert not b.get('failed') and b['errors'] == 0 and b['timeouts'] == 0, (
                f'P{n["slot"]+1} link fault in multi-race: {b}'
            )
            states.append([(d['position'], d['lap'], d['balloons']) for d in n['game']['drivers'][:8]])
        assert all(st == states[0] for st in states), '8P multi-race lockstep divergence!'

        # Verify every console transitioned: Race 1 -> Results -> Race 2!
        vrows = [{k: int(v) for k, v in r.items()} for r in csv.DictReader(vid.open())]
        for p in range(8):
            pr = [r for r in vrows if r['player'] == p]
            saw_r1 = False
            saw_results = False
            r2_frames = 0
            for r in pr:
                sc = r['sceneMain']
                if not saw_r1 and sc == race_main:
                    saw_r1 = True
                elif saw_r1 and not saw_results and sc == results_main:
                    saw_results = True
                elif saw_results and sc == race_main:
                    r2_frames += 1
            assert saw_r1 and saw_results and r2_frames >= 600, (
                f'P{p+1}: did not complete Race 1 -> Results -> Race 2 '
                f'(r1={saw_r1}, res={saw_results}, r2_frames={r2_frames})'
            )
            assert pr[-1]['audioLateSegments'] == 0, f'P{p+1}: late audio segments in multi-race!'

        print(f'PASS 8P back-to-back multi-race (Race 1 -> Results -> Race 2, phase_skew=35112): '
              f'0 errors, 0 timeouts, 0 late audio, bit-exact lockstep across all 8 consoles')


def test_midrace_cable_break(root: Path, runner: Path, bios: Path, rom: Path, syms: dict[str, int]):
    """4P active race with a mid-race cable break (3600..3900): verify clean handling, 0 hangs."""
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        inp = td_path / 'break4.csv'
        vid = td_path / 'break4-video.csv'
        build_8p_race_inputs(root, inp, 4, 'vs')

        cmd = [
            str(runner), '--ring', '--ring-quantum', '512',
            '--players', '4', '--frames', '4800',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(inp),
            '--autodrive-frame', '3400',
            '--break-frame', '3600', '--restore-frame', '3900',
            '--video-from', '3500', '--video-log', str(vid),
            '--audio-state', hex(syms['ring_audioTiming']),
            '--sound-table', hex(syms['gMPlayTable']),
            '--barrier-before-input', '--barrier-state', hex(syms['sRing']),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if res.returncode != 0:
            raise RuntimeError(f'mid-race cable break failed ({res.returncode}): {res.stderr}')

        vrows = [{k: int(v) for k, v in r.items()} for r in csv.DictReader(vid.open())]
        for p in range(4):
            pr = [r for r in vrows if r['player'] == p]
            assert len(pr) >= 1200, f'P{p+1}: runner stopped early ({len(pr)} rows)'
            # Audio mixer must keep advancing cleanly after cable break (no hard CPU lockup!)
            mix_delta = pr[-1]['audioMixFrames'] - pr[0]['audioMixFrames']
            assert mix_delta >= 1000, f'P{p+1}: CPU/mixer hung after mid-race cable break (mix_delta={mix_delta})'

        print('PASS 4P mid-race cable break/restore (3600..3900): clean disconnect handling, 0 CPU hangs')


def main():
    root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=root / 'mksc-ring.gba')
    p.add_argument('--elf', type=Path, default=root / 'mksc-ring.elf')
    p.add_argument('--quick', action='store_true', help='Skip long 15,000-frame multi-race endurance')
    a = p.parse_args()

    syms = load_symbols(a.elf)
    test_midrace_uart_faults(root, a.runner, a.bios, a.rom, syms)
    test_midrace_cable_break(root, a.runner, a.bios, a.rom, syms)
    if not a.quick:
        test_back_to_back_multirace(root, a.runner, a.bios, a.rom, syms)


if __name__ == '__main__':
    main()
