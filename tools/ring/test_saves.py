#!/usr/bin/env python3
"""Verify auto-detected save backends (Flash64, SRAM32, SRAM64) AND full Options
(MKST v2) write -> cold-reboot -> read-back persistence with real BIOS."""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))

SETTINGS_ADDR = 0x02032B80 + 0x8D0  # 16-byte RingSettings inside checksummed save


def load_symbols(sym_path: Path) -> dict[str, int]:
    syms = {}
    for line in sym_path.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(events, player, frame, keys, dur=6):
    events.append((frame, player, keys))
    events.append((frame + dur, player, 0))


def run_dump(runner: Path, bios: Path, rom: Path, frames: int, events,
             addr: int, words: int = 1, save_type=None, save_file=None) -> list[int]:
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        csv = td_path / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(rom),
            '--bios', str(bios),
            '--input', str(csv),
            '--frames', str(frames),
            '--dump', hex(addr),
            '--dump-words', str(words),
        ]
        if save_type:
            cmd += ['--save-type', save_type]
        if save_file:
            cmd += ['--save-file', str(save_file)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        data = json.loads(res.stdout)
        return data['nodes'][0]['dump']


def decode_settings(words: list[int]) -> dict:
    raw = struct.pack('<4I', *words[:4])
    magic, ver, fill, flags, lod, color, auto_drive, rumble, voice = struct.unpack('<4sBBHBBBBB', raw[:13])
    return {
        'magic': magic,
        'version': ver,
        'battleCpuFill': fill,
        'flags': flags,
        'spriteLod': lod,
        'colorProfile': color,
        'autoDrive': auto_drive,
        'rumbleMode': rumble,
        'voiceMode': voice,
    }


def build_toggle_and_save_events(has_n64_voices: bool):
    """Open Options, toggle BC2 (bit 5), Battle CPU Fill -> 4P, Color -> DS,
    Rumble -> GBP, Unlock All (bit 0), then exit via B to commit to save."""
    v = 1 if has_n64_voices else 0
    ev = []
    press(ev, 0, 420, START)
    press(ev, 0, 500, START)
    press(ev, 0, 570, DOWN)   # Multi
    press(ev, 0, 590, DOWN)   # Ring
    press(ev, 0, 610, DOWN)   # Options
    press(ev, 0, 640, A)
    f = 720
    cur_row = 0

    def goto_and_right(target_row: int, taps: int = 1):
        nonlocal cur_row, f
        while cur_row < target_row:
            press(ev, 0, f, DOWN, dur=4)
            f += 12
            cur_row += 1
        for _ in range(taps):
            press(ev, 0, f, RIGHT, dur=4)
            f += 12

    goto_and_right(0, 1)         # BC2: JP -> US (clears bit 5)
    goto_and_right(1, 1)         # Battle CPU Fill: OFF -> 4P (1)
    goto_and_right(11 + v, 2)    # Color: AUTO -> GBA -> DS (2)
    goto_and_right(16 + v, 1)    # Rumble: AUTO -> GBP (1)
    goto_and_right(18 + v, 1)    # Unlock All: OFF -> ON (sets bit 0)
    f += 16
    press(ev, 0, f, B, dur=6)    # Save & exit to Title
    return ev, f + 90


def verify_backend(runner: Path, bios: Path, rom: Path, backend_addr: int,
                   save_type_addr: int, has_n64_voices: bool,
                   label: str, save_type, expected_backend: int, min_sav_size: int,
                   sav_path: Path):
    # 1. Cold boot on blank save -> verify auto-detection
    b1 = run_dump(runner, bios, rom, 600, [(600, 0, 0)], backend_addr, 1,
                  save_type=save_type, save_file=sav_path)[0] & 0xFF
    a1 = run_dump(runner, bios, rom, 600, [(600, 0, 0)], save_type_addr, 1,
                  save_type=save_type, save_file=sav_path)[0] & 0xFF
    assert b1 == expected_backend, f'{label}: expected backend {expected_backend}, got {b1}'
    assert a1 == 1, f'{label}: expected active save type 1, got {a1}'
    assert sav_path.exists() and sav_path.stat().st_size >= min_sav_size, (
        f'{label}: .sav size {sav_path.stat().st_size if sav_path.exists() else 0} < {min_sav_size}'
    )

    # 2. Mutate Options and commit to save
    ev, end_f = build_toggle_and_save_events(has_n64_voices)
    saved_words = run_dump(runner, bios, rom, end_f, ev, SETTINGS_ADDR, 4,
                           save_type=save_type, save_file=sav_path)
    saved = decode_settings(saved_words)
    assert saved['magic'] == b'MKST' and saved['version'] == 2, f'{label}: bad MKST header {saved}'
    assert saved['battleCpuFill'] == 1, f'{label}: expected battleCpuFill=1, got {saved}'
    assert saved['colorProfile'] == 2, f'{label}: expected colorProfile=2 (DS), got {saved}'
    assert saved['rumbleMode'] == 1, f'{label}: expected rumbleMode=1 (GBP), got {saved}'
    assert (saved['flags'] & 1) == 1, f'{label}: expected UNLOCK_ALL bit set, got {hex(saved["flags"])}'
    assert (saved['flags'] & (1 << 5)) == 0, f'{label}: expected JP_BC2 bit cleared, got {hex(saved["flags"])}'

    # 3. Cold-reboot with persisted .sav -> verify exact round-trip read-back!
    b2 = run_dump(runner, bios, rom, 600, [(600, 0, 0)], backend_addr, 1,
                  save_type=save_type, save_file=sav_path)[0] & 0xFF
    reloaded_words = run_dump(runner, bios, rom, 600, [(600, 0, 0)], SETTINGS_ADDR, 4,
                              save_type=save_type, save_file=sav_path)
    reloaded = decode_settings(reloaded_words)
    assert b2 == expected_backend, f'{label}: backend changed on reboot ({b2})'
    assert reloaded == saved, f'{label}: reboot mismatch!\n  saved:    {saved}\n  reloaded: {reloaded}'

    # 4. Verify stock save header at 0x02032B80 ("AGB-AMKE" / MKSC signature) is intact
    hdr = run_dump(runner, bios, rom, 600, [(600, 0, 0)], 0x02032B80, 4,
                   save_type=save_type, save_file=sav_path)
    assert any(w != 0 and w != 0xFFFFFFFF for w in hdr), f'{label}: stock save header blank/erased: {hdr}'

    print(f'PASS {label}: backend={b2}, sav={sav_path.stat().st_size}B, '
          f'MKST v2 round-trip verified (flags={hex(reloaded["flags"])}, fill={reloaded["battleCpuFill"]}, '
          f'color={reloaded["colorProfile"]}, rumble={reloaded["rumbleMode"]})')


def main():
    root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=root / 'mksc-ring.gba')
    p.add_argument('--sym', type=Path, default=root / 'mksc-ring.sym')
    a = p.parse_args()

    rom_bytes = a.rom.read_bytes()
    assert len(rom_bytes) == 8 * 1024 * 1024, f'Expected 8MB unified Definitive ROM, got {len(rom_bytes)}'
    used_bytes = len(rom_bytes.rstrip(b'\xff'))
    assert used_bytes < len(rom_bytes), 'ROM has zero spare headroom inside 8 MiB!'
    assert b'FLASH_V124' in rom_bytes, 'FLASH_V124 ID string missing from ROM!'

    syms = load_symbols(a.sym)
    backend_addr = syms['gRingSaveBackend']
    save_type_addr = 0x02032B50
    has_n64 = 'ring_n64VoiceSamples' in syms

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        verify_backend(a.runner, a.bios, a.rom, backend_addr, save_type_addr, has_n64,
                       'Flash64', None, 1, 65536, td_path / 'flash.sav')
        verify_backend(a.runner, a.bios, a.rom, backend_addr, save_type_addr, has_n64,
                       'SRAM32', 'sram', 3, 32768, td_path / 'sram32.sav')
        verify_backend(a.runner, a.bios, a.rom, backend_addr, save_type_addr, has_n64,
                       'SRAM64', 'sram512', 2, 65536, td_path / 'sram64.sav')


if __name__ == '__main__':
    main()
