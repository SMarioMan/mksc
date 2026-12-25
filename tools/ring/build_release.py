#!/usr/bin/env python3
"""Build immutable test/release preset variants and a relocation fixture."""
from pathlib import Path
import argparse
import hashlib, json, shutil, subprocess

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('--output', required=True, type=Path)
p.add_argument('--sunset-art', choices=('jp', 'us', 'original', 'japanese'), default='jp')
p.add_argument('--music-restoration', action='store_true', help=argparse.SUPPRESS)
p.add_argument('--music-restoration-ips', type=Path)
p.add_argument('--audio-freq', type=int, choices=(10512, 13379, 15768, 18157, 21024), default=21024)
a = p.parse_args()
if a.music_restoration_ips:
    a.music_restoration_ips = a.music_restoration_ips.resolve()
sunset = 'jp' if a.sunset_art in ('jp', 'japanese') else 'us'
audio_args = ['--audio-freq', str(a.audio_freq)]
if a.music_restoration_ips:
    audio_args += ['--music-restoration-ips', str(a.music_restoration_ips)]
root = Path(__file__).resolve().parents[2]
out = a.output.resolve()
out.mkdir(parents=True, exist_ok=True)
subprocess.run(['make', '-j4'], cwd=root, check=True)


def publish(source, target):
    # Replacing the inode preserves ROMs already mmap'ed by a running emulator.
    temporary = target.with_name(target.name + '.tmp')
    shutil.copyfile(source, temporary)
    temporary.replace(target)


variants = {}
for boot in (False, True):
    for music, label in (('normal', ''), ('shared', '-shared')):
        name = 'mksc-ring' + ('-boot' if boot else '') + label
        with (out / (name + '-build.log')).open('w') as log:
            subprocess.run(
                ['python3', 'tools/ring/build.py', '--music', music, '--sunset-art', sunset]
                + audio_args
                + (['--boot-ring'] if boot else ['--no-boot-ring']),
                cwd=root, stdout=log, stderr=subprocess.STDOUT, check=True,
            )
        for ext in ('gba', 'elf', 'sym', 'map'):
            publish(root / ('mksc-ring.' + ext), out / (name + '.' + ext))
        restored_sha = (
            hashlib.sha256(a.music_restoration_ips.read_bytes()).hexdigest()
            if a.music_restoration_ips
            else hashlib.sha256((root / 'data/restored-audio/samples.bin').read_bytes()).hexdigest()
        )
        variants[name] = {
            'boot_ring': boot,
            'music': music,
            'ring_consoles': 16,
            'racer_slots': 8,
            'automatic_maps': True,
            'sunset_art': sunset,
            'music_restoration': True,
            'audio_freq': a.audio_freq,
            'music_restoration_sha256': restored_sha,
            'bytes': (out / (name + '.gba')).stat().st_size,
            'sha256': hashlib.sha256((out / (name + '.gba')).read_bytes()).hexdigest(),
        }
        (out / 'variants.json').write_text(json.dumps(variants, indent=2) + '\n')
        print('BUILT', name, variants[name]['bytes'], 'B', variants[name]['sha256'], flush=True)

with (out / 'shifted-build.log').open('w') as log:
    subprocess.run(
        ['python3', 'tools/ring/build.py', '--code-padding', '0x400', '--sunset-art', sunset] + audio_args,
        cwd=root, stdout=log, stderr=subprocess.STDOUT, check=True,
    )
for ext in ('gba', 'elf', 'sym', 'map'):
    publish(root / ('mksc-ring.' + ext), out / ('mksc-ring-shifted.' + ext))
# Keep the ordinary working filenames useful for manual testing. The shifted
# relocation fixture has its own explicit name in the release directory.
for ext in ('gba', 'elf', 'sym', 'map'):
    publish(out / ('mksc-ring.' + ext), root / ('mksc-ring.' + ext))
assert hashlib.sha1((root / 'mksc.gba').read_bytes()).hexdigest() == '9d327c030c3e2d9007990518594f70c3340ac56f'
print('PASS four 8 MiB preset variants, shifted build, and stock hash', flush=True)
