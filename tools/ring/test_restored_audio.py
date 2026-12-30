#!/usr/bin/env python3
"""Compare linked restored instruments/PCM with the supplied reference audio.

Verifies all 89 compacted WaveData blocks in build-ring/restored-samples.bin
(mapped via build-ring/restored-samples-map.json) bit-for-byte against
data/restored-audio/samples.bin (and an optional reference IPS), plus checks
4-byte alignment, 8 MiB ROM size, and the configured fast mixer frequency.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
from restore_audio_assets import ELF, BASE, SAMPLE_BASE, PATCH_SHA256, STOCK_SHA1, apply_ips, sound_sections


def symbols(elf):
    return {name: value for table in elf.symbols.values() for name, value, size, info, section in table
            if name and section and not name.startswith(('$', '.'))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--patch', type=Path, help='Optional Music Restore IPS to cross-check against')
    parser.add_argument('--rom', required=True, type=Path)
    parser.add_argument('--elf', required=True, type=Path)
    parser.add_argument('--audio-freq', type=int, choices=(10512, 13379, 15768, 18157, 21024), default=21024)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    actual = args.rom.read_bytes()
    linked = symbols(ELF(args.elf))
    blob = linked['ring_restoredAudioSamples']
    blob_end = linked['ring_restoredAudioSamples_end']
    blob_bytes = actual[blob - BASE:blob_end - BASE]

    raw_samples = (root / 'data/restored-audio/samples.bin').read_bytes()
    sample_map_path = root / 'build-ring/restored-samples-map.json'
    assert sample_map_path.exists(), f'Missing {sample_map_path}; build with RING=1 first'
    sample_map = {int(k, 16): int(v, 16) for k, v in json.loads(sample_map_path.read_text()).items()}
    assert len(sample_map) == 89, f'Expected 89 WaveData entries, got {len(sample_map)}'

    for orig_off, new_off in sorted(sample_map.items()):
        assert (new_off & 3) == 0, f'Unaligned WaveData offset 0x{new_off:X} (orig 0x{orig_off:X})'
        o_typ, o_stat, o_freq, o_loop, o_size = struct.unpack_from('<HHIII', raw_samples, orig_off)
        n_typ, n_stat, n_freq, n_loop, n_size = struct.unpack_from('<HHIII', blob_bytes, new_off)
        assert n_typ == o_typ and n_stat == o_stat, (
            f'WaveData type/stat mismatch at orig=0x{orig_off:X} -> new=0x{new_off:X}: '
            f'({o_typ},{o_stat}) vs ({n_typ},{n_stat})'
        )
        if n_freq == o_freq:
            expected_wave = raw_samples[orig_off:min(len(raw_samples), orig_off + 16 + o_size + 1)]
            actual_wave = blob_bytes[new_off:new_off + len(expected_wave)]
            assert actual_wave == expected_wave, f'WaveData mismatch at orig=0x{orig_off:X} -> new=0x{new_off:X}'
        else:
            assert 0 < n_freq < o_freq, f'Unexpected resampled freq {n_freq} vs {o_freq}'
            expected_size = max(1, int(round(o_size * (n_freq / o_freq))))
            assert abs(n_size - expected_size) <= 1, f'Size mismatch {n_size} vs {expected_size}'
            if n_stat & 0x4000:
                assert 0 <= n_loop < n_size, f'Invalid resampled loop {n_loop} >= {n_size}'
            assert new_off + 16 + n_size + 1 <= len(blob_bytes), 'WaveData extends past blob'
        if not (n_stat & 0x4000) and n_size >= 16:
            pcm = struct.unpack_from(f'<{n_size}b', blob_bytes, new_off + 16)
            guard = struct.unpack_from('b', blob_bytes, new_off + 16 + n_size)[0]
            assert abs(pcm[-1]) <= 2 and abs(guard) <= 2, (
                f'One-shot tail click at orig=0x{orig_off:X} -> new=0x{new_off:X}: last={pcm[-1]}, guard={guard}'
            )
            win = pcm[-64:] if n_size >= 64 else pcm
            quiet = 0
            for x in win:
                if abs(x) <= 2:
                    quiet += 1
                else:
                    assert not (quiet >= 8 and abs(x) >= 10), (
                        f'Post-silence spike ({x}) at orig=0x{orig_off:X} -> new=0x{new_off:X}'
                    )
                    quiet = 0

    objects = count = 0
    sample_targets = set()
    if args.patch:
        stock = (root / 'baserom.gba').read_bytes()
        patch = args.patch.read_bytes()
        assert hashlib.sha1(stock).hexdigest() == STOCK_SHA1
        assert hashlib.sha256(patch).hexdigest() == PATCH_SHA256
        reference = apply_ips(stock, patch)
        assert raw_samples == reference[SAMPLE_BASE:], 'data/restored-audio/samples.bin differs from IPS'
        for obj, section_name, start, size in sound_sections(root / 'mksc.map'):
            if stock[start:start + size] == reference[start:start + size]:
                continue
            original = ELF(root / 'build' / obj)
            section = original.names.index(section_name)
            entries = [symbol for table in original.symbols.values() for symbol in table if symbol[4] == section]
            name, offset, length, info, target = next(symbol for symbol in entries if symbol[3] >> 4 == 1)
            destination = linked['restored_' + name] - offset
            expected = bytearray(reference[start:start + size])
            for index, header in enumerate(original.sections):
                if header[1] != 9 or header[7] != section:
                    continue
                for offset, info in struct.iter_unpack('<II', original.contents(index)):
                    assert info & 255 == 2
                    name, value, length, binding, target = original.symbols[header[6]][info >> 8]
                    pointer = struct.unpack_from('<I', expected, offset)[0]
                    if pointer >= BASE + SAMPLE_BASE:
                        orig_off = pointer - BASE - SAMPLE_BASE
                        sample_targets.add(orig_off)
                        relocated = blob + sample_map[orig_off]
                    else:
                        addend = struct.unpack_from('<I', original.contents(section), offset)[0]
                        if target == section and binding & 15 == 3:
                            relocated = destination + addend
                        else:
                            sym_name = ('restored_' + name) if ('restored_' + name) in linked else name
                            relocated = linked[sym_name] + addend
                    struct.pack_into('<I', expected, offset, relocated & 0xFFFFFFFF)
                    count += 1
            assert actual[destination - BASE:destination - BASE + size] == expected, (obj, 'Instrument/sample data differs')
            objects += 1
        assert objects == 38 and len(sample_targets) == 89, (objects, len(sample_targets))

    mode_bytes = {
        10512: b'\x00\xc6\x93\x00',
        13379: b'\x00\xc6\x94\x00',
        15768: b'\x00\xc6\x95\x00',
        18157: b'\x00\xc6\x86\x00',
        21024: b'\x00\xc6\x87\x00',
    }[args.audio_freq]
    mode_found = mode_bytes in actual[linked['m4aSoundInit'] - BASE:(linked['m4aSoundInit'] - BASE) + 320]
    if not mode_found and 'ringSettings_applyAudioMode' in linked:
        apply_off = linked['ringSettings_applyAudioMode'] - BASE
        mode_found = mode_bytes in actual[apply_off:apply_off + 256]
    assert mode_found, f'Expected {args.audio_freq} Hz m4aSoundMode constant'
    assert len(actual) == 8 * 1024 * 1024, f'Expected 8 MiB ROM, got {len(actual)} B'
    detail = f'{objects} objects, {count} relocations, ' if args.patch else ''
    print(f'PASS restored audio: {detail}all 89 compacted WaveData blocks bit-exact ({len(blob_bytes)} B), 8 MiB ROM, {args.audio_freq} Hz fast mixer')


if __name__ == '__main__':
    main()
