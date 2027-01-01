#!/usr/bin/env python3
"""Full 48-course performance & hwAudit sweep at 8P and 16P Ring Link.

Tests all 48 courses (4 GBA Battle + 4 SNES Retro Battle + 20 GBA Super +
20 SNES Retro) with max-stress Definitive Edition settings (21 kHz stereo audio,
N64 voices, colored balloons/markers, Cart Rumble, autofire, autodrive, and
real-hardware VBlank phase skew) using --no-video for fast cycle-exact auditing.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/ring'))
import saveopts

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))

ALL_48_COURSES = (
    [f'battle-{i}' for i in range(4)]
    + [f'retro-battle-{i}' for i in range(4)]
    + [f'super-{i}' for i in range(20)]
    + [f'retro-{i}' for i in range(20)]
)


def load_symbols(elf_path: Path) -> dict[str, int]:
    out = subprocess.check_output(['arm-none-eabi-nm', '-n', str(elf_path)], text=True)
    syms = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def load_base_rows() -> list[tuple[int, int]]:
    base = []
    for line in (ROOT / 'tools/ring/inputs/ring-vs.csv').read_text().splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        f, s, k = line.split(',')
        if int(s) == 0 and int(f) < 2230:
            base.append((int(f), int(k, 16)))
    return base


def build_course_events(case: str, players: int, frames: int, base: list[tuple[int, int]]) -> list[tuple[int, int, int]]:
    kind, idx_s = case.rsplit('-', 1)
    idx = int(idx_s)
    battle = kind in ('battle', 'retro-battle')
    events: list[tuple[int, int, int]] = []
    for f, k in base:
        shared = f < 1500 or f in (2000, 2015)
        events.extend((f, slot, k) for slot in range(players if shared else 1))

    def key(f: int, k: int):
        events.extend([(f, 0, k), (f + 15, 0, 0)])

    if battle:
        key(1625, DOWN)
        for step in range(idx):
            key(2600 + step * 40, DOWN)
        if kind == 'retro-battle':
            key(2900, R)
        key(3300 if kind == 'retro-battle' else 3000, A)
        key(3700, A)
        key(3900, A)
        # Moving battle combat inputs on all 8 racers
        events.extend((4600, i, (A | RIGHT) if i == 0 else (A | LEFT)) for i in range(8))
        for fr in range(4750, frames, 120):
            for pl in range(8):
                held = (A | RIGHT) if pl == 0 else (A | LEFT)
                events.extend(((fr + pl * 7, pl, held | L), (fr + pl * 7 + 1, pl, held)))
    else:
        if kind == 'retro':
            key(2800, R)
        for step in range(idx // 4):
            key(3000 + step * 40, DOWN)
        key(3400, A)
        for step in range(idx % 4):
            key(3900 + step * 40, DOWN)
        key(4300, A)
        key(4600, A)
    return events


def run_course(case: str, players: int, skew: int, frames: int, runner: Path, bios: Path,
               rom: Path, sav: Path, syms: dict[str, int], base: list[tuple[int, int]],
               cache_dir: Path) -> dict:
    out_json = cache_dir / f'{case}_{players}p.json'
    if out_json.exists():
        return json.loads(out_json.read_text())

    kind, idx_s = case.rsplit('-', 1)
    battle = kind in ('battle', 'retro-battle')
    race_main = syms['race_main'] | 1
    video_from = 5200 if not battle else 4600

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        inp = td_path / 'in.csv'
        vid = td_path / 'vid.csv'
        events = build_course_events(case, players, frames, base)
        inp.write_text('\n'.join(f'{f},{s},{k:x}' for f, s, k in sorted(events)) + '\n')

        cmd = [
            str(runner), '--no-video', '--ring', '--ring-quantum', '1024',
            '--ring-phase-skew', str(skew),
            '--players', str(players), '--rom', str(rom), '--bios', str(bios),
            '--save-file', str(sav), '--input', str(inp), '--frames', str(frames),
            '--barrier-before-input', '--barrier-state', hex(syms['sRing']),
            '--timing-state', hex(syms['ring_frameTiming']),
            '--video-log', str(vid), '--video-from', str(video_from),
            '--no-gbp',
        ]
        if not battle:
            cmd += ['--autodrive-frame', '5000', '--autofire']

        t0 = time.time()
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        dt = round(time.time() - t0, 1)
        if res.returncode != 0:
            rec = {'case': case, 'players': players, 'ok': False, 'error': res.stderr[:400], 'sec': dt}
            out_json.write_text(json.dumps(rec))
            return rec

        data = json.loads(res.stdout)
        vrows = [{k: int(v) for k, v in r.items()} for r in csv.DictReader(vid.open())]

        min_rate = 1.0
        worst_p = 0
        max_drops = 0
        max_ex = max_rn = max_pb = max_mx = 0
        worst_stalls = []
        n_race_frames = 0
        for p in range(players):
            pr = [r for r in vrows if r['player'] == p and r['sceneMain'] == race_main]
            if len(pr) < 2:
                continue
            n_race_frames = max(n_race_frames, len(pr))
            sim_d = pr[-1]['simulationFrames'] - pr[0]['simulationFrames']
            rate = sim_d / max(1, len(pr) - 1)
            drops = 0
            stalls = []
            for a, b in zip(pr, pr[1:]):
                ex = b.get('exchangeCycles', 0)
                rn = b.get('renderCycles', 0)
                pb = b.get('publishCycles', 0)
                mx = b.get('mixCycles', 0)
                if ex > max_ex: max_ex = ex
                if rn > max_rn: max_rn = rn
                if pb > max_pb: max_pb = pb
                if mx > max_mx: max_mx = mx
                if b['simulationFrames'] == a['simulationFrames']:
                    drops += 1
                    if len(stalls) < 4:
                        stalls.append((b['frame'], ex, rn, pb, mx))
            if rate < min_rate:
                min_rate = rate
                worst_p = p
                worst_stalls = stalls
            if drops > max_drops:
                max_drops = drops

        max_ov = max(n['hwAudit']['uartRxOverrun'] for n in data['nodes'])
        swi_in_irq = max(n['hwAudit']['swiInIrq'] for n in data['nodes'])
        fatal_errata = sum(
            n['hwAudit']['nestedIrq'] + n['hwAudit']['ieWriteWhileIme']
            + n['hwAudit']['irqDuringRomDma']
            for n in data['nodes']
        )
        timeouts = sum(n['barrier']['timeouts'] for n in data['nodes'])
        late_audio = max(r.get('audioLateSegments', 0) for r in vrows) if vrows else 0

        rec = {
            'case': case,
            'players': players,
            'ok': (timeouts == 0 and fatal_errata == 0 and n_race_frames >= 200),
            'min_sim_rate': round(min_rate, 4),
            'worst_p': worst_p + 1,
            'drops': max_drops,
            'race_frames': n_race_frames,
            'max_ex': max_ex,
            'max_rn': max_rn,
            'max_pb': max_pb,
            'max_mx': max_mx,
            'max_uart_ov': max_ov,
            'swi_in_irq': swi_in_irq,
            'timeouts': timeouts,
            'fatal_errata': fatal_errata,
            'late_audio': late_audio,
            'stalls': worst_stalls,
            'sec': dt,
        }
        out_json.write_text(json.dumps(rec))
        return rec


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=ROOT / 'mksc-ring.gba')
    p.add_argument('--elf', type=Path, default=ROOT / 'mksc-ring.elf')
    p.add_argument('--players', type=int, choices=(8, 16), required=True)
    p.add_argument('--frames', type=int, default=5800)
    p.add_argument('--jobs', type=int, default=2)
    p.add_argument('--cache-dir', type=Path, default=Path('/tmp/mksc_perf_audit_48'))
    p.add_argument('--courses', nargs='*', default=None)
    a = p.parse_args()

    a.cache_dir.mkdir(parents=True, exist_ok=True)
    syms = load_symbols(a.elf)
    base = load_base_rows()
    courses = a.courses if a.courses else ALL_48_COURSES
    skew = 23408 if a.players == 8 else 17556

    sav = a.cache_dir / 'max_stress.sav'
    if not sav.exists():
        saveopts.build_options_save(
            a.runner, a.bios, a.rom, sav,
            unlock_all=True,
        )

    results = []
    t0 = time.time()
    print(f'Auditing {len(courses)} courses @ {a.players}P (skew={skew}, frames={a.frames}, jobs={a.jobs})...', flush=True)
    with ThreadPoolExecutor(max_workers=a.jobs) as ex:
        futs = {
            ex.submit(run_course, c, a.players, skew, a.frames, a.runner, a.bios, a.rom, sav, syms, base, a.cache_dir): c
            for c in courses
        }
        for fut in as_completed(futs):
            r = fut.result()
            results.append(r)
            if r.get('ok'):
                flag = 'OK  ' if r['min_sim_rate'] >= 0.995 else ('WARN' if r['min_sim_rate'] >= 0.98 else 'DROP')
                print(
                    f"  {flag} {r['case']:14s} rate={r['min_sim_rate']:.4f} drops={r['drops']:3d}/{r['race_frames']} "
                    f"max(ex={r['max_ex']:6d} rn={r['max_rn']:6d} mx={r['max_mx']:5d}) ov={r['max_uart_ov']:2d} ({r['sec']}s)",
                    flush=True,
                )
            else:
                print(f"  FAIL {r['case']:14s} {r}", flush=True)

    results.sort(key=lambda r: (r.get('ok', False), r.get('min_sim_rate', 0.0)))
    print(f'\n=== {a.players}P Summary ({len(results)} courses in {time.time()-t0:.1f}s) — Worst 12 ===', flush=True)
    for r in results[:12]:
        if r.get('ok'):
            print(
                f"  {r['case']:14s} rate={r['min_sim_rate']:.4f} drops={r['drops']:3d} "
                f"max(ex={r['max_ex']:6d} rn={r['max_rn']:6d} mx={r['max_mx']:5d}) ov={r['max_uart_ov']} stalls={r['stalls'][:2]}",
                flush=True,
            )
        else:
            print(f"  {r['case']:14s} FAIL {r.get('error', '')}", flush=True)


if __name__ == '__main__':
    main()
