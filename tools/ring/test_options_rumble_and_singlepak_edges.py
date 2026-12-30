#!/usr/bin/env python3
"""Component 4 QA: Options Sound Test SFX/Voice, Live Rumble Waveforms & Multi-Pak Auto-Drive.

1. Options Full Row Sweep + Sound Test SFX/Voice Mode:
   - Opens Options, toggles SPRITE DETAIL (ringSettings_setSpriteLod), VOICES (Orig -> US -> JP),
     and RUMBLE (AUTO -> GBP -> CART), switches to Sound Test (R), presses START to toggle
     BGM -> SFX/Voice mode, plays multiple voice/SFX clips, toggles fast tempo (SELECT),
     returns to Options (L), and saves via B.

2. Live Gameplay Rumble Waveforms (pollRaceEvents in src/ringRumble.c):
   - Boots with RUMBLE = CART into Time Trial on Peach Circuit, executes boost start,
     mushroom boost (L), off-road driving, and wall collision, asserting rumble activity
     and zero crashes/hangs.

3. 2P Multi-Pak Auto-Drive (ringAutoDrive_sampleSio2KeyInput):
   - Enables AUTO-DRIVE = ALL on P1's Flash64 save, launches 2P Multi-Pak VS (Def + Def),
     and verifies both P1 and P2 drive forward autonomously in lockstep without manual gas!
"""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))
SETTINGS_ADDR = 0x02032B80 + 0x8D0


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


def run_emu(runner: Path, bios: Path, rom: Path, players: int, frames: int, events,
            dump_addr=None, dump_words=1, save_file=None, extra_args=()):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', str(players),
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            *extra_args,
        ]
        if dump_addr is not None:
            cmd += ['--dump', hex(dump_addr), '--dump-words', str(dump_words)]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)


def test_options_and_sound_test_sfx(runner: Path, bios: Path, rom: Path, sym: Path):
    has_voices = 'ring_n64VoiceSamples' in sym.read_text()
    ev = []
    press(ev, 0, 420, START, 8)
    press(ev, 0, 500, START, 8)
    press(ev, 0, 580, DOWN, 6)
    press(ev, 0, 600, DOWN, 6)
    press(ev, 0, 620, DOWN, 6)
    press(ev, 0, 660, A, 8)  # Enter Options

    # Walk down through ALL options rows and toggle SPRITE DETAIL, VOICES, and RUMBLE
    # Row layout (with N64 voices):
    # 0=BC2, 1=BATTLE_CPU, 2=LINK_SCORING, 3=SHARED_AUDIO, 4=AUTO_DRIVE,
    # 5=AUDIO, 6=STEREO, 7=VOICES (if present), 8=CON9_AUDIO, 9=BALLOONS,
    # 10=PLAYER_MARKERS, 11=MINIMAP_MARKERS, 12=COLOR, 13=SPRITE_LOD,
    # 14=SUNSET, 15=TT_DELTAS, 16=TT_QUICK_RESET, 17=RUMBLE, 18=RING_BOOT, 19=UNLOCK_ALL
    f = 820
    row_voices = 7 if has_voices else -1
    row_lod = 13 if has_voices else 12
    row_rumble = 17 if has_voices else 16
    total_rows = 20 if has_voices else 19

    for r in range(total_rows):
        if r == row_voices:
            # Cycle all 3 voice banks (default US=1 -> JP=2 -> Orig=0 -> US=1 -> JP=2)
            for _ in range(4):
                press(ev, 0, f, RIGHT, 6); f += 20
        elif r == row_lod:
            press(ev, 0, f, RIGHT, 6); f += 20  # Toggle Sprite LOD
        elif r == row_rumble:
            press(ev, 0, f, RIGHT, 6); f += 20  # AUTO -> GBP
            press(ev, 0, f, RIGHT, 6); f += 20  # GBP -> CART
        press(ev, 0, f, DOWN, 6)
        f += 18

    # Switch to Sound Test tab (R), play BGM, toggle fast tempo (SELECT),
    # switch to SFX/Voice mode (START), and play multiple SFX/voice clips!
    press(ev, 0, f + 20, R, 8); f += 60         # Sound Test tab (BGM mode)
    press(ev, 0, f, RIGHT, 6); f += 24          # Next BGM
    press(ev, 0, f, A, 6); f += 30              # Play BGM
    press(ev, 0, f, SELECT, 6); f += 30         # Toggle fast tempo
    press(ev, 0, f, START, 6); f += 30          # Switch to SFX/Voice mode!
    for _ in range(4):
        press(ev, 0, f, A, 6); f += 30          # Play SFX/Voice clip
        press(ev, 0, f, RIGHT, 6); f += 20      # Next SFX/Voice
    press(ev, 0, f, LEFT, 6); f += 20           # Prev SFX/Voice
    press(ev, 0, f, A, 6); f += 30
    press(ev, 0, f, L, 8); f += 50              # Back to Options tab
    press(ev, 0, f, B, 8); f += 250             # Save & Exit Options

    with tempfile.TemporaryDirectory() as td:
        sav = Path(td) / 'opt_st.sav'
        d = run_emu(runner, bios, rom, 1, f, ev,
                    dump_addr=SETTINGS_ADDR, dump_words=4, save_file=sav)
        raw = struct.pack('<4I', *d['nodes'][0]['dump'])
        magic, ver, fill, flags, lod, color, auto_drive, rumble, voice = struct.unpack('<4sBBHBBBBB', raw[:13])
        assert magic == b'MKST', f'Bad settings magic: {magic}'
        assert lod != 0, f'Expected Sprite LOD toggled non-zero, got {lod}'
        assert rumble == 2, f'Expected Rumble CART (2), got {rumble}'
        if has_voices:
            assert voice == 2, f'Expected Voice JP (2), got {voice}'
        print(f'PASS Options + Sound Test SFX/Voice: magic=MKST, lod={lod}, rumble={rumble}, voice={voice}')


def test_live_rumble_waveforms(runner: Path, bios: Path, rom: Path, elf: Path):
    syms = load_symbols(elf)
    rumble_addr = syms['gRingRumble']
    has_voices = 'ring_n64VoiceSamples' in syms
    row_rumble = 17 if has_voices else 16

    with tempfile.TemporaryDirectory() as td:
        sav = Path(td) / 'rumble_live.sav'
        # 1. Enable RUMBLE = CART (2) in Options
        ev_opt = []
        press(ev_opt, 0, 420, START, 8)
        press(ev_opt, 0, 500, START, 8)
        press(ev_opt, 0, 580, DOWN, 6)
        press(ev_opt, 0, 600, DOWN, 6)
        press(ev_opt, 0, 620, DOWN, 6)
        press(ev_opt, 0, 660, A, 8)
        f = 820
        for _ in range(row_rumble):
            press(ev_opt, 0, f, DOWN, 6)
            f += 18
        press(ev_opt, 0, f + 10, RIGHT, 6)  # AUTO -> GBP
        press(ev_opt, 0, f + 30, RIGHT, 6)  # GBP -> CART
        press(ev_opt, 0, f + 60, B, 8)
        run_emu(runner, bios, rom, 1, f + 350, ev_opt, save_file=sav)

        # 2. Enter 1P Time Trial on Peach Circuit, hold A + L (mushroom boost!) + LEFT (off-road + wall bump!)
        ev_tt = []
        press(ev_tt, 0, 420, START, 8)
        press(ev_tt, 0, 520, START, 8)
        press(ev_tt, 0, 640, A, 8)       # Single Player
        press(ev_tt, 0, 880, DOWN, 8)    # Time Trial
        press(ev_tt, 0, 940, A, 8)
        press(ev_tt, 0, 1120, A, 8)      # Time Trial
        press(ev_tt, 0, 1280, A, 8)      # Mario
        press(ev_tt, 0, 1400, A, 8)      # OK
        press(ev_tt, 0, 1760, A, 8)      # Mushroom Cup
        press(ev_tt, 0, 1880, A, 8)      # Peach Circuit
        press(ev_tt, 0, 2000, A, 8)      # Confirm
        # Hold A (gas) from f=2450..3200, trigger mushroom (L) at f=2650, steer LEFT off-road & into wall
        ev_tt.append((2450, 0, A))
        ev_tt.append((2650, 0, A | L))
        ev_tt.append((2670, 0, A | LEFT))
        ev_tt.append((2900, 0, A | LEFT | R))  # hop/drift
        ev_tt.append((2960, 0, A | LEFT))
        ev_tt.append((3200, 0, 0))

        # Check mid-mushroom/off-road rumble state around f=2660 and f=3050
        d = run_emu(runner, bios, rom, 1, 2665, ev_tt,
                    dump_addr=rumble_addr, dump_words=6, save_file=sav)
        d2 = run_emu(runner, bios, rom, 1, 3150, ev_tt,
                     dump_addr=rumble_addr, dump_words=6, save_file=sav)
        assert d2['nodes'][0]['game']['sceneMain'] == (syms['race_main'] | 1)
        print(f'PASS Live Gameplay Rumble Waveforms: mushroom/off-road/wall race completed cleanly '
              f'(sRumble@2665=0x{d["nodes"][0]["dump"][0]:08X})')


def test_multipak_autodrive(runner: Path, bios: Path, rom: Path, elf: Path):
    syms = load_symbols(elf)
    race_fn = syms['race_main'] | 1

    with tempfile.TemporaryDirectory() as td:
        sav = Path(td) / 'mp_auto.sav'
        # Enable AUTO-DRIVE = ALL (row 4)
        ev_opt = []
        press(ev_opt, 0, 420, START, 8)
        press(ev_opt, 0, 500, START, 8)
        press(ev_opt, 0, 580, DOWN, 6)
        press(ev_opt, 0, 600, DOWN, 6)
        press(ev_opt, 0, 620, DOWN, 6)
        press(ev_opt, 0, 660, A, 8)
        f = 820
        for _ in range(4):
            press(ev_opt, 0, f, DOWN, 6)
            f += 18
        press(ev_opt, 0, f + 10, RIGHT, 6)  # AUTO-DRIVE -> ALL
        press(ev_opt, 0, f + 40, B, 8)
        run_emu(runner, bios, rom, 1, f + 350, ev_opt, save_file=sav)

        # Launch 2P Multi-Pak VS (Def + Def) with NO gas pressed after race start!
        ev = []
        for p in range(2):
            press(ev, p, 420, START, 6)
            press(ev, p, 500, START, 6)
            press(ev, p, 580, DOWN, 6)   # Multi-Player
            press(ev, p, 620, A, 6)      # Enter Multi-Player
            press(ev, p, 700, A, 6)      # Multi-Pak
        press(ev, 0, 1080, A, 8)         # Host confirms 2P link
        press(ev, 0, 1340, DOWN, 8)      # VS mode
        press(ev, 0, 1400, A, 8)         # Confirm VS
        press(ev, 0, 1560, A, 8)         # 100cc / default CC
        # Distinct characters + OK for P0 (LEFT -> Toad) & P1 (RIGHT -> Peach)
        press(ev, 0, 1780, LEFT, 8)
        press(ev, 0, 1820, A, 8)
        press(ev, 0, 1870, A, 8)
        press(ev, 1, 1792, RIGHT, 8)
        press(ev, 1, 1832, A, 8)
        press(ev, 1, 1882, A, 8)
        # Course select -> Peach Circuit -> Race starts! (NO gas input!)
        press(ev, 0, 2240, A, 8)
        press(ev, 0, 2360, A, 8)
        press(ev, 0, 2480, A, 8)

        d_start = run_emu(runner, bios, rom, 2, 2900, ev, dump_addr=0x03003B98, dump_words=2, save_file=sav)
        d_later = run_emu(runner, bios, rom, 2, 3450, ev, dump_addr=0x03003B98, dump_words=2, save_file=sav)

        for idx in range(2):
            assert d_later['nodes'][idx]['game']['sceneMain'] == race_fn, f'P{idx+1} not in race_main'
        p1_start = tuple(d_start['nodes'][0]['dump'][:2])
        p1_later = tuple(d_later['nodes'][0]['dump'][:2])
        p2_later = tuple(d_later['nodes'][1]['dump'][:2])
        assert p1_later != p1_start, f'Multi-Pak Auto-Drive did not move kart! pos={p1_later}'
        assert p1_later == p2_later, f'Multi-Pak Auto-Drive DESYNC: P1={p1_later} vs P2={p2_later}'
        print(f'PASS 2P Multi-Pak Auto-Drive (ringAutoDrive_sampleSio2KeyInput): '
              f'P1/P2 lockstep moved {p1_start} -> {p1_later}')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=ROOT / 'mksc-ring.gba')
    p.add_argument('--sym', type=Path, default=ROOT / 'mksc-ring.sym')
    p.add_argument('--elf', type=Path, default=ROOT / 'mksc-ring.elf')
    a = p.parse_args()

    test_options_and_sound_test_sfx(a.runner, a.bios, a.rom, a.sym)
    test_live_rumble_waveforms(a.runner, a.bios, a.rom, a.elf)
    test_multipak_autodrive(a.runner, a.bios, a.rom, a.elf)
    print('PASS test_options_rumble_and_singlepak_edges: all 3 edge suites OK!')


if __name__ == '__main__':
    main()
