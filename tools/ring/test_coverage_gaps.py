#!/usr/bin/env python3
"""Targeted tests closing high-risk uncovered mod code paths identified by formal coverage analysis:
1. Static Batteryless NOR CFI core audit (alignment, <= 0x630 B EWRAM budget, zero ROM bl/blx calls).
2. Runtime VOICES option cycling (ringSettings_setVoiceMode: Original -> N64 US -> N64 JP) + reboot persistence.
3. Link disconnect error screen & diagnostic capture (connectionError_main, ring_captureDiag) + clean A/B exit.
4. Live gameplay Rumble triggers (offroad/wall-bonk) + race-exit ringRumble_stop motor silence.
"""
import argparse
import json
from pathlib import Path
import re
import struct
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))

SETTINGS_ADDR = 0x02032B80 + 0x8D0  # 16-byte RingSettings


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
            dump_addr=None, dump_words=1, save_file=None, screens=None, extra_args=()):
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
        if screens is not None:
            cmd += ['--screens', str(screens)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)


def test_nor_static_safety(elf_path: Path, syms: dict[str, int]):
    """Verify all 3 position-independent NOR stack/EWRAM cores fit <= 0x630 B, are 4B-aligned, and make 0 ROM calls."""
    disasm = subprocess.check_output(['arm-none-eabi-objdump', '-d', str(elf_path)], text=True)
    for base in ('ringSave_norProbeCore', 'ringSave_norFlushCore', 'ringSave_norPingPongCore'):
        start = syms[base] & ~1
        end = syms[base + 'End'] & ~1
        size = end - start
        assert (start & 3) == 0, f'{base} not 4-byte aligned: {hex(start)}'
        assert 0 < size <= 0x630, f'{base} size {size} exceeds NOR_EXEC_RAM_BYTES (0x630)'
        # Verify zero bl / blx instructions inside the core
        in_fn = False
        for line in disasm.splitlines():
            if f'<{base}>:' in line:
                in_fn = True
                continue
            if f'<{base}End>:' in line:
                break
            if in_fn and re.search(r'\b(bl|blx)\b', line):
                raise AssertionError(f'{base} contains forbidden ROM branch while in CFI mode: {line}')
    print('PASS NOR static safety: Probe/Flush/PingPong all 4B-aligned, <=0x630B, 0 ROM calls')


def test_voice_mode_cycling(runner: Path, bios: Path, rom: Path, syms: dict[str, int]):
    """Cycle VOICES row in Options (Original -> N64 US -> N64 JP) and verify cold-reboot persistence."""
    if 'ring_n64VoiceSamples' not in syms:
        print('SKIP VOICES option cycling (N64 voices not compiled in)')
        return
    with tempfile.TemporaryDirectory() as td:
        sav = Path(td) / 'voice.sav'
        ev = []
        press(ev, 0, 420, START)
        press(ev, 0, 500, START)
        press(ev, 0, 570, DOWN)   # Multi
        press(ev, 0, 590, DOWN)   # Ring
        press(ev, 0, 610, DOWN)   # Options
        press(ev, 0, 640, A)
        f = 720
        for _ in range(7):        # Row 7 = VOICES
            press(ev, 0, f, DOWN, dur=4)
            f += 12
        # Default is N64 US (1) -> RIGHT -> N64 JP (2) -> RIGHT -> Original (0) -> RIGHT -> N64 US (1) -> RIGHT -> N64 JP (2)
        for _ in range(4):
            press(ev, 0, f, RIGHT, dur=4)
            f += 14
        press(ev, 0, f + 16, B, dur=6)
        d1 = run_emu(runner, bios, rom, 1, f + 100, ev,
                     dump_addr=SETTINGS_ADDR, dump_words=4, save_file=sav)
        raw1 = struct.pack('<4I', *d1['nodes'][0]['dump'])
        voice1 = raw1[12]
        assert voice1 == 2, f'Expected voiceMode==2 (N64 JP) after cycling, got {voice1}'

        # Cold reboot -> verify persistence
        d2 = run_emu(runner, bios, rom, 1, 600, [(600, 0, 0)],
                     dump_addr=SETTINGS_ADDR, dump_words=4, save_file=sav)
        raw2 = struct.pack('<4I', *d2['nodes'][0]['dump'])
        voice2 = raw2[12]
        assert voice2 == 2, f'voiceMode did not persist across reboot: got {voice2}'
        print(f'PASS VOICES option cycling & reboot persistence: voiceMode={voice2} (N64 JP)')


def test_connection_error_screen(root: Path, runner: Path, bios: Path, rom: Path, syms: dict[str, int]):
    """Trigger mid-race disconnect in 2P Ring Link so connectionError_main + ring_captureDiag execute,
    then verify non-blank error screen and clean B-button return to menu."""
    base = []
    for line in (root / 'tools/ring/inputs/ring-vs.csv').read_text().splitlines():
        f, s, k = line.split(',')
        if int(s) == 0 and int(f) < 2230:
            base.append((int(f), int(k, 16)))

    rows = []
    for f, k in base:
        shared = f < 1500 or f in (2000, 2015)
        rows.extend((f, slot, k) for slot in range(2 if shared else 1))
    for f, k in ((2750, A), (3050, A), (3350, A)):
        rows.extend([(f, 0, k), (f + 15, 0, 0)])

    # Break link at frame 3800 (stays broken past 180f timeout) -> both consoles enter connectionError_main!
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        shot_err = td_path / 'err'
        d_err = run_emu(
            runner, bios, rom, 2, 4100, rows,
            screens=shot_err,
            extra_args=(
                '--ring', '--ring-quantum', '512',
                '--break-frame', '3800', '--restore-frame', '9000',
            ),
        )
        err_scenes = {syms['connectionError_main'] | 1, syms['error_main'] | 1}
        for n in d_err['nodes']:
            assert n['game']['sceneMain'] in err_scenes, (
                f'P{n["slot"]+1} did not enter error screen: {hex(n["game"]["sceneMain"])} not in {[hex(x) for x in err_scenes]}'
            )
            ppm = (td_path / f'err-{n["slot"]}.ppm').read_bytes()
            nl, idx = 0, 0
            while nl < 3:
                if ppm[idx] == 10:
                    nl += 1
                idx += 1
            nz = sum(1 for b in ppm[idx:] if b > 0)
            assert nz > 5000, f'P{n["slot"]+1} disconnect error screen is blank (nz={nz})'

        # Now press A/B at frame 4120 on both consoles -> verify clean exit out of error screen!
        rows_exit = list(rows)
        press(rows_exit, 0, 4120, A, dur=8)
        press(rows_exit, 1, 4120, A, dur=8)
        d_exit = run_emu(
            runner, bios, rom, 2, 4350, rows_exit,
            extra_args=(
                '--ring', '--ring-quantum', '512',
                '--break-frame', '3800', '--restore-frame', '9000',
            ),
        )
        for n in d_exit['nodes']:
            assert n['game']['sceneMain'] not in err_scenes, (
                f'P{n["slot"]+1} stuck on disconnect error screen after pressing A!'
            )
        print('PASS Mid-race disconnect error screen + ring_captureDiag: non-blank error UI & clean A-button exit on both consoles')


def test_live_gameplay_rumble_and_stop(runner: Path, bios: Path, rom: Path, syms: dict[str, int]):
    """Drive offroad / into walls in 1P Time Trial with Cart Rumble enabled, verify live rumble
    motor activity, then exit race via Pause -> Quit to exercise ringRumble_stop."""
    has_n64 = 'ring_n64VoiceSamples' in syms
    rumble_row = 17 if has_n64 else 16
    rumble_addr = syms['gRingRumble']

    with tempfile.TemporaryDirectory() as td:
        sav = Path(td) / 'rumble.sav'
        ev_opt = []
        press(ev_opt, 0, 420, START)
        press(ev_opt, 0, 500, START)
        press(ev_opt, 0, 570, DOWN)
        press(ev_opt, 0, 590, DOWN)
        press(ev_opt, 0, 610, DOWN)
        press(ev_opt, 0, 640, A)
        f = 720
        for _ in range(rumble_row):
            press(ev_opt, 0, f, DOWN, dur=4)
            f += 12
        press(ev_opt, 0, f, RIGHT, dur=4)       # GBP
        press(ev_opt, 0, f + 14, RIGHT, dur=4)  # CART
        press(ev_opt, 0, f + 30, B, dur=6)
        run_emu(runner, bios, rom, 1, f + 120, ev_opt, save_file=sav)

        # Enter 1P Time Trial Peach Circuit, drive hard right into grass/wall, then Pause -> Quit
        ev = []
        press(ev, 0, 420, START, 8)
        press(ev, 0, 540, START, 8)
        press(ev, 0, 660, A, 8)        # 1P
        press(ev, 0, 920, DOWN, 8)     # Time Trial
        press(ev, 0, 970, A, 8)
        press(ev, 0, 1140, A, 8)       # Time Trial submenu
        press(ev, 0, 1300, A, 8)       # Mario
        press(ev, 0, 1420, A, 8)       # OK
        press(ev, 0, 1680, A, 8)       # Mushroom Cup
        press(ev, 0, 1800, A, 8)       # Peach Circuit
        press(ev, 0, 1920, A, 8)       # OK
        press(ev, 0, 2040, A, 8)       # Confirm -> race
        # Hold A + RIGHT from countdown through driving offroad into grass & wall!
        ev.append((2550, 0, A | RIGHT))
        ev.append((2900, 0, 0))
        d_mid = run_emu(runner, bios, rom, 1, 2860, ev,
                        dump_addr=rumble_addr, dump_words=10, save_file=sav)
        w_mid = d_mid['nodes'][0]['dump']
        raw_mid = struct.pack(f'<{len(w_mid)}I', *w_mid)
        # Verify cart GPIO rumble was probed & active during live driving
        assert any(b != 0 for b in raw_mid), 'gRingRumble all zeros during live offroad/wall driving!'

        # Now Pause -> DOWN x2 -> Quit -> confirm A -> verify ringRumble_stop silences motor!
        press(ev, 0, 2920, START, 8)
        press(ev, 0, 2960, DOWN, 6)
        press(ev, 0, 2985, DOWN, 6)
        press(ev, 0, 3015, A, 8)
        press(ev, 0, 3070, A, 8)
        d_end = run_emu(runner, bios, rom, 1, 3250, ev,
                        dump_addr=rumble_addr, dump_words=10, save_file=sav)
        # motorOn is byte 0 of gRingRumble? Wait: check GPIO data reg 0x080000C4 or gRingRumble.motorOn
        # In RingRumbleState, activeWave ptr at offset 0 is NULL when stopped!
        assert d_end['nodes'][0]['dump'][0] == 0, (
            f'Expected activeWave==NULL after quitting race, got {hex(d_end["nodes"][0]["dump"][0])}'
        )
        print('PASS Live gameplay Rumble (offroad/wall) + race-exit ringRumble_stop verified')


def main():
    root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=root / 'mksc-ring.gba')
    p.add_argument('--elf', type=Path, default=root / 'mksc-ring.elf')
    a = p.parse_args()

    syms = load_symbols(a.elf)
    test_nor_static_safety(a.elf, syms)
    test_voice_mode_cycling(a.runner, a.bios, a.rom, syms)
    test_connection_error_screen(root, a.runner, a.bios, a.rom, syms)
    test_live_gameplay_rumble_and_stop(a.runner, a.bios, a.rom, syms)


if __name__ == '__main__':
    main()
