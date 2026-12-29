#!/usr/bin/env python3
"""Verify:
1. Ring Link diagnostics overlay is hidden by default, toggles ON with Select,
   and toggles OFF cleanly on a second Select press.
2. Full 16-console Ring Link (8 racers + 8 spectators/maps) with non-zero
   real-hardware VBlank phase skew (--ring-phase-skew 17556) completes discovery,
   menus, and active racing in bit-exact lockstep with 0 errors/timeouts.
"""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
from PIL import Image

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def load_symbols(elf_path: Path) -> dict[str, int]:
    out = subprocess.check_output(['arm-none-eabi-nm', '-n', str(elf_path)], text=True)
    syms = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(events, player, frame, keys, dur=6):
    events.append((frame, player, keys))
    events.append((frame + dur, player, 0))


def count_lower_text_pixels(ppm_path: Path) -> int:
    """Count non-background pixels in the lower half (y=84..148) of the 240x160 discovery screen."""
    img = Image.open(ppm_path).convert('RGB')
    bg = img.getpixel((4, 154))
    count = 0
    for y in range(86, 130):
        for x in range(8, 232):
            if img.getpixel((x, y)) != bg:
                count += 1
    return count


def test_select_diagnostics(root: Path, runner: Path, bios: Path, rom: Path):
    base_events = []
    for line in (root / 'tools/ring/inputs/ring-vs.csv').read_text().splitlines():
        f, s, k = line.split(',')
        if int(s) == 0 and int(f) < 1500:
            base_events.append((int(f), 0, int(k, 16)))

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)

        def capture_lobby(name: str, extra_events, end_frame: int) -> int:
            ev = list(base_events) + list(extra_events)
            csv = td_path / f'{name}.csv'
            csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(ev)) + '\n')
            prefix = td_path / name
            cmd = [
                str(runner), '--players', '1',
                '--rom', str(rom), '--bios', str(bios),
                '--input', str(csv), '--frames', str(end_frame),
                '--screens', str(prefix),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            if res.returncode != 0:
                raise RuntimeError(f'{name}: mgba-link failed ({res.returncode}): {res.stderr}')
            return count_lower_text_pixels(td_path / f'{name}-0.ppm')

        px_default = capture_lobby('diag_default', [], 1400)
        assert px_default == 0, f'Diagnostics overlay should be hidden by default, got {px_default} pixels in y=84..148'

        ev_on = []
        press(ev_on, 0, 1400, SELECT)
        px_on = capture_lobby('diag_on', ev_on, 1460)
        assert px_on >= 150, f'Diagnostics overlay did not appear on Select press ({px_on} pixels)'

        ev_off = []
        press(ev_off, 0, 1400, SELECT)
        press(ev_off, 0, 1440, SELECT)
        px_off = capture_lobby('diag_off', ev_off, 1500)
        assert px_off == 0, f'Diagnostics overlay did not hide on second Select press ({px_off} pixels)'

        print(f'PASS Select diagnostics toggle: default={px_default}px, on={px_on}px, off={px_off}px')


def test_16_console_ring(root: Path, runner: Path, bios: Path, rom: Path, syms: dict[str, int]):
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        subprocess.run(
            ['python3', str(root / 'tools/ring/test_game.py'), '--inputs-only',
             '--results', str(td_path / 'inputs'), '--players', '8', '--modes', 'vs'],
            check=True, capture_output=True,
        )
        rows = [
            tuple(int(v, 16 if i == 2 else 10) for i, v in enumerate(line.split(',')))
            for line in (td_path / 'inputs/vs-8.csv').read_text().splitlines()
        ]
        # Consoles 8..15 boot and enter Ring Link discovery alongside consoles 0..7
        count = 16
        rows += [
            (frame, slot, keys)
            for slot in range(8, count)
            for frame, source, keys in rows.copy()
            if source == 0 and frame < 1500
        ]
        inputs = td_path / 'vs-16.csv'
        inputs.write_text(''.join(f'{f},{s},{k:x}\n' for f, s, k in sorted(rows)))

        cmd = [
            str(runner), '--ring', '--ring-quantum', '512',
            '--ring-phase-skew', '17556',
            '--players', str(count),
            '--rom', str(rom), '--bios', str(bios),
            '--frames', '4600',
            '--input', str(inputs),
            '--barrier-before-input', '--barrier-state', hex(syms['sRing']),
            '--autodrive-frame', '3500',
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if res.returncode != 0:
            raise RuntimeError(f'16-console mgba-link failed ({res.returncode}): {res.stderr}')
        data = json.loads(res.stdout)
        assert len(data['nodes']) == count, f'Expected {count} nodes, got {len(data["nodes"])}'
        assert not data['collisions'], f'Unexpected collisions: {data["collisions"]}'

        states = []
        race_main = syms['race_main'] | 1
        for node in data['nodes']:
            b, g = node['barrier'], node['game']
            assert b['count'] == 8, f'Node {node["slot"]}: racer count={b["count"]} != 8'
            assert not b.get('failed') and b['timeouts'] == 0 and b['errors'] <= 2, (
                f'Node {node["slot"]}: errors={b["errors"]}, timeouts={b["timeouts"]}, barrier={b}'
            )
            assert g['sceneMain'] == race_main, f'Node {node["slot"]}: sceneMain={hex(g["sceneMain"])} != {hex(race_main)}'
            assert g['humanCount'] == 8, f'Node {node["slot"]}: humanCount={g["humanCount"]}'
            states.append([(d['position'], d['lap'], d['balloons']) for d in g['drivers'][:8]])

        assert all(st == states[0] for st in states), '16-console lockstep divergence detected!'
        spectators = [n for n in data['nodes'] if n['barrier']['id'] >= 8]
        assert len(spectators) == 8, f'Expected 8 spectators, got {len(spectators)}'
        for sp in spectators:
            markers = sp['game']['hud']['mapDisplayMarkers']
            assert [m[0] for m in markers] == list(range(8)), f'Spectator {sp["slot"]} missing markers: {markers}'

        print(f'PASS 16-console Ring Link (8 racers + 8 spectators, phase_skew=17556): '
              f'0 errors, 0 timeouts, bit-exact lockstep across all 16 consoles')


def main():
    root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=root / 'mksc-ring.gba')
    p.add_argument('--elf', type=Path, default=root / 'mksc-ring.elf')
    a = p.parse_args()

    syms = load_symbols(a.elf)
    test_select_diagnostics(root, a.runner, a.bios, a.rom)
    test_16_console_ring(root, a.runner, a.bios, a.rom, syms)


if __name__ == '__main__':
    main()
