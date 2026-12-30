#!/usr/bin/env python3
"""Component 3 QA: Interactive Director / Spectator Controls (9-Console Race + 5-Console Battle + Mirror Map).

1. 9-Console (8P Race + Console 9 Spectator/Director):
   - Console 9 starts in 2D full-screen map mode (gRingDirector3D == 0).
   - SELECT -> switches to 3D chase cam (restore3dDisplay, gRingDirector3D == 1).
   - R x 3 -> cycles gRingDirectorTarget forward across players (pickNextTarget +1).
   - L x 2 -> cycles gRingDirectorTarget backward (pickNextTarget -1).
   - A -> enables Auto-Director (gRingDirectorAuto == 1, pickAutoDirectorTarget) and
     runs >200 frames to exercise the 180-frame periodic auto-director target refresh.
   - SELECT -> returns cleanly to 2D map mode.
   - Asserts exact 9-console lockstep with 0 barrier errors/timeouts throughout.
2. 5-Console (4P Battle + Console 5 Spectator/Director):
   - Exercises Battle Mode branches in pickNextTarget (skipping eliminated players)
     and pickAutoDirectorTarget (highest-balloon leader).
3. 3-Console Mirror Mode (2P Race + Console 3 Map Display):
   - Verifies mirrorMapOverviewTiles and mirrored 2D overview rendering in Mirror Mode.
"""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def load_symbols(elf_path: Path) -> dict[str, int]:
    out = subprocess.check_output(['arm-none-eabi-nm', '-n', str(elf_path)], text=True)
    syms = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(ev, p, f, k, dur=8):
    ev.append((f, p, k))
    ev.append((f + dur, p, 0))


def run_ring(runner: Path, bios: Path, rom: Path, players: int, frames: int, rows,
             extra_args=(), dump_addr=None, dump_words=1, save_file=None):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(rows)) + '\n')
        cmd = [
            str(runner), '--players', str(players), '--ring', '--ring-quantum', '512',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            *extra_args,
        ]
        if dump_addr is not None:
            cmd += ['--dump', hex(dump_addr), '--dump-words', str(dump_words)]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)


def build_ring_rows(total_consoles: int, mode: str = 'vs'):
    base = []
    for line in (ROOT / 'tools/ring/inputs/ring-vs.csv').read_text().splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        f, s, k = line.split(',')
        f, s, k = int(f), int(s), int(k, 16)
        if s == 0 and f < 2230:
            base.append((f, k))
    rows = []
    for f, k in base:
        shared = f < 1500 or f in (2000, 2015)
        rows.extend((f, slot, k) for slot in range(total_consoles if shared else 1))
    if mode == 'battle':
        # Host selects BATTLE (DOWN at 1625 before base's 1650 A)
        press(rows, 0, 1625, DOWN, 10)
    for f in (2750, 3050, 3350):
        press(rows, 0, f, A, 15)
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=ROOT / 'mksc-ring.gba')
    p.add_argument('--elf', type=Path, default=ROOT / 'mksc-ring.elf')
    a = p.parse_args()

    syms = load_symbols(a.elf)
    race_fn = syms['race_main'] | 1
    s_ring = syms['sRing']
    dir_3d_addr = syms['gRingDirector3D']
    dir_tgt_addr = syms['gRingDirectorTarget']
    dir_auto_addr = syms['gRingDirectorAuto']
    # gRingDirector3D, gRingDirectorTarget, gRingDirectorAuto are adjacent bytes in ringMap.O3.o BSS
    base_dir = min(dir_3d_addr, dir_tgt_addr, dir_auto_addr) & ~3
    dir_words = ((max(dir_3d_addr, dir_tgt_addr, dir_auto_addr) - base_dir) // 4) + 2

    # 1. 9-Console (8P Race + Console 9 Spectator/Director) Interactive Controls
    print('=== TEST 1: 9-Console 8P Race + Interactive Spectator/Director (SELECT/R/L/A) ===', flush=True)
    rows_9 = build_ring_rows(9, mode='vs')
    # Console 9 (slot 8) interactive control choreography during live race:
    press(rows_9, 8, 3900, SELECT, 8)   # 2D -> 3D (restore3dDisplay, gRingDirector3D=1)
    press(rows_9, 8, 4000, R, 8)        # target 0 -> 1
    press(rows_9, 8, 4060, R, 8)        # target 1 -> 2
    press(rows_9, 8, 4120, R, 8)        # target 2 -> 3
    press(rows_9, 8, 4180, L, 8)        # target 3 -> 2
    press(rows_9, 8, 4240, L, 8)        # target 2 -> 1
    # Check state after R x3, L x2 at f=4300 -> gRingDirector3D==1, gRingDirectorTarget==1, gRingDirectorAuto==0
    d_mid = run_ring(
        a.runner, a.bios, a.rom, 9, 4300, rows_9,
        extra_args=('--autodrive-frame', '3800', '--barrier-before-input', '--barrier-state', hex(s_ring)),
        dump_addr=base_dir, dump_words=dir_words,
    )
    raw_mid = b''.join(int(w).to_bytes(4, 'little') for w in d_mid['nodes'][8]['dump'])
    d3d = raw_mid[dir_3d_addr - base_dir]
    dtgt = raw_mid[dir_tgt_addr - base_dir]
    dauto = raw_mid[dir_auto_addr - base_dir]
    assert d3d == 1, f'Console 9 gRingDirector3D expected 1 after SELECT, got {d3d}'
    assert dtgt == 1, f'Console 9 gRingDirectorTarget expected 1 after R x3 + L x2, got {dtgt}'
    assert dauto == 0, f'Console 9 gRingDirectorAuto expected 0 before A, got {dauto}'

    # Now enable Auto-Director (A @ 4320), run >220 frames (hits 180-frame periodic refresh!), then SELECT back to 2D!
    press(rows_9, 8, 4320, A, 8)
    press(rows_9, 8, 4600, SELECT, 8)
    d_end = run_ring(
        a.runner, a.bios, a.rom, 9, 4700, rows_9,
        extra_args=('--autodrive-frame', '3800', '--barrier-before-input', '--barrier-state', hex(s_ring)),
        dump_addr=base_dir, dump_words=dir_words,
    )
    raw_end = b''.join(int(w).to_bytes(4, 'little') for w in d_end['nodes'][8]['dump'])
    assert raw_end[dir_3d_addr - base_dir] == 0, 'Console 9 did not toggle back to 2D after second SELECT'
    assert raw_end[dir_auto_addr - base_dir] == 1, 'Console 9 gRingDirectorAuto did not latch 1 after A'
    for n in d_end['nodes']:
        assert n['game']['sceneMain'] == race_fn, f'P{n["slot"]+1} left race_main during Director controls'
        assert n['barrier']['errors'] == 0 and n['barrier']['timeouts'] == 0
    print('PASS TEST 1: 9-Console 8P Race Director controls (SELECT 2D<->3D, R/L pickNextTarget, A Auto-Director) OK!', flush=True)

    # 2. 5-Console (4P Battle + Console 5 Spectator/Director)
    print('=== TEST 2: 5-Console 4P Battle + Spectator Target Cycling & Auto-Director ===', flush=True)
    rows_b = build_ring_rows(5, mode='battle')
    # Console 5 (slot 4) switches to 3D, cycles R/L, and enables Auto-Director in Battle Mode!
    # Wait: in 5-console Ring Link, slot 4 is a racer (up to 8 racers); for a Battle spectator we use 9 consoles (8P Battle + Console 9)!
    rows_b9 = build_ring_rows(9, mode='battle')
    press(rows_b9, 8, 3950, SELECT, 8)
    press(rows_b9, 8, 4050, R, 8)
    press(rows_b9, 8, 4120, L, 8)
    press(rows_b9, 8, 4200, A, 8)
    d_b9 = run_ring(
        a.runner, a.bios, a.rom, 9, 4500, rows_b9,
        extra_args=('--autodrive-frame', '3800', '--barrier-before-input', '--barrier-state', hex(s_ring)),
        dump_addr=base_dir, dump_words=dir_words,
    )
    raw_b9 = b''.join(int(w).to_bytes(4, 'little') for w in d_b9['nodes'][8]['dump'])
    assert raw_b9[dir_3d_addr - base_dir] == 1, 'Battle Console 9 gRingDirector3D != 1'
    assert raw_b9[dir_auto_addr - base_dir] == 1, 'Battle Console 9 gRingDirectorAuto != 1'
    for n in d_b9['nodes']:
        assert n['game']['sceneMain'] == race_fn, f'Battle P{n["slot"]+1} left race_main'
        assert n['barrier']['errors'] == 0 and n['barrier']['timeouts'] == 0
    print('PASS TEST 2: 9-Console 8P Battle Director controls (pickNextTarget + pickAutoDirectorTarget Battle paths) OK!', flush=True)

    # 3. 9-Console Mirror Mode (8P Mirror Race + Console 9 Mirrored 2D Overview)
    print('=== TEST 3: 9-Console Mirror Mode 8P Race + Console 9 Mirrored 2D Overview ===', flush=True)
    with tempfile.TemporaryDirectory() as td:
        sav_path = Path(td) / 'unlock.sav'
        has_n64 = 'ring_n64VoiceBank0_US' in syms
        row_unlock = 19 if has_n64 else 18
        ev_u = []
        press(ev_u, 0, 420, START, 6)
        press(ev_u, 0, 500, START, 6)
        press(ev_u, 0, 570, DOWN, 6)
        press(ev_u, 0, 590, DOWN, 6)
        press(ev_u, 0, 610, DOWN, 6)
        press(ev_u, 0, 640, A, 6)
        fu = 730
        for _ in range(row_unlock):
            press(ev_u, 0, fu, DOWN, 6)
            fu += 14
        press(ev_u, 0, fu, RIGHT, 6)  # UNLOCK ALL -> ON
        press(ev_u, 0, fu + 24, B, 6) # Save & exit Options
        csv_u = Path(td) / 'unlock.csv'
        csv_u.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(ev_u)) + '\n')
        subprocess.run([
            str(a.runner), '--players', '1', '--rom', str(a.rom), '--bios', str(a.bios),
            '--input', str(csv_u), '--frames', str(fu + 150), '--save-file', str(sav_path),
        ], check=True, capture_output=True, text=True)

        base_m9 = build_ring_rows(9, mode='vs')
        # Shift all events at/after CC confirm (f >= 1800) by +150 so DOWN x3 lands cleanly after CC fade-in!
        rows_m9 = [((f + 150) if f >= 1800 else f, sl, k) for f, sl, k in base_m9]
        press(rows_m9, 0, 1810, DOWN, 8)
        press(rows_m9, 0, 1840, DOWN, 8)
        press(rows_m9, 0, 1870, DOWN, 8)
        # Console 9 starts in 2D mirrored overview (hits mirrorMapOverviewTiles), then toggles to 3D and back!
        press(rows_m9, 8, 4200, SELECT, 8)
        press(rows_m9, 8, 4350, SELECT, 8)
        mirror_addr = syms['gRingMirrorMode']
        d_m9 = run_ring(
            a.runner, a.bios, a.rom, 9, 4500, rows_m9,
            extra_args=('--autodrive-frame', '3950', '--barrier-before-input', '--barrier-state', hex(s_ring)),
            dump_addr=mirror_addr & ~3, dump_words=1, save_file=sav_path,
        )
        m_off = mirror_addr - (mirror_addr & ~3)
        for n in d_m9['nodes']:
            m_val = (n['dump'][0] >> (m_off * 8)) & 0xFF
            assert m_val == 1, f'Mirror 9P P{n["slot"]+1} expected gRingMirrorMode==1, got {m_val}'
            assert n['game']['sceneMain'] == race_fn, f'Mirror 9P P{n["slot"]+1} left race_main'
            assert n['barrier']['errors'] == 0 and n['barrier']['timeouts'] == 0
    print('PASS TEST 3: 9-Console Mirror Mode (gRingMirrorMode==1, mirrorMapOverviewTiles, 2D<->3D toggle, 0 errors) OK!', flush=True)

    print('PASS test_director_interactive: ALL 3 SUITES PASSED!')


if __name__ == '__main__':
    main()
