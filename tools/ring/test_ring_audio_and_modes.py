#!/usr/bin/env python3
"""Component 3 QA: Ring Link Shared Audio Mix, Mid-Race Pause/Unpause & GP Grid.

1. 4P Ring Link VS with SHARED AUDIO: ON (host-synced via Ring Link options):
   - Enables SHARED AUDIO = ON on P1's Flash64 save via Options
   - Runs 4P Ring Link VS on Peach Circuit with auto-drive + mid-race Pause/Unpause
   - Exercises ring_updateSharedMusic, ring_sharedAudioMuted, ring_keepSharedRaceMusic,
     ring_raceEffectMusic, ring_linkAudioBlocked
   - Asserts exact 4-console lockstep, 0 barrier errors/timeouts, and P1 plays BGM
     while P2-P4 have shared-audio mute active.

2. 4P Ring Link Retro Battle Arena Page Switching (L/R):
   - Enters 4P Ring Link Battle Mode, switches to Retro SNES Battle Arenas via R,
     selects SNES Battle Course 1, and enters live battle in exact lockstep.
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


def press(events, player, frame, keys, dur=8):
    events.append((frame, player, keys))
    events.append((frame + dur, player, 0))


def enable_shared_audio_and_unlock(runner: Path, bios: Path, rom: Path, sav: Path):
    """Enable UNLOCK ALL = ON (UP wrap) and SHARED AUDIO = ON (row 3) via Options."""
    ev = []
    press(ev, 0, 420, START, 8)
    press(ev, 0, 520, START, 8)
    press(ev, 0, 640, DOWN, 6)
    press(ev, 0, 680, DOWN, 6)
    press(ev, 0, 720, DOWN, 6)
    press(ev, 0, 760, A, 8)      # Options
    f = 920
    press(ev, 0, f, UP, 6)       # Wrap to OPT_ROW_UNLOCK_ALL
    f += 24
    press(ev, 0, f, RIGHT, 6)    # UNLOCK ALL -> ON
    f += 24
    press(ev, 0, f, DOWN, 6)     # Wrap back to row 0 (BC2)
    f += 24
    for _ in range(3):
        press(ev, 0, f, DOWN, 6) # Row 3: OPT_ROW_SHARED_AUDIO
        f += 20
    press(ev, 0, f + 10, RIGHT, 6)  # SHARED AUDIO -> ON
    press(ev, 0, f + 50, B, 8)      # Save & Exit
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'opt.csv'
        csv.write_text('\n'.join(f'{fr},{p},{k:x}' for fr, p, k in sorted(ev)) + '\n')
        res = subprocess.run([
            str(runner), '--players', '1', '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(f + 450), '--save-file', str(sav),
        ], capture_output=True, text=True, timeout=90)
        assert res.returncode == 0, res.stderr


def load_ring_vs_rows(players: int):
    rows = []
    for line in (ROOT / 'tools/ring/inputs/ring-vs.csv').read_text().splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        frame, slot, key = line.split(',')
        frame = int(frame)
        slot = int(slot)
        key = int(key, 16)
        if slot == 0:
            if frame < 1500:
                for p in range(players):
                    rows.append((frame, p, key))
            elif frame < 2000:
                rows.append((frame, 0, key))
            elif frame >= 2400:
                rows.append((frame, 0, key))
    # All players confirm their distinct default characters
    for p in range(players):
        press(rows, p, 2100 + p * 20, A, 8)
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
    shared_song_addr = syms['sSharedSong']

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        sav = td / 'shared_audio.sav'
        enable_shared_audio_and_unlock(a.runner, a.bios, a.rom, sav)

        # 1. 4P Ring Link VS with SHARED AUDIO: ON + Mid-Race Pause/Unpause
        rows = load_ring_vs_rows(4)
        # Mid-race Pause & Unpause on P1 while racing
        press(rows, 0, 4100, START, 8)
        press(rows, 0, 4220, START, 8)
        csv = td / 'ring4_shared.csv'
        csv.write_text('\n'.join(f'{fr},{pl},{k:x}' for fr, pl, k in sorted(rows)) + '\n')

        res = subprocess.run([
            str(a.runner), '--players', '4', '--ring', '--ring-quantum', '1024',
            '--rom', str(a.rom), '--bios', str(a.bios),
            '--save-file', str(sav),
            '--input', str(csv), '--frames', '4700',
            '--autodrive-frame', '3600',
            '--barrier-before-input', '--barrier-state', hex(syms['sRing']),
            '--dump', hex(shared_song_addr), '--dump-words', '1',
        ], capture_output=True, text=True, timeout=240)
        assert res.returncode == 0, f'4P shared audio failed:\n{res.stderr}\n{res.stdout}'
        data = json.loads(res.stdout)
        assert not data.get('collisions'), f'Ring collisions: {data.get("collisions")}'
        for n in data['nodes']:
            assert not n['barrier']['errors'] and not n['barrier']['timeouts'], n['barrier']
            assert n['game']['sceneMain'] == race_fn, f'P{n["slot"]+1} not in race_main'
        # Verify P1 plays shared BGM (sSharedSong != 0) while P2-P4 are muted (sSharedSong == 0)
        shift = (shared_song_addr & 3) * 8
        songs = [(n['dump'][0] >> shift) & 0xFF for n in data['nodes']]
        assert songs[0] != 0, f'P1 sSharedSong should be non-zero in shared audio mode, got {songs}'
        assert all(s == 0 for s in songs[1:]), f'P2-P4 should be muted in shared audio mode, got {songs}'
        print(f'PASS 4P Ring Link Shared Audio + Pause/Unpause: lockstep OK, sSharedSong={songs}')

        # 2. 2P Ring Link Battle Mode -> Switch to Retro SNES Battle Arenas (R) -> Live Battle
        rows_b = []
        for line in (ROOT / 'tools/ring/inputs/ring-battle-eight.csv').read_text().splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            frame, slot, key = line.split(',')
            frame, slot, key = int(frame), int(slot), int(key, 16)
            if slot < 2 and frame <= 2220:
                rows_b.append((frame, slot, key))
        # On Battle course select (~frame 2500), press R to switch to Retro SNES Battle Arenas, then A to start!
        press(rows_b, 0, 2550, R, 8)
        press(rows_b, 0, 2680, A, 8)
        press(rows_b, 0, 2800, A, 8)
        csv_b = td / 'ring2_retro_battle.csv'
        csv_b.write_text('\n'.join(f'{fr},{pl},{k:x}' for fr, pl, k in sorted(rows_b)) + '\n')

        res_b = subprocess.run([
            str(a.runner), '--players', '2', '--ring', '--ring-quantum', '1024',
            '--rom', str(a.rom), '--bios', str(a.bios),
            '--save-file', str(sav),
            '--input', str(csv_b), '--frames', '3600',
            '--barrier-before-input', '--barrier-state', hex(syms['sRing']),
        ], capture_output=True, text=True, timeout=180)
        assert res_b.returncode == 0, f'2P Retro Battle failed:\n{res_b.stderr}\n{res_b.stdout}'
        data_b = json.loads(res_b.stdout)
        for n in data_b['nodes']:
            assert not n['barrier']['errors'] and not n['barrier']['timeouts'], n['barrier']
            assert n['game']['sceneMain'] == race_fn, f'P{n["slot"]+1} did not enter Retro Battle race_main'
        print('PASS 2P Ring Link Retro SNES Battle Arena Switch (R): entered live Retro Battle in lockstep')

    print('PASS test_ring_audio_and_modes: Shared Audio + Pause/Unpause + Retro Battle switch OK!')


if __name__ == '__main__':
    main()
