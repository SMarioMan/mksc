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
import math
from pathlib import Path
import re
import struct
import subprocess
import tempfile

SAMPLE_REF_RE = re.compile(r'ring_restoredAudioSamples(?:\s*\+\s*(0x[0-9a-fA-F]+|\d+))?')

RESAMPLER_C = r'''
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <math.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

static double lanczos6(double x) {
    if (x == 0.0) return 1.0;
    double ax = fabs(x);
    if (ax >= 6.0) return 0.0;
    double px = M_PI * x;
    return (sin(px) / px) * (sin(px / 6.0) / (px / 6.0));
}

int main(int argc, char** argv) {
    /* argv: <in.pcm8> <out.pcm8> <in_len> <out_len> <loop_flag> <in_loop> */
    if (argc < 7) return 2;
    int in_len = atoi(argv[3]);
    int out_len = atoi(argv[4]);
    int looped = atoi(argv[5]);
    int in_loop = atoi(argv[6]);
    if (in_len <= 0 || out_len <= 0) return 3;

    FILE* fi = fopen(argv[1], "rb");
    if (!fi) return 4;
    int8_t* src = (int8_t*)malloc((size_t)in_len);
    if (!src) { fclose(fi); return 5; }
    size_t nr = fread(src, 1, (size_t)in_len, fi);
    fclose(fi);
    for (size_t i = nr; i < (size_t)in_len; i++) src[i] = 0;

    int8_t* dst = (int8_t*)malloc((size_t)out_len);
    if (!dst) { free(src); return 5; }

    double ratio = (double)in_len / (double)out_len; /* > 1.0 when downsampling */
    double filter_scale = (ratio > 1.0) ? (1.0 / ratio) : 1.0;
    double support = 6.0 / filter_scale;
    int loop_span = (looped && in_loop >= 0 && in_loop < in_len) ? (in_len - in_loop) : 0;

    for (int i = 0; i < out_len; i++) {
        double center = ((double)i + 0.5) * ratio - 0.5;
        int j0 = (int)floor(center - support);
        int j1 = (int)ceil(center + support);
        double acc = 0.0, wsum = 0.0;
        for (int j = j0; j <= j1; j++) {
            double w = lanczos6((center - (double)j) * filter_scale);
            if (w == 0.0) continue;
            int idx = j;
            if (idx < 0) {
                idx = 0;
            } else if (idx >= in_len) {
                if (loop_span > 0) {
                    idx = in_loop + ((idx - in_loop) % loop_span);
                } else {
                    idx = in_len - 1;
                }
            }
            acc += (double)src[idx] * w;
            wsum += w;
        }
        double v = (wsum != 0.0) ? (acc / wsum) : 0.0;
        int iv = (int)lrint(v);
        if (iv > 127) iv = 127;
        if (iv < -128) iv = -128;
        dst[i] = (int8_t)iv;
    }

    FILE* fo = fopen(argv[2], "wb");
    if (!fo) { free(src); free(dst); return 6; }
    fwrite(dst, 1, (size_t)out_len, fo);
    fclose(fo);
    free(src);
    free(dst);
    return 0;
}
'''


def sanitize_oneshot_pcm(pcm: bytes) -> bytes:
    """Strip trailing header-overshoot metadata spikes (e.g. -111, 2 from the
    next WaveData header in the restored-audio IPS) and apply a short cosine
    fade-out if the sample ends on a non-zero DC offset, preventing end-of-sample
    clicks during playback and Lanczos-6 resampling."""
    n = len(pcm)
    if n < 16:
        return pcm
    vals = list(struct.unpack(f'<{n}b', pcm))

    # 1. Detect a quiet run (>=8 samples with |x| <= 2) inside the last 64 bytes
    #    followed by a sudden header/metadata spike (|x| >= 10), and zero from
    #    the spike onward.
    win_start = max(0, n - 64)
    quiet = 0
    for i in range(win_start, n):
        if abs(vals[i]) <= 2:
            quiet += 1
        else:
            if quiet >= 8 and abs(vals[i]) >= 10:
                for j in range(i, n):
                    vals[j] = 0
                break
            quiet = 0

    # 2. If the sample still ends on a non-zero DC offset (|last| > 1), apply a
    #    smooth 32-sample raised-cosine fade-out to 0 so the channel stops cleanly.
    if abs(vals[-1]) > 1:
        fade_len = min(32, n)
        start = n - fade_len
        for k in range(fade_len):
            w = 0.5 * (1.0 + math.cos(math.pi * (k + 1) / fade_len))
            vals[start + k] = int(round(vals[start + k] * w))
        vals[-1] = 0

    return struct.pack(f'<{n}b', *vals)


def resample_samples(samples: bytes, refs: set[int], max_rate: int) -> tuple[bytes, dict[int, int]]:
    """Resample every referenced WaveData block whose base rate exceeds max_rate
    using a band-limited Lanczos-6 anti-aliasing filter (wrapping cleanly across
    MP2000 loop seams) and deduplicate identical WaveData blocks."""
    out = bytearray()
    remap: dict[int, int] = {}
    seen: dict[bytes, int] = {}

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        c_path = td_path / 'resamp.c'
        bin_path = td_path / 'resamp'
        c_path.write_text(RESAMPLER_C)
        subprocess.run(['gcc', '-O2', str(c_path), '-lm', '-o', str(bin_path)], check=True)

        in_pcm_path = td_path / 'in.pcm'
        out_pcm_path = td_path / 'out.pcm'

        for off in sorted(refs):
            typ, stat, freq, loop, size = struct.unpack_from('<HHIII', samples, off)
            orig_rate = freq / 1024.0
            pcm = samples[off + 16:min(len(samples), off + 16 + size)]
            if len(pcm) < size:
                pcm = pcm + bytes(size - len(pcm))

            looped = 1 if (stat & 0x4000) else 0
            if max_rate > 0 and orig_rate > max_rate and size > 1:
                if not looped:
                    pcm = sanitize_oneshot_pcm(pcm)
                ratio = max_rate / orig_rate
                new_freq = int(round(max_rate * 1024))
                new_size = max(1, int(round(size * ratio)))
                new_loop = min(new_size - 1, int(round(loop * ratio))) if looped else 0
                in_pcm_path.write_bytes(pcm)
                subprocess.run([
                    str(bin_path), str(in_pcm_path), str(out_pcm_path),
                    str(size), str(new_size), str(looped), str(loop),
                ], check=True)
                new_pcm = out_pcm_path.read_bytes()
                if not looped:
                    new_pcm = sanitize_oneshot_pcm(new_pcm)
                guard = new_pcm[new_loop:new_loop + 1] if looped else b'\x00'
                wave_block = struct.pack('<HHIII', typ, stat, new_freq, new_loop, new_size) + new_pcm + guard
            else:
                orig_end = min(len(samples), off + 16 + size + 1)
                wave_block = samples[off:orig_end]

            if wave_block in seen:
                remap[off] = seen[wave_block]
            else:
                while len(out) & 3:
                    out.append(0)
                new_off = len(out)
                seen[wave_block] = new_off
                out.extend(wave_block)
                remap[off] = new_off

    while len(out) & 3:
        out.append(0)
    return bytes(out), remap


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
    parser.add_argument('--max-rate', type=int, default=0,
                        help='If >0, Lanczos-6 downsample WaveData exceeding this Hz rate (e.g. 26280)')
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

    if args.max_rate > 0:
        compacted, remap = resample_samples(raw_samples, sample_refs, args.max_rate)
    else:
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
