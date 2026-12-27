#!/usr/bin/env python3
"""Extract crisp N64 US and JP character voice banks from Mario Kart 64 ROMs
for Mario Kart: Super Circuit Definitive Edition.

Decodes Nintendo N64 VADPCM Bank 0 samples from MK64 USA and MK64 Japan,
normalizes and resamples to 18,157 Hz 8-bit signed PCM (with zero duplication
for characters whose voices are identical across US and JP: Mario, Yoshi, DK,
Bowser), and emits MP2000 WaveData + cloned 128-entry tone banks for
0x080F7C78 (main character voices) and 0x080F8278 (hit/spinout voices).
"""
import argparse
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import zipfile

# Exact verified mapping: (MKSC bank 0=0x080f7c78 / 1=0x080f8278, MKSC inst, MK64 Bank 0 inst, src_rate_hz, jp_diff)
VOICE_MAP = [
    # Mario (identical in US & JP)
    (0,  1,  12, 19104.0, False),
    (0,  3,  11, 19104.0, False),
    (0,  4,   6, 16000.0, False),
    (1, 20,  10, 19104.0, False),
    # Luigi (US Charles Martinet vs JP Julien Bardakoff)
    (0,  6,  17, 19104.0, True),
    (0,  7,  20, 19104.0, True),
    (0,  9,  15, 19104.0, True),
    (1, 21,  13, 19104.0, True),
    # Toad (US Isaac Marshall vs JP Tomoko Maruno)
    (0, 11,  34, 19104.0, True),
    (0, 12,  32, 19104.0, True),
    (0, 13,  31, 19104.0, True),
    (0, 14,  36, 19104.0, True),
    (1, 22,  33, 19104.0, True),
    # Peach (US Leslie Swan vs JP Asako Kozuki)
    (0, 16,  56, 19104.0, True),
    (0, 17,  59, 19104.0, True),
    (0, 18,  65, 19104.0, True),
    (0, 19,  58, 19104.0, True),
    (1, 23,  63, 19104.0, True),
    # Donkey Kong (identical in US & JP)
    (0, 21, 100, 19104.0, False),
    (0, 22, 101, 19104.0, False),
    (0, 24, 102, 19104.0, False),
    (1, 25, 103, 19104.0, False),
    # Wario (US Charles Martinet vs JP Thomas Spindler)
    (0, 26,  54, 19104.0, True),
    (0, 28,  47, 19104.0, True),
    (0, 29,  51, 19104.0, True),
    (1, 24,  49, 19104.0, True),
    # Yoshi (identical in US & JP)
    (0, 30,  25, 16000.0, False),
    (1, 26,  26, 16000.0, False),
    # Bowser (identical in US & JP)
    (0, 35,  27, 16000.0, False),
    (1, 27,  28, 16000.0, False),
]

TARGET_RATE = 18157

DECODER_C = r'''
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <math.h>

static uint16_t rd16be(const uint8_t* p) { return ((uint16_t)p[0] << 8) | p[1]; }
static int16_t rds16be(const uint8_t* p) { return (int16_t)rd16be(p); }
static uint32_t rd32be(const uint8_t* p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3];
}
static int16_t clamp16(int32_t v) { return v > 32767 ? 32767 : (v < -32768 ? -32768 : (int16_t)v); }

static int16_t* decode_vadpcm(const uint8_t* tbl, uint32_t tbl_len, const uint8_t* book_ptr, int nsamples) {
    int order = (int)rd32be(book_ptr), npred = (int)rd32be(book_ptr + 4);
    if (order != 2 || npred <= 0 || npred > 16 || nsamples <= 0 || nsamples > 200000) return NULL;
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

int main(int argc, char** argv) {
    /* argv: <rom.z64> <ctl_hex> <tbl_hex> <inst> <src_rate> <dst_rate> <out_pcm8> */
    if (argc < 8) return 2;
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

    uint32_t co = rd32be(rom + ctl_off + 4), to = rd32be(rom + tbl_off + 4), tl = rd32be(rom + tbl_off + 8);
    const uint8_t* bank = rom + ctl_off + co;
    const uint8_t* base = bank + 16;
    const uint8_t* tbl_base = rom + tbl_off + to;
    uint32_t ioff = rd32be(base + 4 + inst * 4);
    uint32_t s1 = rd32be(base + ioff + 16);
    uint32_t addr = rd32be(base + s1 + 4), loop_off = rd32be(base + s1 + 8), book_off = rd32be(base + s1 + 12);
    uint32_t nsamp = rd32be(base + loop_off + 4);

    int16_t* pcm = decode_vadpcm(tbl_base + addr, tl - addr, base + book_off, (int)nsamp);
    if (!pcm) return 4;

    /* Trim silent tail (< 1.5% peak) and normalize peak to 112/127 for crisp GBA mixing */
    int peak = 1;
    for (uint32_t i = 0; i < nsamp; i++) { int a = abs(pcm[i]); if (a > peak) peak = a; }
    int end = (int)nsamp;
    while (end > 256 && abs(pcm[end - 1]) < peak / 64) end--;
    int start = 0;
    while (start < end - 256 && abs(pcm[start]) < peak / 64) start++;
    int span = end - start;
    int out_n = (int)((double)span * dst_rate / src_rate);
    if (out_n < 64) out_n = 64;

    int8_t* out8 = malloc((size_t)out_n + 4);
    double gain = 112.0 / (double)peak;
    for (int i = 0; i < out_n; i++) {
        double pos = start + (double)i * src_rate / dst_rate;
        int idx = (int)pos;
        double frac = pos - idx;
        double s0 = (idx < end) ? pcm[idx] : 0;
        double s1v = (idx + 1 < end) ? pcm[idx + 1] : s0;
        double v = (s0 + (s1v - s0) * frac) * gain;
        int iv = (int)lrint(v);
        if (iv > 127) iv = 127;
        if (iv < -128) iv = -128;
        out8[i] = (int8_t)iv;
    }

    FILE* of = fopen(argv[7], "wb");
    fwrite(out8, 1, (size_t)out_n, of);
    fclose(of);
    free(out8); free(pcm); free(rom);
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
    """Clone a sound/bank/bank_XXX.s file, replacing .word wave_XXX on matched voice indices."""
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mk64-usa', type=Path, required=True)
    ap.add_argument('--mk64-jpn', type=Path, required=True)
    ap.add_argument('--bank0', type=Path, default=Path('sound/bank/bank_013.s'))
    ap.add_argument('--bank1', type=Path, default=Path('sound/bank/bank_044.s'))
    ap.add_argument('--out-bin', type=Path, required=True)
    ap.add_argument('--out-asm', type=Path, required=True)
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
        offsets = {}

        def append_wave(pcm8: bytes) -> int:
            while len(blob) & 3:
                blob.append(0)
            off = len(blob)
            # GBA MP2000 WaveData header: u16 type=0, u16 status=0, u32 freq=(rate<<10), u32 loopStart=0, u32 size
            blob.extend(struct.pack('<HHIII', 0, 0, TARGET_RATE << 10, 0, len(pcm8)))
            blob.extend(pcm8)
            blob.append(0)  # 1-byte guard for MP2000 interpolation
            return off

        for bank_idx, gba_inst, mk64_inst, src_rate, jp_diff in VOICE_MAP:
            out_us = td_path / f'us_{bank_idx}_{gba_inst}.pcm'
            subprocess.run([
                str(dec_bin), str(usa_rom), '0x966260', '0x979aa0',
                str(mk64_inst), str(src_rate), str(TARGET_RATE), str(out_us),
            ], check=True)
            off_us = append_wave(out_us.read_bytes())
            offsets[(bank_idx, gba_inst, 'US')] = off_us

            if jp_diff:
                out_jp = td_path / f'jp_{bank_idx}_{gba_inst}.pcm'
                subprocess.run([
                    str(dec_bin), str(jpn_rom), '0x965840', '0x979100',
                    str(mk64_inst), str(src_rate), str(TARGET_RATE), str(out_jp),
                ], check=True)
                off_jp = append_wave(out_jp.read_bytes())
                offsets[(bank_idx, gba_inst, 'JP')] = off_jp
            else:
                offsets[(bank_idx, gba_inst, 'JP')] = off_us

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

        bank_paths = [args.bank0, args.bank1]
        for bi, bp in enumerate(bank_paths):
            for var in ('US', 'JP'):
                reps = {k: offsets[(bi, k, var)] for (b, k, v) in offsets if b == bi and v == var}
                asm_lines.extend(emit_cloned_bank(bp, f'ring_n64VoiceBank{bi}_{var}', reps))

        args.out_asm.parent.mkdir(parents=True, exist_ok=True)
        args.out_asm.write_text('\n'.join(asm_lines) + '\n')
        print(f'Generated {args.out_bin}: {len(blob)/1024:.1f} KB (30 US + 17 JP unique N64 voice clips @ {TARGET_RATE} Hz)')


if __name__ == '__main__':
    main()
