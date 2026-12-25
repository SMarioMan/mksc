#!/usr/bin/env python3
"""Verify auto-detected save backends (Flash64, SRAM32, SRAM64) with real BIOS."""
import argparse
from pathlib import Path
import re
import subprocess
import tempfile


def sym_addr(sym_path: Path, name: str) -> int:
    for line in sym_path.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] == name:
            return int(parts[0], 16)
    raise KeyError(f'Symbol {name} not found in {sym_path}')


def read_word(runner: Path, bios: Path, rom: Path, frames: int, addr: int,
              save_type=None, save_file=None) -> int:
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        csv = td_path / 'in.csv'
        csv.write_text(f'{frames},0,0\n')
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(rom),
            '--bios', str(bios),
            '--input', str(csv),
            '--frames', str(frames),
            '--dump', hex(addr),
            '--dump-words', '1',
        ]
        if save_type:
            cmd += ['--save-type', save_type]
        if save_file:
            cmd += ['--save-file', str(save_file)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        m = re.search(r'"dump"\s*:\s*\[\s*(?:\[\s*)?([0-9]+)', res.stdout)
        if not m:
            m = re.search(r'dump.*?([0-9a-fA-F]{1,8})', res.stdout)
            if not m:
                raise RuntimeError(f'Could not parse dump from output:\n{res.stdout}')
            return int(m.group(1), 16)
        return int(m.group(1))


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
    # 1. Verify ROM fits strictly within 8 MiB (0x08000000..0x087FFFFF), leaving 16 MiB/32 MiB
    #    batteryless NOR save slots (0x08FC0000..0x08FFFFFF) completely untouched.
    used_bytes = len(rom_bytes.rstrip(b'\xff'))
    assert used_bytes < len(rom_bytes), 'ROM has zero spare headroom inside 8 MiB!'
    assert b'FLASH_V124' in rom_bytes, 'FLASH_V124 ID string missing from ROM!'

    backend_addr = sym_addr(a.sym, 'gRingSaveBackend')
    save_type_addr = 0x02032B50  # MKSC save bookkeeping byte 0 (1 = active)

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        # 2. Test Flash64 autodetect (unmodified ROM, no forced save type).
        flash_sav = td_path / 'flash.sav'
        flash_backend = read_word(a.runner, a.bios, a.rom, 600, backend_addr, save_file=flash_sav) & 0xFF
        flash_active = read_word(a.runner, a.bios, a.rom, 600, save_type_addr, save_file=flash_sav) & 0xFF
        assert flash_backend == 1, f'Expected RING_SAVE_FLASH (1), got {flash_backend}'
        assert flash_active == 1, f'Expected active save type 1 on Flash64, got {flash_active}'
        assert flash_sav.exists() and flash_sav.stat().st_size >= 65536, f'Flash .sav size={flash_sav.stat().st_size if flash_sav.exists() else 0}'
        print(f'PASS Flash64: backend={flash_backend}, active={flash_active}, sav={flash_sav.stat().st_size}B')

        # 3. Test 32KB SRAM (--save-type sram) + reboot persistence.
        sram32_sav = td_path / 'sram32.sav'
        b1 = read_word(a.runner, a.bios, a.rom, 600, backend_addr, save_type='sram', save_file=sram32_sav) & 0xFF
        a1 = read_word(a.runner, a.bios, a.rom, 600, save_type_addr, save_type='sram', save_file=sram32_sav) & 0xFF
        assert b1 == 3, f'Expected RING_SAVE_SRAM32 (3), got {b1}'
        assert a1 == 1, f'Expected active save type 1 on SRAM32, got {a1}'
        assert sram32_sav.exists() and sram32_sav.stat().st_size >= 32768, 'SRAM32 .sav not created'
        # Reboot with existing SRAM32 .sav.
        b2 = read_word(a.runner, a.bios, a.rom, 600, backend_addr, save_type='sram', save_file=sram32_sav) & 0xFF
        a2 = read_word(a.runner, a.bios, a.rom, 600, save_type_addr, save_type='sram', save_file=sram32_sav) & 0xFF
        assert b2 == 3 and a2 == 1
        print(f'PASS SRAM32 (reboot verified): backend={b2}, active={a2}, sav={sram32_sav.stat().st_size}B')

        # 4. Test 64KB SRAM (--save-type sram512) + reboot persistence.
        sram64_sav = td_path / 'sram64.sav'
        b3 = read_word(a.runner, a.bios, a.rom, 600, backend_addr, save_type='sram512', save_file=sram64_sav) & 0xFF
        a3 = read_word(a.runner, a.bios, a.rom, 600, save_type_addr, save_type='sram512', save_file=sram64_sav) & 0xFF
        assert b3 == 2, f'Expected RING_SAVE_SRAM64 (2), got {b3}'
        assert a3 == 1, f'Expected active save type 1 on SRAM64, got {a3}'
        assert sram64_sav.exists() and sram64_sav.stat().st_size >= 65536, 'SRAM64 .sav not created'
        b4 = read_word(a.runner, a.bios, a.rom, 600, backend_addr, save_type='sram512', save_file=sram64_sav) & 0xFF
        a4 = read_word(a.runner, a.bios, a.rom, 600, save_type_addr, save_type='sram512', save_file=sram64_sav) & 0xFF
        assert b4 == 2 and a4 == 1
        print(f'PASS SRAM64 (reboot verified): backend={b4}, active={a4}, sav={sram64_sav.stat().st_size}B')


if __name__ == '__main__':
    main()
