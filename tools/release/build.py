#!/usr/bin/env python3
"""Build the complete ROM and BPS patch matrix in a disposable source copy.

Inputs stay outside the Docker image. Every generated .bps patch is round-trip
CRC-verified and scanned to guarantee zero literal base-ROM leaks (>= 32 bytes).
"""
import argparse
import hashlib
import itertools
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

from bps import apply_bps, create_bps, verify_no_rom_leak

SOURCE = Path(__file__).resolve().parents[2]
STOCK_SHA1 = '9d327c030c3e2d9007990518594f70c3340ac56f'


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-rom', type=Path, default=Path('/inputs/baserom.gba'))
    parser.add_argument('--without-restored-audio', action='store_true',
                        help='Skip restored-audio variants (audio assets are bundled in data/restored-audio)')
    parser.add_argument('--with-unlock-all', action='store_true',
                        help='Also build --unlock-all variants alongside save-union defaults')
    parser.add_argument('--mk64-usa', type=Path, default=None,
                        help='Optional Mario Kart 64 (USA) .z64 ROM to bundle US N64 voices')
    parser.add_argument('--mk64-jpn', type=Path, default=None,
                        help='Optional Mario Kart 64 (Japan) .z64 ROM to bundle JP N64 voices')
    parser.add_argument('--yoshis-story', type=Path, default=None,
                        help='Optional Yoshi\'s Story (USA) .z64 ROM to bundle Yoshi N64 voices')
    parser.add_argument('--patches-only', action='store_true',
                        help='Write only .bps patches, manifest.json, PATCHES.txt, and SHA256SUMS (no ROMs)')
    parser.add_argument('--output', type=Path, default=Path('/out'), help='An empty writable directory')
    parser.add_argument('--jobs', type=int, choices=range(1, 65), default=4)
    args = parser.parse_args()

    try:
        base = args.base_rom.read_bytes()
    except OSError as error:
        parser.error(str(error))
    if hashlib.sha1(base).hexdigest() != STOCK_SHA1:
        parser.error('Expected the original US ROM, SHA-1 ' + STOCK_SHA1)

    # Retail EU (AMKP) is byte-identical to US (AMKE) except 0xAF ('E'->'P') and 0xBD header complement.
    eu_base_arr = bytearray(base)
    eu_base_arr[0xAF] = ord('P')
    eu_base_arr[0xBD] = (-(sum(eu_base_arr[0xA0:0xBD]) + 0x19)) & 0xFF
    eu_base = bytes(eu_base_arr)

    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        parser.error('--output must be empty, to avoid mixing old and new releases')

    def ignore(directory, names):
        cur = Path(directory)
        in_root = cur == SOURCE
        in_fixtures = cur.name == 'fixtures'
        return [
            n for n in names
            if n in ('.git', '__pycache__')
            or (in_root and n in ('build', 'build-ring', 'release', 'releases'))
            or n.endswith(('.gba', '.elf', '.map', '.sym', '.sav', '.ips', '.pyc'))
            or (n.endswith('.bps') and not in_fixtures)
        ]

    build_env = os.environ.copy()
    try:
        build_env['RING_BUILD_HASH'] = subprocess.check_output(
            ['git', 'rev-parse', '--short=7', 'HEAD'], cwd=SOURCE, text=True
        ).strip()
    except Exception:
        pass

    with tempfile.TemporaryDirectory(prefix='mksc-release-') as temporary:
        work = Path(temporary) / 'source'
        stage = Path(temporary) / 'output'
        stage.mkdir()
        (stage / 'logs').mkdir()
        shutil.copytree(SOURCE, work, ignore=ignore)
        (work / 'baserom.gba').write_bytes(base)
        variants = {}
        files = {}

        def run(name, command, cwd=work):
            print('BUILD', name, flush=True)
            log = stage / 'logs' / (name + '.log')
            with log.open('w') as stream:
                result = subprocess.run([str(v) for v in command], cwd=cwd, env=build_env,
                                        stdout=stream, stderr=subprocess.STDOUT)
            if result.returncode:
                print('\n'.join(log.read_text(errors='replace').splitlines()[-50:]), file=sys.stderr)
                raise RuntimeError(name + ' failed; release was not published')

        def publish(name, stem, options):
            target = stem.with_suffix('.gba').read_bytes()
            if not args.patches_only:
                for extension in ('gba', 'elf', 'map', 'sym'):
                    shutil.copyfile(stem.with_suffix('.' + extension), stage / (name + '.' + extension))
            patch = create_bps(base, target)
            reconstructed = apply_bps(base, patch)
            if reconstructed != target:
                raise RuntimeError('BPS reconstruction differs: ' + name)
            verify_no_rom_leak(patch, base, min_run=32)
            expected = digest(target)
            if digest(reconstructed) != expected:
                raise RuntimeError('BPS SHA-256 differs: ' + name)
            (stage / (name + '.bps')).write_bytes(patch)

            # Also emit EU (AMKP) BPS1 patch targeting the identical Definitive ROM.
            eu_patch = create_bps(eu_base, target)
            eu_reconstructed = apply_bps(eu_base, eu_patch)
            if eu_reconstructed != target:
                raise RuntimeError('EU BPS reconstruction differs: ' + name)
            verify_no_rom_leak(eu_patch, eu_base, min_run=32)
            (stage / (name + '-eu.bps')).write_bytes(eu_patch)

            variants[name] = {
                **options,
                'bytes': len(target),
                'sha256': expected,
                'bps_bytes': len(patch),
                'bps_sha256': digest(patch),
                'eu_bps_bytes': len(eu_patch),
                'eu_bps_sha256': digest(eu_patch),
            }
            print('VERIFIED BPS (US+EU)', name, len(patch), '/', len(eu_patch), 'bytes', expected, flush=True)

        run('stock', ['make', '-j' + str(args.jobs)])
        if (work / 'mksc.gba').read_bytes() != base:
            raise RuntimeError('Clean ROM no longer matches its original hash/bytes')

        # Unified 8 MiB Definitive Edition ROM: bundles Enhanced 21 kHz Audio +
        # Original 10.5 kHz Audio, JP & US Sunset Wilds, JP & US Battle Course 2,
        # Retro SNES Battle Arenas, and all runtime-configurable Options.
        presets = [
            ('mksc-definitive', ['--profile', 'definitive'], {
                'kind': 'definitive',
                'boot_ring': False,
                'music': 'normal',
                'sunset_art': 'jp',
                'bc2': 'jp',
                'restored_audio': True,
                'unlock_all': False,
                'ring_consoles': 16,
                'racer_slots': 8,
                'automatic_maps': True,
            }),
        ]
        if args.with_unlock_all:
            presets.append((
                'mksc-definitive-unlock-all',
                ['--profile', 'definitive', '--unlock-all'],
                {
                    'kind': 'definitive',
                    'boot_ring': False,
                    'music': 'normal',
                    'sunset_art': 'jp',
                    'bc2': 'jp',
                    'restored_audio': True,
                    'unlock_all': True,
                    'ring_consoles': 16,
                    'racer_slots': 8,
                    'automatic_maps': True,
                },
            ))
        voice_flags = []
        if args.mk64_usa:
            voice_flags += ['--mk64-usa', str(args.mk64_usa.resolve())]
        if args.mk64_jpn:
            voice_flags += ['--mk64-jpn', str(args.mk64_jpn.resolve())]
        if args.yoshis_story:
            voice_flags += ['--yoshis-story', str(args.yoshis_story.resolve())]

        for name, extra_flags, meta in presets:
            meta = {**meta, 'n64_voices': bool(voice_flags) or (work / 'data/n64-voices').is_dir()}
            command = ['python3', 'tools/ring/build.py', '--jobs', str(args.jobs)] + extra_flags + voice_flags
            run(name, command)
            publish(name, work / 'mksc-ring', meta)

        for path in sorted(stage.rglob('*')):
            if path.is_file():
                files[str(path.relative_to(stage))] = digest(path.read_bytes())

        manifest = {
            'format_version': 2,
            'patch_format': 'BPS1',
            'base_rom_sha1': STOCK_SHA1,
            'base_rom_sha256': digest(base),
            'ring_variant_count': len(variants),
            'agbcc_revision': os.environ.get('AGBCC_REVISION', 'unrecorded local toolchain'),
            'arm_gcc': subprocess.check_output(['arm-none-eabi-gcc', '--version'], text=True).splitlines()[0],
            'variants': variants,
            'files_sha256': files,
            'bps_validation': 'Round-trip CRC32 + SHA-256 verified; zero >=32B literal base-ROM runs',
        }
        (stage / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
        (stage / 'PATCHES.txt').write_text(
            'Apply each .bps patch to the original US Mario Kart: Super Circuit ROM (e.g. with Flips or RomPatcher.js).\n'
            'Base SHA-1: ' + STOCK_SHA1 + '\n'
            'All BPS patches are round-trip CRC32 + SHA-256 verified and scanned to contain zero base-ROM runs.\n'
            'Expected target ROM hashes are recorded in manifest.json.\n'
        )
        with zipfile.ZipFile(stage / 'mksc-bps-patches.zip', 'w', zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(stage.glob('*.bps')) + [stage / 'manifest.json', stage / 'PATCHES.txt']:
                archive.write(path, path.name)
        sums = [(str(p.relative_to(stage)), digest(p.read_bytes())) for p in sorted(stage.rglob('*')) if p.is_file()]
        (stage / 'SHA256SUMS').write_text(''.join(h + '  ' + name + '\n' for name, h in sums))
        for path in stage.iterdir():
            shutil.move(str(path), str(output / path.name))
        print('PASS:', len(variants), 'verified BPS patches. Output:', output, flush=True)


if __name__ == '__main__':
    main()
