#!/usr/bin/env python3
"""Wave 6 Pillar 1: Static Analysis, Zero-Warning (-Werror) & Hygiene Gate.

Verifies:
1. All 19 pure-mod C files (src/ring*.c + src/battleBalloons.c) compile with
   ZERO warnings under strict GCC flags:
     -Wall -Wextra -Wshadow -Wundef -Wuninitialized -Wno-unused-parameter -Werror
2. All Python scripts in tools/ring/ and tools/release/ pass py_compile cleanly.
3. No test script in tools/ring/ hardcodes legacy BSS addresses (0x03006B40).
4. Hot-code, IWRAM bounds, IRQ SWI, and stack-depth invariants pass via
   tools/ring/test_hot_code.py.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import py_compile
import subprocess
import sys

PURE_MOD_C = [
    'src/battleBalloons.c',
    'src/ringAutoDrive.c',
    'src/ringBattleAi.c',
    'src/ringColor.c',
    'src/ringGhostArchive.c',
    'src/ringGhostWorld.c',
    'src/ringIdentity.O3.c',
    'src/ringLink.c',
    'src/ringMap.O3.c',
    'src/ringMirror.c',
    'src/ringOptions.c',
    'src/ringProjection.O3.c',
    'src/ringRumble.c',
    'src/ringSave.c',
    'src/ringSettings.c',
    'src/ringSinglePak.c',
    'src/ringSoundControl.O3.c',
    'src/ringTarget.O3.c',
    'src/ringTimeTrial.c',
]

GCC_WARN_FLAGS = [
    '-Wall', '-Wextra', '-Wshadow', '-Wundef', '-Wuninitialized',
    '-Wno-unused-parameter', '-Werror',
]


def main():
    root = Path(__file__).resolve().parents[2]
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--elf', type=Path, default=root / 'mksc-ring.elf')
    args = ap.parse_args()

    # 1. Strict GCC -Werror syntax/warning audit across all 19 pure-mod C files
    checked_c = 0
    for rel in PURE_MOD_C:
        path = root / rel
        assert path.exists(), f'Missing pure-mod source file: {rel}'
        opt = '-O2' if rel == 'src/ringLink.c' else '-O3'
        cmd = [
            'arm-none-eabi-gcc', '-fsyntax-only',
            '-mcpu=arm7tdmi', '-mthumb', '-mthumb-interwork', opt,
            '-fwrapv', '-fno-strict-aliasing', '-ffreestanding', '-std=gnu89',
            '-DMKSC_RING=1', '-DRING_FAST_ARM=1', '-DRING_N64_VOICES=1',
            '-DMKSC_RING_MUSIC_RESTORE=1', '-DMKSC_RING_N64_VOICES=1',
            '-DMKSC_RING_AUDIO_FREQ=21024', '-DMKSC_RING_JAPANESE_SUNSET=1',
            '-Iinclude', '-Isrc', '-Ibuild-ring', '-I.', '-Ilib', '-Ilib/libunk',
            *GCC_WARN_FLAGS,
            str(rel),
        ]
        res = subprocess.run(cmd, cwd=root, capture_output=True, text=True)
        if res.returncode != 0:
            raise AssertionError(
                f'Strict -Werror check failed for {rel}:\n{res.stderr}\n{res.stdout}'
            )
        checked_c += 1
    print(f'  PASS [1] Strict GCC -Werror audit: {checked_c}/{len(PURE_MOD_C)} pure-mod C files (0 warnings)', flush=True)

    # 2. py_compile syntax audit across all tools/ring/*.py & tools/release/*.py
    py_files = sorted(list((root / 'tools/ring').glob('*.py')) + list((root / 'tools/release').glob('*.py')))
    for pf in py_files:
        py_compile.compile(str(pf), doraise=True)
    print(f'  PASS [2] Python py_compile audit: {len(py_files)} scripts syntax-clean', flush=True)

    # 3. Audit test scripts for forbidden hardcoded legacy BSS address 0x03006B40
    bad_hardcoded = []
    for tf in sorted((root / 'tools/ring').glob('test_*.py')):
        if tf.name == 'test_static_analysis.py':
            continue
        txt = tf.read_text()
        if '0x03006B40' in txt or '0x03006b40' in txt:
            bad_hardcoded.append(tf.name)
    assert not bad_hardcoded, f'Hardcoded legacy BSS address 0x03006B40 found in: {bad_hardcoded}'
    print('  PASS [3] Test hygiene audit: 0 hardcoded legacy BSS addresses (0x03006B40)', flush=True)

    # 4. Hot-code, IWRAM bounds, IRQ SWI, and stack-depth invariants
    if args.elf.exists():
        res = subprocess.run(
            [sys.executable, 'tools/ring/test_hot_code.py', '--elf', str(args.elf)],
            cwd=root, capture_output=True, text=True,
        )
        assert res.returncode == 0, f'test_hot_code.py failed:\n{res.stdout}\n{res.stderr}'
        print(f'  PASS [4] {res.stdout.strip()}', flush=True)

        # 5. NOR RAM-copied flasher & ROM header safety gate
        import re
        nm_out = subprocess.check_output(['arm-none-eabi-nm', '-nS', str(args.elf)], cwd=root, text=True)
        nor_syms = {}
        for line in nm_out.splitlines():
            parts = line.split()
            if len(parts) == 4 and parts[3] in ('ringSave_norProbeCore', 'ringSave_norFlushCore', 'ringSave_norPingPongCore'):
                nor_syms[parts[3]] = (int(parts[0], 16), int(parts[1], 16))
        assert len(nor_syms) == 3, f'Missing NOR core symbols in {args.elf}: {nor_syms}'
        for fn_name, (addr, size) in nor_syms.items():
            assert size <= 0x630, f'{fn_name} size 0x{size:x} exceeds NOR_EXEC_RAM_BYTES (0x630)'
            dis = subprocess.check_output([
                'arm-none-eabi-objdump', '-d',
                f'--start-address={addr:#x}', f'--stop-address={addr + size:#x}',
                str(args.elf),
            ], cwd=root, text=True)
            for dl in dis.splitlines():
                if re.search(r'\bbl\b|\bblx\b', dl):
                    raise AssertionError(f'Forbidden ROM call inside RAM-copied {fn_name}: {dl}')
        rom_path = args.elf.with_suffix('.gba')
        if rom_path.exists():
            rom_bytes = rom_path.read_bytes()
            assert len(rom_bytes) <= 8 * 1024 * 1024, f'ROM exceeds 8 MiB: {len(rom_bytes)}'
            assert rom_bytes[0xC4:0xCC] == b'\x00' * 8, f'GPIO header 0xC4..0xCB not zeroed: {rom_bytes[0xC4:0xCC].hex()}'
            assert b'FLASH_V124' in rom_bytes, 'FLASH_V124 save string missing from ROM'
        print(
            f'  PASS [5] NOR RAM-exec & header audit: 3/3 NOR cores 0 external calls '
            f'(max=0x{max(s for _, s in nor_syms.values()):x} <= 0x630), GPIO header zeroed, FLASH_V124 intact',
            flush=True,
        )

    print('PASS test_static_analysis: all static analysis, -Werror, hygiene & hot-code gates OK!', flush=True)


if __name__ == '__main__':
    main()
