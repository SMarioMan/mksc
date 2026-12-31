#!/usr/bin/env python3
"""True max-stress performance, audio deadline, and OAM sprite integrity test with ALL
heavy Definitive Edition features active simultaneously:
  - 21 kHz Restored Audio + Stereo Panning + 23-voice N64 Voices (when compiled in)
  - Colored Balloons + Overhead Player Markers + Colored Minimap Markers
  - Cart GPIO Rumble enabled
  - Real-hardware VBlank phase skew (--ring-phase-skew)
Scenarios:
  1. 1P Battle Mode (8 karts: 1 human + 7 smart bots) on GBA Battle Course 2
  2. 8P Battle Mode (Retro SNES Battle Course 1) with --autofire
  3. 8P VS Rainbow Road with --autodrive + --autofire + --ring-phase-skew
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


def press(events, player, frame, keys, dur=6):
    events.append((frame, player, keys))
    events.append((frame + dur, player, 0))


def create_max_stress_save(runner: Path, bios: Path, rom: Path, has_n64: bool, sav_path: Path):
    """Configure Options: Battle CPU Fill=8P (2), Voices=N64 US (1 if present),
    Rumble=CART (2), Unlock All=ON, then save to sav_path."""
    v = 1 if has_n64 else 0
    ev = []
    press(ev, 0, 420, START)
    press(ev, 0, 500, START)
    press(ev, 0, 570, DOWN)   # Multi
    press(ev, 0, 590, DOWN)   # Ring
    press(ev, 0, 610, DOWN)   # Options
    press(ev, 0, 640, A)
    f = 720
    cur_row = 0

    def goto_and_right(target_row: int, taps: int):
        nonlocal cur_row, f
        while cur_row < target_row:
            press(ev, 0, f, DOWN, dur=4)
            f += 12
            cur_row += 1
        for _ in range(taps):
            press(ev, 0, f, RIGHT, dur=4)
            f += 12

    goto_and_right(1, 2)         # Battle CPU Fill: OFF -> 4P -> 8P
    if has_n64:
        goto_and_right(7, 1)     # Voices: Original/default -> cycle to ensure active
    goto_and_right(16 + v, 2)    # Rumble: AUTO -> GBP -> CART
    goto_and_right(18 + v, 1)    # Unlock All: OFF -> ON (so Special Cup / Retro Battle unlocked)
    f += 16
    press(ev, 0, f, B, dur=6)
    end_f = f + 90

    with tempfile.TemporaryDirectory() as td:
        inp = Path(td) / 'opt.csv'
        inp.write_text('\n'.join(f'{fr},{pl},{k:x}' for fr, pl, k in sorted(ev)) + '\n')
        res = subprocess.run([
            str(runner), '--players', '1',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(inp), '--frames', str(end_f),
            '--save-file', str(sav_path),
        ], capture_output=True, text=True, timeout=90)
        if res.returncode != 0:
            raise RuntimeError(f'create_max_stress_save failed: {res.stderr}')


def test_1p_battle_8karts(runner: Path, bios: Path, rom: Path, syms: dict[str, int], sav_path: Path):
    """1P Battle Mode with 8 karts (1 human + 7 bots) on GBA BC2 + Cart Rumble + N64 Voices."""
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        ev = []
        press(ev, 0, 420, START)
        press(ev, 0, 540, START)
        press(ev, 0, 660, A)       # 1P -> CHOOSE A GAME
        press(ev, 0, 920, DOWN)    # TT
        press(ev, 0, 955, DOWN)    # QR
        press(ev, 0, 990, DOWN)    # Battle
        press(ev, 0, 1040, A)      # Confirm Battle -> Character Select
        press(ev, 0, 1220, A)      # Pick Mario
        press(ev, 0, 1340, A)      # Confirm OK -> Battle Course Select
        press(ev, 0, 1550, RIGHT)  # Battle Course 2
        press(ev, 0, 1620, A)      # Confirm BC2
        press(ev, 0, 1740, A)      # Confirm OK -> enter Battle!
        # Drive & steer actively during battle
        ev.append((2500, 0, A))
        ev.append((2850, 0, A | RIGHT))
        ev.append((3100, 0, A | LEFT))
        ev.append((3350, 0, A))
        ev.append((4200, 0, 0))

        inp = td_path / 'b1p.csv'
        inp.write_text('\n'.join(f'{fr},{pl},{k:x}' for fr, pl, k in sorted(ev)) + '\n')
        vid = td_path / 'b1p-video.csv'
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(rom), '--bios', str(bios),
            '--save-file', str(sav_path),
            '--input', str(inp), '--frames', '4200',
            '--autofire',
            '--video-from', '2600', '--video-log', str(vid),
            '--audio-state', hex(syms['ring_audioTiming']),
            '--sound-table', hex(syms['gMPlayTable']),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if res.returncode != 0:
            raise RuntimeError(f'1P Battle 8-kart failed: {res.stderr}')
        data = json.loads(res.stdout)
        node = data['nodes'][0]
        race_main = syms['race_main'] | 1
        assert node['game']['sceneMain'] == race_main, f'1P Battle did not reach race_main: {hex(node["game"]["sceneMain"])}'
        assert len(node['game']['drivers']) == 8, f'Expected 8 drivers in 1P Battle, got {len(node["game"]["drivers"])}'

        rows = [{k: int(v) for k, v in r.items()} for r in csv.DictReader(vid.open())]
        race_rows = [r for r in rows if r['sceneMain'] == race_main and (r['dispcnt'] & 0x1000)]
        assert len(race_rows) >= 1000, f'Too few active 1P Battle frames ({len(race_rows)})'
        assert all(r['invalidObjects'] == 0 for r in race_rows), 'Invalid OAM objects in 1P 8-kart Battle!'
        assert all(r['balloonForeignPixels'] == 0 for r in race_rows), 'Foreign balloon palette pixels in 1P Battle!'
        assert all(r['kart0'] == 1 for r in race_rows), 'Local kart sprite disappeared in 1P 8-kart Battle!'
        assert race_rows[-1]['audioLateSegments'] == 0, f'Audio late segments in 1P 8-kart Battle: {race_rows[-1]["audioLateSegments"]}'
        sim_delta = race_rows[-1]['simulationFrames'] - race_rows[0]['simulationFrames']
        sim_rate = sim_delta / max(1, len(race_rows) - 1)
        assert sim_rate >= 0.99, f'Frame drops in 1P 8-kart Battle: sim_delta={sim_delta}/{len(race_rows)} ({sim_rate:.4f})'

        print(f'PASS 1P Battle (8 karts + Cart Rumble + N64 Voices): '
              f'{len(race_rows)}f, 0 invalid OAM, 0 balloon glitches, 0 late audio, sim={sim_delta}/{len(race_rows)} ({sim_rate:.4f})')


def test_8p_stress(root: Path, runner: Path, bios: Path, rom: Path, syms: dict[str, int],
                   sav_path: Path, mode: str, phase_skew: int, frames: int):
    """Run an 8-player Ring Link stress test (Battle or VS Rainbow Road) with all features active."""
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        base = []
        for line in (root / 'tools/ring/inputs/ring-vs.csv').read_text().splitlines():
            f, s, k = line.split(',')
            if int(s) == 0 and int(f) < 2230:
                base.append((int(f), int(k, 16)))

        rows = []
        for f, k in base:
            shared = f < 1500 or f in (2000, 2015)
            rows.extend((f, slot, k) for slot in range(8 if shared else 1))

        if mode == 'battle_retro':
            # Select Battle Mode (DOWN at 1625), switch to Retro SNES Battle (R at 2750), pick BC1
            rows.extend([(1625, 0, DOWN), (1635, 0, 0)])
            for f, k in ((2750, R), (2950, A), (3150, A)):
                rows.extend([(f, 0, k), (f + 15, 0, 0)])
            autodrive_args = []
            # Hold A + steer on all 8 players so karts actively battle
            for slot in range(8):
                rows.append((3800, slot, A | (RIGHT if slot % 2 == 0 else LEFT)))
                rows.append((4400, slot, A))
                rows.append((frames - 10, slot, 0))
            vid_from = 4000
        else:
            # 8P VS Special Cup -> Rainbow Road (cup 4, course 3)
            # In VS track select: DOWN x4 -> Special Cup, A, DOWN x3 -> Rainbow Road, A, A
            for f, k in (
                (2750, DOWN), (2800, DOWN), (2850, DOWN), (2900, DOWN), (2980, A),
                (3120, DOWN), (3170, DOWN), (3220, DOWN), (3300, A), (3420, A),
            ):
                rows.extend([(f, 0, k), (f + 12, 0, 0)])
            autodrive_args = ['--autodrive-frame', '4200']
            vid_from = 4400

        inp = td_path / f'{mode}.csv'
        inp.write_text(''.join(f'{f},{s},{k:x}\n' for f, s, k in sorted(rows)))
        vid = td_path / f'{mode}-video.csv'

        cmd = [
            str(runner), '--ring', '--ring-quantum', '512',
            '--ring-phase-skew', str(phase_skew),
            '--players', '8',
            '--rom', str(rom), '--bios', str(bios),
            '--frames', str(frames), '--input', str(inp),
            '--autofire',
            '--video-from', str(vid_from), '--video-log', str(vid),
            '--audio-state', hex(syms['ring_audioTiming']),
            '--sound-table', hex(syms['gMPlayTable']),
            '--barrier-before-input', '--barrier-state', hex(syms['sRing']),
            *autodrive_args,
        ]
        for slot in range(8):
            cmd += ['--player-save', f'{slot}:{sav_path}']

        res = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if res.returncode != 0:
            raise RuntimeError(f'8P {mode} failed ({res.returncode}): {res.stderr}')
        data = json.loads(res.stdout)
        assert not data['collisions'], f'8P {mode} collisions: {data["collisions"]}'
        race_main = syms['race_main'] | 1

        states = []
        for n in data['nodes']:
            b, g = n['barrier'], n['game']
            assert b['errors'] == 0 and b['timeouts'] == 0, (
                f'8P {mode} P{n["slot"]+1}: errors={b["errors"]}, timeouts={b["timeouts"]}'
            )
            assert g['sceneMain'] == race_main, f'8P {mode} P{n["slot"]+1}: sceneMain={hex(g["sceneMain"])}'
            states.append([(d['position'], d['lap'], d['balloons']) for d in g['drivers'][:8]])
        assert all(st == states[0] for st in states), f'8P {mode}: lockstep divergence!'

        vrows = [{k: int(v) for k, v in r.items()} for r in csv.DictReader(vid.open())]
        min_commit_rate = 1.0
        for p in range(8):
            pr = [r for r in vrows if r['player'] == p and r['sceneMain'] == race_main]
            assert len(pr) >= 500, f'8P {mode} P{p+1}: too few race frames ({len(pr)})'
            assert all(r['invalidObjects'] == 0 for r in pr), f'8P {mode} P{p+1}: invalid OAM!'
            if mode == 'battle_retro':
                assert all(r['balloonForeignPixels'] == 0 for r in pr), f'8P {mode} P{p+1}: foreign balloon pixels!'
            assert pr[-1]['audioLateSegments'] == 0, f'8P {mode} P{p+1}: late audio segments!'
            assert all(r['fifoSource'] <= r['pcmBufferEnd'] for r in pr), f'8P {mode} P{p+1}: FIFO overrun!'
            g_delta = pr[-1]['simulationFrames'] - pr[0]['simulationFrames']
            rate = g_delta / max(1, len(pr) - 1)
            min_commit_rate = min(min_commit_rate, rate)
            assert rate >= 0.99, f'8P {mode} P{p+1}: sim rate {rate:.3f} < 0.99'

        print(f'PASS 8P {mode} (phase_skew={phase_skew}, Rumble+N64+21kHz+Stereo+Autofire): '
              f'0 errors, 0 late audio, 0 invalid OAM, min_sim_rate={min_commit_rate:.4f}')


def main():
    root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=root / 'mksc-ring.gba')
    p.add_argument('--elf', type=Path, default=root / 'mksc-ring.elf')
    a = p.parse_args()

    syms = load_symbols(a.elf)
    has_n64 = 'ring_n64VoiceSamples' in syms

    with tempfile.TemporaryDirectory() as td:
        sav = Path(td) / 'max_stress.sav'
        create_max_stress_save(a.runner, a.bios, a.rom, has_n64, sav)
        test_1p_battle_8karts(a.runner, a.bios, a.rom, syms, sav)
        test_8p_stress(root, a.runner, a.bios, a.rom, syms, sav, 'battle_retro', 23408, 5200)
        test_8p_stress(root, a.runner, a.bios, a.rom, syms, sav, 'vs_rainbow', 35112, 5800)


if __name__ == '__main__':
    main()
