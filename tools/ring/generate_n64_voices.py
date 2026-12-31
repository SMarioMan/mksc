#!/usr/bin/env python3
"""Extract authentic N64 US/JP character voice banks from Mario Kart 64 and
Yoshi's Story ROMs for Mario Kart: Super Circuit Definitive Edition.

Decodes Nintendo N64 VADPCM samples using:
  - User-audited 1:1 voice mapping for all 23 bank_013 voices:
      * Mario Kart 64 (USA & Japan Bank 0 @ 16,065 Hz): Mario, Luigi, Peach,
        Toad, Wario, DK, Bowser, and V63 ("Congratulations!" announcer).
      * Yoshi's Story (USA/JP SF1 @ 22,050 Hz): all 3 Yoshi voices (V26/V28/V29).
  - Full-length playback (release=255 hold in SoundMainRAM) so N64 lines play to
    natural completion without getting chopped by stock short sequence gates.
  - Band-limited Lanczos-6 resampling to 18,157 Hz 8-bit signed PCM.
  - Per-clip RMS loudness matching to stock GBA levels with soft-knee limiting.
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

# User-audited bank_013 MK64 character & announcer voice mapping:
# (gba_inst, mk64_inst, src_rate_hz, target_rms, jp_diff, label)
# Notes:
#   - 16,065 Hz = 32000 * 0.5970 * 2^((39-42)/12) (authentic MK64 Audio64 rate).
#   - target_rms is the measured stock GBA RMS (out of 127) for each wave.
#   - Slots without an exact match in 9 retail N64 ROMs (V4, V6, V9, V14, V16,
#     V19, V21) use the user's selected best MK64 substitute for actor/clarity
#     consistency across both N64 JP and N64 US modes.
VOICE_MAP = [
    # Mario (identical in US & JP)
    ( 1,   6, 16065.0, 23.9, False, 'mario_cheer'),
    ( 3,  11, 16065.0, 21.5, False, 'mario_select'),
    ( 4,   9, 16065.0, 28.1, False, 'mario_hit'),
    # Luigi (US Charles Martinet vs JP Julien Bardakoff)
    ( 6,  15, 16065.0, 26.1, True,  'luigi_cheer'),
    ( 7,  20, 16065.0, 31.8, True,  'luigi_select'),
    ( 9,  18, 16065.0, 17.9, True,  'luigi_hit'),
    # Peach (US Leslie Swan vs JP Asako Kozuki) -- bank_013 V11..V14
    (11,  60, 16065.0, 32.4, True,  'peach_cheer'),
    (12,  59, 16065.0, 25.4, True,  'peach_select'),
    (13,  63, 16065.0, 36.0, True,  'peach_hit2'),
    (14,  63, 16065.0, 36.0, True,  'peach_hit1'),
    # Toad (US Isaac Marshall vs JP Tomoko Maruno) -- bank_013 V16..V19
    (16,  33, 16065.0, 26.4, True,  'toad_cheer'),
    (17,  38, 16065.0, 24.2, True,  'toad_select'),
    (18,  36, 16065.0, 30.2, True,  'toad_hit2'),
    (19,  35, 16065.0, 18.0, True,  'toad_hit1'),
    # Wario (US Charles Martinet vs JP Thomas Spindler) -- bank_013 V21..V24
    (21,  51, 16065.0, 27.7, True,  'wario_cheer'),
    (22,  56, 16065.0, 16.9, True,  'wario_select'),
    (24,  54, 16065.0, 34.9, True,  'wario_hit'),
    # Donkey Kong (identical in US & JP) -- bank_013 V30
    (30,  25, 16065.0, 29.5, False, 'dk_voice'),
    # Bowser (identical in US & JP) -- bank_013 V35
    (35,  27, 16065.0, 25.8, False, 'bowser_voice'),
    # Announcer "Congratulations!" (JP announcer vs US Charles Martinet) -- bank_013 V63
    (63, 115, 16065.0, 24.7, True,  'congratulations'),
]

# Yoshi's Story SF1 (22,050 Hz base rate, identical in US & JP) -- bank_013 V26/V28/V29
# (gba_inst, ys_sf1_inst, src_rate_hz, target_rms, label)
YOSHI_VOICE_MAP = [
    (26,  57, 22050.0, 34.6, 'yoshi_cheer'),
    (28,  16, 22050.0, 25.9, 'yoshi_select'),
    (29,  48, 22050.0, 30.0, 'yoshi_hit'),
]

# Confirmed by 676-stem 2D Log-STFT audit: 0 low-rate MKSC SFX match MK64/SM64/YS.
SFX_MAP = []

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
    /* argv: <rom_or_wav> <ctl_hex|ys|wav> <tbl_hex> <inst> <src_rate> <dst_rate> <target_rms> <want_loop> <out_pcm8> [out_src_pcm16] */
    if (argc < 10) return 2;
    FILE* f = fopen(argv[1], "rb");
    if (!f) return 3;
    fseek(f, 0, SEEK_END); size_t sz = ftell(f); rewind(f);
    uint8_t* rom = malloc(sz);
    size_t _r = fread(rom, 1, sz, f); (void)_r; fclose(f);

    uint32_t inst = (uint32_t)strtoul(argv[4], NULL, 0);
    double src_rate = atof(argv[5]);
    double dst_rate = atof(argv[6]);
    double target_rms = atof(argv[7]);
    int want_loop = atoi(argv[8]);

    int16_t* pcm = NULL;
    uint32_t lstart = 0, nsamp = 0, lcount = 0;

    if (strcmp(argv[2], "wav") == 0) {
        /* Read lossless 16-bit signed little-endian mono PCM from WAV 'data' chunk */
        if (sz < 44 || memcmp(rom, "RIFF", 4) != 0 || memcmp(rom + 8, "WAVE", 4) != 0) return 5;
        size_t pos = 12;
        while (pos + 8 <= sz) {
            uint32_t csz = (uint32_t)rom[pos + 4] | ((uint32_t)rom[pos + 5] << 8)
                         | ((uint32_t)rom[pos + 6] << 16) | ((uint32_t)rom[pos + 7] << 24);
            if (memcmp(rom + pos, "data", 4) == 0) {
                if (pos + 8 + csz > sz) csz = (uint32_t)(sz - (pos + 8));
                nsamp = csz / 2u;
                pcm = malloc((size_t)nsamp * sizeof(int16_t));
                if (!pcm) return 4;
                memcpy(pcm, rom + pos + 8, (size_t)nsamp * sizeof(int16_t));
                break;
            }
            pos += 8 + csz + (csz & 1u);
        }
        if (!pcm || nsamp == 0) return 6;
    } else {
        const uint8_t *tbl_base, *book_ptr;
        uint32_t addr, tl;

        if (strcmp(argv[2], "ys") == 0) {
            /* Yoshi's Story USA Audio64 v2: SF1 (65 Yoshi voices) in Audiobank @ 0x0B58B0, Audiotable @ 0x0E1AD0 */
            uint32_t sf1_off = rd32be(rom + 0x0B4F60 + 32);
            uint32_t sb0_off = rd32be(rom + 0x0B5880 + 16);
            uint32_t sb0_len = rd32be(rom + 0x0B5880 + 20);
            const uint8_t* sf = rom + 0x0B58B0 + sf1_off;
            tbl_base = rom + 0x0E1AD0 + sb0_off;
            tl = sb0_len;
            uint32_t ioff = rd32be(sf + 4 + inst * 4);
            uint32_t s1 = rd32be(sf + ioff + 16);
            uint32_t w0 = rd32be(sf + s1);
            uint32_t raw_sz = w0 & 0xFFFFFFu;
            addr = rd32be(sf + s1 + 4);
            book_ptr = sf + rd32be(sf + s1 + 12);
            nsamp = (raw_sz / 9u) * 16u;
        } else {
            uint32_t ctl_off = (uint32_t)strtoul(argv[2], NULL, 0);
            uint32_t tbl_off = (uint32_t)strtoul(argv[3], NULL, 0);
            uint32_t co = rd32be(rom + ctl_off + 4), to = rd32be(rom + tbl_off + 4);
            tl = rd32be(rom + tbl_off + 8);
            const uint8_t* bank = rom + ctl_off + co;
            const uint8_t* base = bank + 16;
            tbl_base = rom + tbl_off + to;
            uint32_t ioff = rd32be(base + 4 + inst * 4);
            uint32_t s1 = rd32be(base + ioff + 16);
            addr = rd32be(base + s1 + 4);
            uint32_t loop_off = rd32be(base + s1 + 8), book_off = rd32be(base + s1 + 12);
            lstart = rd32be(base + loop_off + 0);
            nsamp = rd32be(base + loop_off + 4);
            lcount = rd32be(base + loop_off + 8);
            book_ptr = base + book_off;
        }

        pcm = decode_vadpcm(tbl_base + addr, tl - addr, book_ptr, (int)nsamp);
        if (!pcm) return 4;

        if (argc >= 11 && argv[10][0] != '\0') {
            FILE* sf_out = fopen(argv[10], "wb");
            if (!sf_out) return 7;
            fwrite(pcm, sizeof(int16_t), (size_t)nsamp, sf_out);
            fclose(sf_out);
        }
    }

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
        if (!looped) {
            int fade_len = (out_n < 64) ? out_n : 64;
            int rem = out_n - 1 - i;
            if (rem < fade_len) {
                double w = 0.5 * (1.0 - cos(M_PI * (double)rem / (double)fade_len));
                v *= w;
            }
        }
        int iv = (int)lrint(v);
        if (iv > 126) iv = 126;
        if (iv < -126) iv = -126;
        out8[i] = (int8_t)iv;
    }
    if (!looped && out_n > 0) out8[out_n - 1] = 0;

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


def emit_cloned_bank(src_path: Path, sym_name: str, replacements: dict, full_length: bool = False) -> list:
    """Clone a sound/bank/bank_XXX.s file, replacing .word wave_XXX on matched indices.
    When full_length=True, also set ADSR release=255 so SoundMainRAM holds full volume
    until the one-shot N64 voice finishes naturally."""
    lines = src_path.read_text().splitlines()
    out = [
        '.balign 4',
        f'.global {sym_name}',
        f'{sym_name}:',
    ]
    cur_voice = -1
    in_body = False
    replaced_word = False
    for line in lines:
        s = line.strip()
        if s.startswith('@**************** Voice '):
            in_body = True
            cur_voice = int(s.split()[2])
            replaced_word = False
            out.append(line)
            continue
        if not in_body:
            continue
        if s == '.end':
            continue
        if cur_voice in replacements and s.startswith('.word'):
            out.append(f'\t.word\tring_n64VoiceSamples + {replacements[cur_voice]}')
            replaced_word = True
        elif full_length and replaced_word and s.startswith('.byte') and ',' in s:
            parts = [p.strip() for p in s[5:].split(',')]
            if len(parts) == 4:
                parts[3] = '255'
                out.append(f'\t.byte\t{", ".join(parts)}')
            else:
                out.append(line)
            replaced_word = False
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


def write_wav_s16(path: Path, pcm16: bytes, rate: int):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), 'wb') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm16)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--source-dir', type=Path, default=Path('data/n64-voices'),
                    help='Directory of full-quality native-rate 16-bit PCM source WAVs (default: data/n64-voices)')
    ap.add_argument('--mk64-usa', type=Path, default=None,
                    help='Optional Mario Kart 64 (USA) ROM (.z64 or .zip) to decode US voices directly')
    ap.add_argument('--mk64-jpn', type=Path, default=None,
                    help='Optional Mario Kart 64 (Japan) ROM (.z64 or .zip) to decode JP voices directly')
    ap.add_argument('--yoshis-story', type=Path, default=None,
                    help="Optional Yoshi's Story (USA) ROM (.z64 or .zip) for Yoshi voices V26/V28/V29")
    ap.add_argument('--bank0', type=Path, default=Path('sound/bank/bank_013.s'))
    ap.add_argument('--out-bin', type=Path, required=True)
    ap.add_argument('--out-asm', type=Path, required=True)
    ap.add_argument('--export-wavs', type=Path, default=None,
                    help='Optional directory to write resampled 18,157 Hz comparison WAVs')
    ap.add_argument('--export-source-wavs', type=Path, default=None,
                    help='Optional directory to export full-quality native-rate 16-bit source WAVs from N64 ROMs')
    args = ap.parse_args()

    from_roms = (args.mk64_usa is not None and args.mk64_jpn is not None)
    if not from_roms and not args.source_dir.is_dir():
        raise SystemExit(
            f'N64 voice source directory not found: {args.source_dir} '
            '(pass --mk64-usa and --mk64-jpn or restore data/n64-voices/)'
        )

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        dec_c = td_path / 'dec.c'
        dec_bin = td_path / 'dec'
        dec_c.write_text(DECODER_C)
        subprocess.run(['gcc', '-O2', str(dec_c), '-lm', '-o', str(dec_bin)], check=True)

        usa_rom = read_rom_or_zip(args.mk64_usa, td_path, 'mk64_usa.z64') if from_roms else None
        jpn_rom = read_rom_or_zip(args.mk64_jpn, td_path, 'mk64_jpn.z64') if from_roms else None
        ys_rom = read_rom_or_zip(args.yoshis_story, td_path, 'ys_usa.z64') if args.yoshis_story else None

        blob = bytearray()
        voice_offsets = {}
        wave_cache = {}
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

        def decode_clip(rom_path: Path | None, ctl: str, tbl: str, src_inst: int,
                        src_rate: float, target_rms: float, want_loop: bool, tag: str) -> tuple[bytes, int, int]:
            nonlocal max_rms_err_db
            out_pcm = td_path / f'{tag}.pcm'
            if rom_path is None:
                wav_in = args.source_dir / f'{tag}.wav'
                if not wav_in.exists():
                    raise SystemExit(f'Missing full-quality source WAV: {wav_in}')
                cmd = [
                    str(dec_bin), str(wav_in), 'wav', '0',
                    '0', f'{src_rate:.2f}', str(TARGET_RATE),
                    f'{target_rms:.2f}', '1' if want_loop else '0', str(out_pcm),
                ]
            else:
                cmd = [
                    str(dec_bin), str(rom_path), ctl, tbl,
                    str(src_inst), f'{src_rate:.2f}', str(TARGET_RATE),
                    f'{target_rms:.2f}', '1' if want_loop else '0', str(out_pcm),
                ]
                if args.export_source_wavs:
                    cmd.append(str(td_path / f'{tag}_src.pcm16'))
            res = subprocess.run(cmd, check=True, capture_output=True, text=True)
            if rom_path is not None and args.export_source_wavs:
                src_pcm16 = (td_path / f'{tag}_src.pcm16').read_bytes()
                write_wav_s16(args.export_source_wavs / f'{tag}.wav', src_pcm16, int(round(src_rate)))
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
            k_us = ('mk64_us', mk64_inst, src_rate, target_rms)
            if k_us not in wave_cache:
                pcm_us, lp_us, ls_us = decode_clip(
                    usa_rom, '0x966260', '0x979aa0', mk64_inst, src_rate, target_rms, False, f'us_{label}'
                )
                wave_cache[k_us] = append_wave(pcm_us, lp_us, ls_us)
            off_us = wave_cache[k_us]
            voice_offsets[(gba_inst, 'US')] = off_us

            if jp_diff:
                k_jp = ('mk64_jp', mk64_inst, src_rate, target_rms)
                if k_jp not in wave_cache:
                    pcm_jp, lp_jp, ls_jp = decode_clip(
                        jpn_rom, '0x965840', '0x979100', mk64_inst, src_rate, target_rms, False, f'jp_{label}'
                    )
                    wave_cache[k_jp] = append_wave(pcm_jp, lp_jp, ls_jp)
                voice_offsets[(gba_inst, 'JP')] = wave_cache[k_jp]
            else:
                voice_offsets[(gba_inst, 'JP')] = off_us

        n_ys = 0
        has_ys = (ys_rom is not None) or (not from_roms and (args.source_dir / f'ys_{YOSHI_VOICE_MAP[0][4]}.wav').exists())
        if has_ys:
            for gba_inst, ys_inst, src_rate, target_rms, label in YOSHI_VOICE_MAP:
                pcm_ys, lp_ys, ls_ys = decode_clip(
                    ys_rom, 'ys', '0', ys_inst, src_rate, target_rms, False, f'ys_{label}'
                )
                off_ys = append_wave(pcm_ys, lp_ys, ls_ys)
                voice_offsets[(gba_inst, 'US')] = off_ys
                voice_offsets[(gba_inst, 'JP')] = off_ys
                n_ys += 1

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
            asm_lines.extend(emit_cloned_bank(args.bank0, f'ring_n64VoiceBank0_{var}', reps, full_length=True))

        args.out_asm.parent.mkdir(parents=True, exist_ok=True)
        args.out_asm.write_text('\n'.join(asm_lines) + '\n')
        n_us = len(VOICE_MAP) + n_ys
        n_jp = sum(1 for x in VOICE_MAP if x[4])
        src_desc = 'N64 ROMs' if from_roms else str(args.source_dir)
        print(
            f'Generated {args.out_bin} from {src_desc}: {len(blob)/1024:.1f} KB '
            f'({n_us} US + {n_jp} JP voices [{n_ys} Yoshi Story] @ {TARGET_RATE} Hz, '
            f'max RMS delta {max_rms_err_db:.2f} dB)'
        )


if __name__ == '__main__':
    main()
