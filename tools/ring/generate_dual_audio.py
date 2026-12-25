#!/usr/bin/env python3
"""Generate prefixed restored-audio bank/wave assembly and compacted sample payload
so both Stock and Restored instrument banks coexist inside a single 8 MiB ROM and
can be toggled at runtime.

Reads data/restored-audio/manifest.json, samples.bin, and its 38 generated .s files
without modifying them, emitting:
  - build-ring/restored-samples.bin: compacted WaveData payload (dead unreferenced
    gaps dropped and exact duplicate WaveData deduplicated; all 89 referenced
    WaveData records remain 100% bit-exact and 4-byte aligned)
  - build-ring/restored-samples-map.json: old->new offset map for verification tests
  - build-ring/restored-banks.s:
      * Every exported symbol prefixed with `restored_`
      * References to `wave_080` rewritten to `restored_wave_080`
      * `ring_restoredAudioSamples + <off>` rewritten to compacted offsets
      * Unique per-file local section labels `.LrestoredAudioSection_<idx>`
      * `gRestoredBankRemap[]` table mapping each stock bank pointer to its restored copy
"""
import argparse
import json
from pathlib import Path
import re
import struct

SAMPLE_REF_RE = re.compile(r'ring_restoredAudioSamples(?:\s*\+\s*(0x[0-9a-fA-F]+|\d+))?')


def compact_samples(samples: bytes, refs: set[int]) -> tuple[bytes, dict[int, int]]:
    """Pack only the referenced WaveData spans (merging strict overlaps and
    deduplicating identical spans) while preserving 100% bit-exactness and
    4-byte alignment for every referenced WaveData block."""
    intervals = []
    for off in sorted(refs):
        _typ, _stat, _freq, _loop, size = struct.unpack_from('<HHIII', samples, off)
        end = min(len(samples), off + 16 + size + 1)
        if intervals and off < intervals[-1][1]:
            intervals[-1] = (intervals[-1][0], max(intervals[-1][1], end), intervals[-1][2] + [off])
        else:
            intervals.append((off, end, [off]))

    out = bytearray()
    remap: dict[int, int] = {}
    seen: dict[bytes, int] = {}
    for start, end, offs in intervals:
        raw = samples[start:end]
        if raw in seen:
            base_new = seen[raw]
        else:
            while len(out) & 3:
                out.append(0)
            base_new = len(out)
            seen[raw] = base_new
            out.extend(raw)
        for o in offs:
            remap[o] = base_new + (o - start)
    while len(out) & 3:
        out.append(0)

    # Self-verify every single referenced WaveData block is 100% bit-exact & 4-byte aligned.
    for off in sorted(refs):
        _typ, _stat, _freq, _loop, size = struct.unpack_from('<HHIII', samples, off)
        orig = samples[off:min(len(samples), off + 16 + size + 1)]
        new_off = remap[off]
        assert (new_off & 3) == 0, f'Unaligned compacted WaveData offset 0x{new_off:x} (from 0x{off:x})'
        assert bytes(out[new_off:new_off + len(orig)]) == orig, f'WaveData mismatch at 0x{off:x}'

    return bytes(out), remap


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input-dir', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--samples-output', type=Path, default=None)
    parser.add_argument('--map-output', type=Path, default=None)
    args = parser.parse_args()

    samples_output = args.samples_output or (args.output.parent / 'restored-samples.bin')
    map_output = args.map_output or (args.output.parent / 'restored-samples-map.json')

    manifest = json.loads((args.input_dir / 'manifest.json').read_text())
    changed = manifest['changed_objects']
    raw_samples = (args.input_dir / 'samples.bin').read_bytes()

    # First pass: collect exported symbols and referenced sample offsets.
    exported = set()
    sample_refs: set[int] = set()
    file_texts = []
    for obj in changed:
        s_path = args.input_dir / obj.replace('.o', '.s')
        text = s_path.read_text()
        file_texts.append((obj, text))
        for m in re.finditer(r'^\.global\s+(\S+)', text, re.MULTILINE):
            exported.add(m.group(1))
        for m in SAMPLE_REF_RE.finditer(text):
            sample_refs.add(int(m.group(1), 0) if m.group(1) else 0)

    compacted, remap = compact_samples(raw_samples, sample_refs)

    def rewrite_sample_ref(match: re.Match) -> str:
        old_off = int(match.group(1), 0) if match.group(1) else 0
        new_off = remap[old_off]
        return f'ring_restoredAudioSamples + 0x{new_off:X}'

    out_lines = [
        '@ Auto-generated dual-audio restored banks (Stock + Restored runtime toggle).',
        '.section .rodata',
        '.balign 4',
    ]
    bank_pairs = []

    for idx, (obj, text) in enumerate(file_texts):
        local_sec = f'.LrestoredAudioSection_{idx}'
        out_lines.append(f'@ --- {obj} ---')
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith('.section '):
                out_lines.append('.section .rodata')
                continue
            if stripped == '.LrestoredAudioSection:':
                out_lines.append(f'{local_sec}:')
                continue
            if '.LrestoredAudioSection' in line:
                line = line.replace('.LrestoredAudioSection', local_sec)
            if 'ring_restoredAudioSamples' in line:
                line = SAMPLE_REF_RE.sub(rewrite_sample_ref, line)
            m_glob = re.match(r'^(\s*)\.global\s+(\S+)$', line)
            if m_glob:
                sym = m_glob.group(2)
                out_lines.append(f'{m_glob.group(1)}.global restored_{sym}')
                if '/bank/' in obj and sym.startswith('bank_'):
                    bank_pairs.append((sym, f'restored_{sym}'))
                continue
            m_lbl = re.match(r'^(\s*)([A-Za-z_][A-Za-z0-9_]*):$', line)
            if m_lbl and m_lbl.group(2) in exported:
                out_lines.append(f'{m_lbl.group(1)}restored_{m_lbl.group(2)}:')
                continue
            m_ref = re.match(r'^(\s*\.4byte\s+)([A-Za-z_][A-Za-z0-9_]*)(.*)$', line)
            if m_ref and m_ref.group(2) in exported:
                out_lines.append(f'{m_ref.group(1)}restored_{m_ref.group(2)}{m_ref.group(3)}')
                continue
            out_lines.append(line)

    out_lines += [
        '.section .rodata',
        '.balign 4',
        '.global gRestoredBankRemap',
        'gRestoredBankRemap:',
    ]
    for stock_sym, rest_sym in bank_pairs:
        out_lines.append(f'    .4byte {stock_sym}, {rest_sym}')
    out_lines += [
        '.global gRestoredBankRemapCount',
        'gRestoredBankRemapCount:',
        f'    .4byte {len(bank_pairs)}',
    ]

    args.output.parent.mkdir(parents=True, exist_ok=True)
    if not samples_output.exists() or samples_output.read_bytes() != compacted:
        samples_output.write_bytes(compacted)
    map_text = json.dumps({f'0x{k:X}': f'0x{v:X}' for k, v in sorted(remap.items())}, indent=2) + '\n'
    if not map_output.exists() or map_output.read_text() != map_text:
        map_output.write_text(map_text)
    new_text = '\n'.join(out_lines) + '\n'
    if not args.output.exists() or args.output.read_text() != new_text:
        args.output.write_text(new_text)
    print(
        f'Generated dual-audio table: {len(bank_pairs)} bank pairs, {len(exported)} prefixed symbols; '
        f'compacted samples {len(raw_samples)} B -> {len(compacted)} B '
        f'(saved {len(raw_samples) - len(compacted)} B across {len(sample_refs)} WaveData entries)'
    )


if __name__ == '__main__':
    main()
