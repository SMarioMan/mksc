#!/usr/bin/env python3
"""Extract authentic N64 US/JP character voice banks and upgraded MK64 SFX stems
from Mario Kart 64 ROMs for Mario Kart: Super Circuit Definitive Edition.

Decodes Nintendo N64 VADPCM Bank 0 samples from MK64 USA and MK64 Japan using:
  - Character-verified 1:1 voice mapping for bank_013 (Mario, Luigi, Peach,
    Toad, Wario, Yoshi, Bowser; DK stays stock because MKSC uses DK64 voices
    absent from MK64, and bank_044 V20..V27 stay stock because they are horns).
  - Authentic MK64 playback rates (~16,065 Hz = 32000 * 0.5970 * 2^(-3/12) for
    voices played at A3 in Audio64, fixing the +3-semitone chipmunk bug).
  - High-correlation MK64 SFX stems for low-rate bank_044 and bank_045 entries
    with loop-aware resampling and independent SFX QUALITY runtime toggling.
  - Band-limited Lanczos-6 resampling to 18,157 Hz 8-bit signed PCM.
  - Per-clip RMS loudness matching to stock GBA levels with soft-knee limiting
    so enhanced voices and SFX sit seamlessly in the original game mix.
"""
import argparse
import math
from pathlib import Path
import struct
import subprocess
import tempfile
import wave
import zipfile

TARGET_RATE = 18157

# Verified bank_013 character voice mapping:
# (gba_inst, mk64_inst, src_rate_hz, target_rms, jp_diff, label)
# Notes:
#   - src_rate_hz is acoustically verified against stock mksc.gba via pitch sweep.
#   - target_rms is the measured stock GBA RMS (out of 127) for each wave.
#   - DK (V26, V28, V29) is intentionally omitted (MKSC uses DK64 voices, not MK64).
VOICE_MAP = [
    # Mario (identical in US & JP)
    ( 1,  12, 16065.0, 23.9, False, 'mario_cheer'),
    ( 3,  11, 17020.0, 21.5, False, 'mario_select'),
    ( 4,   7, 17020.0, 28.1, False, 'mario_hit'),
    # Luigi (US Charles Martinet vs JP Julien Bardakoff)
    ( 6,  14, 16065.0, 26.1, True,  'luigi_cheer'),
    ( 7,  20, 16065.0, 31.8, True,  'luigi_select'),
    ( 9,  18, 17020.0, 17.9, True,  'luigi_hit'),
    # Peach (US Leslie Swan vs JP Asako Kozuki) -- bank_013 V11..V14
    (11,  60, 16065.0, 32.4, True,  'peach_cheer'),
    (12,  59, 16065.0, 25.4, True,  'peach_select'),
    (13,  65, 16065.0, 36.0, True,  'peach_hit2'),
    (14,  58, 16065.0, 34.0, True,  'peach_hit1'),
    # Toad (US Isaac Marshall vs JP Tomoko Maruno) -- bank_013 V16..V19
    (16,  31, 16065.0, 26.4, True,  'toad_cheer'),
    (17,  38, 15163.0, 24.2, True,  'toad_select'),
    (18,  34, 16065.0, 30.2, True,  'toad_hit2'),
    (19,  35, 16065.0, 18.0, True,  'toad_hit1'),
    # Wario (US Charles Martinet vs JP Thomas Spindler) -- bank_013 V21..V24
    (21,  50, 15163.0, 27.7, True,  'wario_cheer'),
    (22,  51, 16065.0, 16.9, True,  'wario_select'),
    (24,  54, 15163.0, 34.9, True,  'wario_hit'),
    # Yoshi (identical in US & JP) -- bank_013 V30
    (30,  25, 16065.0, 29.5, False, 'yoshi_voice'),
    # Bowser (identical in US & JP) -- bank_013 V35
    (35,  27, 16065.0, 25.8, False, 'bowser_voice'),
]

# Verified MK64 Bank 0 SFX upgrades for low-rate bank_044 (bank_idx=1) and
# bank_045 (bank_idx=2) entries (all corr >= 0.73, loop-matched, RMS-matched):
# (bank_idx, gba_inst, mk64_inst, src_rate_hz, target_rms, want_loop, label)
SFX_MAP = [
    # bank_044 SFX stems
    (1, 30, 89, 20240.0, 24.7, True,  'b44_v30_loop'),
    (1, 62, 95, 30204.0, 17.8, False, 'b44_v62_hit'),
    (1, 82, 72, 15163.0, 27.4, False, 'b44_v82_pop'),
    (1, 84, 95, 38055.0, 16.4, False, 'b44_v84_spark'),
    (1, 85, 72, 21444.0, 20.0, False, 'b44_v85_bounce'),
    (1, 89, 95, 22627.0, 28.6, False, 'b44_v89_crash'),
    # bank_045 SFX stems (all stock 7.8-8.0 kHz)
    (2, 12, 73, 45255.0, 32.6, True,  'b45_v12_loop'),
    (2, 14, 72, 27018.0, 21.4, False, 'b45_v14_pop'),
    (2, 15, 71, 13509.0, 37.8, False, 'b45_v15_boom'),
]

DECODER_C = r'''
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <math.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

static uint16_t rd16be(const uint8_t* p) { return ((uint16_t)p[0] << 8) | p[1]; }
static int16_t rds16be(const uint8_t* p) { return (int16_t)rd16be(p); }
static uint32_t rd32be(const uint8_t* p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3];
}
static int16_t clamp16(int32_t v) { return v > 32767 ? 32767 : (v < -32768 ? -32768 : (int16_t)v); }

static double lanczos6(double x) {
    if (x == 0.0) return 1.0;
    double ax = fabs(x);
    if (ax >= 6.0) return 0.0;
    double px = M_PI * x;
    return (sin(px) / px) * (sin(px / 6.0) / (px / 6.0));
}

static int16_t* decode_vadpcm(const uint8_t* tbl, uint32_t tbl_len, const uint8_t* book_ptr, int nsamples) {
    int order = (int)rd32be(book_ptr), npred = (int)rd32be(book_ptr + 4);
    if (order != 2 || npred <= 0 || npred > 16 || nsamples <= 0 || nsamples > 250000) return NULL;
    int16_t book[16][2][8];
    const uint8_t* bp = book_ptr + 8;
    for (int p = 0; p < npred; p++)
        for (int o = 0; o < 2; o++)
            for (int i = 0; i < 8; i++) { book[p][o][i] = rds16be(bp); bp += 2; }
    int nframes = (nsamples + 15) / 16;
    if ((uint32_t)(nframes * 9) > tbl_len) nframes = tbl_len / 9;
    int16_t* out = calloc((size_t)nframes * 16, sizeof(int16_t));
    int32_t state[16] = {0};
    for (int f = 0; f < nframes; f++) {
        const uint8_t* fp = tbl + f * 9;
        uint8_t hdr = fp[0];
        int scale = 1 << ((hdr >> 4) & 0xF), opt = hdr & 0xF;
        if (opt >= npred) opt = 0;
        int32_t in[16];
        for (int j = 0; j < 8; j++) {
            uint8_t b = fp[1 + j];
            int hi = (b >> 4) & 0xF, lo = b & 0xF;
            in[j*2] = (hi >= 8 ? hi - 16 : hi) * scale;
            in[j*2+1] = (lo >= 8 ? lo - 16 : lo) * scale;
        }
        for (int sub = 0; sub < 2; sub++) {
            int32_t s0 = state[14], s1 = state[15];
            int32_t* inp = in + sub * 8;
            for (int i = 0; i < 8; i++) {
                int32_t acc = (inp[i] << 11) + s0 * book[opt][0][i] + s1 * book[opt][1][i];
                for (int j = 0; j < i; j++) acc += inp[j] * book[opt][1][i - 1 - j];
                state[8 + i] = clamp16((acc + 1024) >> 11);
            }
            for (int i = 0; i < 8; i++) { state[i] = state[8 + i]; out[f*16 + sub*8 + i] = (int16_t)state[8 + i]; }
            state[14] = state[6]; state[15] = state[7];
        }
    }
    return out;
}

static double soft_limit(double v, double knee, double ceil_v) {
    double av = fabs(v);
    if (av <= knee) return v;
    double over = (av - knee) / (ceil_v - knee);
    double shaped = knee + (ceil_v - knee) * tanh(over);
    return (v < 0.0) ? -shaped : shaped;
}

int main(int argc, char** argv) {
    /* argv: <rom.z64> <ctl_hex> <tbl_hex> <inst> <src_rate> <dst_rate> <target_rms> <want_loop> <out_pcm8> */
    if (argc < 10) return 2;
    FILE* f = fopen(argv[1], "rb");
    if (!f) return 3;
    fseek(f, 0, SEEK_END); size_t sz = ftell(f); rewind(f);
    uint8_t* rom = malloc(sz);
    size_t _r = fread(rom, 1, sz, f); (void)_r; fclose(f);

    uint32_t ctl_off = (uint32_t)strtoul(argv[2], NULL, 0);
    uint32_t tbl_off = (uint32_t)strtoul(argv[3], NULL, 0);
    uint32_t inst = (uint32_t)strtoul(argv[4], NULL, 0);
    double src_rate = atof(argv[5]);
    double dst_rate = atof(argv[6]);
    double target_rms = atof(argv[7]);
    int want_loop = atoi(argv[8]);

    uint32_t co = rd32be(rom + ctl_off + 4), to = rd32be(rom + tbl_off + 4), tl = rd32be(rom + tbl_off + 8);
    const uint8_t* bank = rom + ctl_off + co;
    const uint8_t* base = bank + 16;
    const uint8_t* tbl_base = rom + tbl_off + to;
    uint32_t ioff = rd32be(base + 4 + inst * 4);
    uint32_t s1 = rd32be(base + ioff + 16);
    uint32_t addr = rd32be(base + s1 + 4), loop_off = rd32be(base + s1 + 8), book_off = rd32be(base + s1 + 12);
    uint32_t lstart = rd32be(base + loop_off + 0);
    uint32_t nsamp = rd32be(base + loop_off + 4);
    uint32_t lcount = rd32be(base + loop_off + 8);

    int16_t* pcm = decode_vadpcm(tbl_base + addr, tl - addr, base + book_off, (int)nsamp);
    if (!pcm) return 4;

    int peak = 1;
    for (uint32_t i = 0; i < nsamp; i++) { int a = abs(pcm[i]); if (a > peak) peak = a; }

    int looped = (want_loop && lcount != 0 && lstart < nsamp);
    int start = 0, end = (int)nsamp;
    if (!looped) {
        while (end > 256 && abs(pcm[end - 1]) < peak / 64) end--;
        while (start < end - 256 && abs(pcm[start]) < peak / 64) start++;
    }
    int span = end - start;
    int out_n = (int)lrint((double)span * dst_rate / src_rate);
    if (out_n < 64) out_n = 64;
    int out_loop = looped ? (int)lrint((double)lstart * dst_rate / src_rate) : 0;
    if (out_loop >= out_n) out_loop = 0;

    /* Lanczos-6 band-limited resampling into float buffer */
    double* tmp = malloc((size_t)out_n * sizeof(double));
    double ratio = (double)span / (double)out_n;
    double filter_scale = (ratio > 1.0) ? (1.0 / ratio) : 1.0;
    double support = 6.0 / filter_scale;
    int loop_span = looped ? (end - (int)lstart) : 0;

    double sum_sq = 0.0;
    for (int i = 0; i < out_n; i++) {
        double center = start + ((double)i + 0.5) * ratio - 0.5;
        int j0 = (int)floor(center - support);
        int j1 = (int)ceil(center + support);
        double acc = 0.0, wsum = 0.0;
        for (int j = j0; j <= j1; j++) {
            double w = lanczos6((center - (double)j) * filter_scale);
            if (w == 0.0) continue;
            int idx = j;
            if (idx < start) idx = start;
            else if (idx >= end) {
                if (loop_span > 0) idx = (int)lstart + ((idx - (int)lstart) % loop_span);
                else idx = end - 1;
            }
            acc += (double)pcm[idx] * w;
            wsum += w;
        }
        double v = (wsum != 0.0) ? (acc / wsum) : 0.0;
        tmp[i] = v;
        sum_sq += v * v;
    }

    /* RMS-matched gain with soft-knee limiting so peaks never hard-clip */
    double rms = sqrt(sum_sq / (double)out_n);
    double gain = (rms > 1e-6) ? (target_rms / rms) : (100.0 / (double)peak);
    /* Allow gentle soft-knee peak compression for high-crest-factor N64 clips */
    double max_gain = 320.0 / (double)peak;
    if (gain > max_gain) gain = max_gain;

    int8_t* out8 = malloc((size_t)out_n + 4);
    for (int i = 0; i < out_n; i++) {
        double v = soft_limit(tmp[i] * gain, 96.0, 125.0);
        int iv = (int)lrint(v);
        if (iv > 126) iv = 126;
        if (iv < -126) iv = -126;
        out8[i] = (int8_t)iv;
    }

    FILE* of = fopen(argv[9], "wb");
    fwrite(out8, 1, (size_t)out_n, of);
    fclose(of);

    /* Print loop metadata to stdout: "<looped> <out_loop> <out_n>" */
    printf("%d %d %d\n", looped, out_loop, out_n);

    free(tmp); free(out8); free(pcm); free(rom);
    return 0;
}
'''


def read_rom_or_zip(path: Path, tmpdir: Path, name: str) -> Path:
    if path.suffix.lower() == '.zip':
        out = tmpdir / name
        with zipfile.ZipFile(path) as zf:
            out.write_bytes(zf.read(zf.namelist()[0]))
        return out
    return path


def emit_cloned_bank(src_path: Path, sym_name: str, replacements: dict) -> list:
    """Clone a sound/bank/bank_XXX.s file, replacing .word wave_XXX on matched indices."""
    lines = src_path.read_text().splitlines()
    out = [
        '.balign 4',
        f'.global {sym_name}',
        f'{sym_name}:',
    ]
    cur_voice = -1
    in_body = False
    for line in lines:
        s = line.strip()
        if s.startswith('@**************** Voice '):
            in_body = True
            cur_voice = int(s.split()[2])
            out.append(line)
            continue
        if not in_body:
            continue
        if s == '.end':
            continue
        if cur_voice in replacements and s.startswith('.word'):
            out.append(f'\t.word\tring_n64VoiceSamples + {replacements[cur_voice]}')
        else:
            out.append(line)
    out.append('')
    return out


def write_wav_s8(path: Path, pcm8: bytes, rate: int):
    path.parent.mkdir(parents=True, exist_ok=True)
    # Convert signed 8-bit PCM to 16-bit signed PCM for clean universal WAV playback
    samples = struct.unpack(f'<{len(pcm8)}b', pcm8)
    pcm16 = struct.pack(f'<{len(samples)}h', *(s * 256 for s in samples))
    with wave.open(str(path), 'wb') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm16)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mk64-usa', type=Path, required=True)
    ap.add_argument('--mk64-jpn', type=Path, required=True)
    ap.add_argument('--bank0', type=Path, default=Path('sound/bank/bank_013.s'))
    ap.add_argument('--bank1', type=Path, default=Path('sound/bank/bank_044.s'))
    ap.add_argument('--bank2', type=Path, default=Path('sound/bank/bank_045.s'))
    ap.add_argument('--out-bin', type=Path, required=True)
    ap.add_argument('--out-asm', type=Path, required=True)
    ap.add_argument('--export-wavs', type=Path, default=None,
                    help='Optional directory to write comparison WAVs for listening audit')
    args = ap.parse_args()

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        dec_c = td_path / 'dec.c'
        dec_bin = td_path / 'dec'
        dec_c.write_text(DECODER_C)
        subprocess.run(['gcc', '-O2', str(dec_c), '-lm', '-o', str(dec_bin)], check=True)

        usa_rom = read_rom_or_zip(args.mk64_usa, td_path, 'mk64_usa.z64')
        jpn_rom = read_rom_or_zip(args.mk64_jpn, td_path, 'mk64_jpn.z64')

        blob = bytearray()
        voice_offsets = {}
        sfx_offsets = {1: {}, 2: {}}
        max_rms_err_db = 0.0

        def append_wave(pcm8: bytes, looped: int, loop_start: int) -> int:
            while len(blob) & 3:
                blob.append(0)
            off = len(blob)
            stat = 0x4000 if looped else 0
            ls = loop_start if looped else 0
            # GBA MP2000 WaveData header: u16 type=0, u16 status, u32 freq=(rate<<10), u32 loopStart, u32 size
            blob.extend(struct.pack('<HHIII', 0, stat, TARGET_RATE << 10, ls, len(pcm8)))
            blob.extend(pcm8)
            guard = pcm8[ls] if (looped and ls < len(pcm8)) else 0
            blob.append(guard)  # 1-byte guard for MP2000 interpolation
            return off

        def decode_clip(rom_path: Path, ctl: str, tbl: str, mk64_inst: int,
                        src_rate: float, target_rms: float, want_loop: bool, tag: str) -> tuple[bytes, int, int]:
            nonlocal max_rms_err_db
            out_pcm = td_path / f'{tag}.pcm'
            res = subprocess.run([
                str(dec_bin), str(rom_path), ctl, tbl,
                str(mk64_inst), f'{src_rate:.2f}', str(TARGET_RATE),
                f'{target_rms:.2f}', '1' if want_loop else '0', str(out_pcm),
            ], check=True, capture_output=True, text=True)
            looped, loop_start, _n = [int(x) for x in res.stdout.strip().split()]
            pcm8 = out_pcm.read_bytes()
            samples = struct.unpack(f'<{len(pcm8)}b', pcm8)
            rms = math.sqrt(sum(x * x for x in samples) / max(1, len(samples)))
            peak = max(abs(x) for x in samples)
            assert peak <= 126, f'{tag}: clipped peak {peak}'
            err_db = abs(20.0 * math.log10(max(rms, 0.1) / max(target_rms, 0.1)))
            if err_db > max_rms_err_db:
                max_rms_err_db = err_db
            assert err_db <= 2.5, f'{tag}: RMS {rms:.1f} vs target {target_rms:.1f} ({err_db:.1f} dB)'
            if args.export_wavs:
                write_wav_s8(args.export_wavs / f'{tag}.wav', pcm8, TARGET_RATE)
            return pcm8, looped, loop_start

        for gba_inst, mk64_inst, src_rate, target_rms, jp_diff, label in VOICE_MAP:
            pcm_us, lp_us, ls_us = decode_clip(
                usa_rom, '0x966260', '0x979aa0', mk64_inst, src_rate, target_rms, False, f'us_{label}'
            )
            off_us = append_wave(pcm_us, lp_us, ls_us)
            voice_offsets[(gba_inst, 'US')] = off_us

            if jp_diff:
                pcm_jp, lp_jp, ls_jp = decode_clip(
                    jpn_rom, '0x965840', '0x979100', mk64_inst, src_rate, target_rms, False, f'jp_{label}'
                )
                off_jp = append_wave(pcm_jp, lp_jp, ls_jp)
                voice_offsets[(gba_inst, 'JP')] = off_jp
            else:
                voice_offsets[(gba_inst, 'JP')] = off_us

        for bank_idx, gba_inst, mk64_inst, src_rate, target_rms, want_loop, label in SFX_MAP:
            pcm_sfx, lp_sfx, ls_sfx = decode_clip(
                usa_rom, '0x966260', '0x979aa0', mk64_inst, src_rate, target_rms, want_loop, f'sfx_{label}'
            )
            sfx_offsets[bank_idx][gba_inst] = append_wave(pcm_sfx, lp_sfx, ls_sfx)

        args.out_bin.parent.mkdir(parents=True, exist_ok=True)
        args.out_bin.write_bytes(bytes(blob))

        asm_lines = [
            '@ Generated by tools/ring/generate_n64_voices.py',
            '\t.include "VoiceDef.s"',
            '.section .rodata',
            '.balign 4',
            '.global ring_n64VoiceSamples',
            'ring_n64VoiceSamples:',
            f'.incbin "{args.out_bin.as_posix()}"',
            '',
        ]

        for var in ('US', 'JP'):
            reps = {k: voice_offsets[(k, var)] for (k, v) in voice_offsets if v == var}
            asm_lines.extend(emit_cloned_bank(args.bank0, f'ring_n64VoiceBank0_{var}', reps))

        asm_lines.extend(emit_cloned_bank(args.bank1, 'ring_n64SfxBank1', sfx_offsets[1]))
        asm_lines.extend(emit_cloned_bank(args.bank2, 'ring_n64SfxBank2', sfx_offsets[2]))

        args.out_asm.parent.mkdir(parents=True, exist_ok=True)
        args.out_asm.write_text('\n'.join(asm_lines) + '\n')
        n_us = len(VOICE_MAP)
        n_jp = sum(1 for x in VOICE_MAP if x[4])
        n_sfx = len(SFX_MAP)
        print(
            f'Generated {args.out_bin}: {len(blob)/1024:.1f} KB '
            f'({n_us} US + {n_jp} JP voices + {n_sfx} MK64 SFX @ {TARGET_RATE} Hz, '
            f'max RMS delta {max_rms_err_db:.2f} dB)'
        )


if __name__ == '__main__':
    main()
