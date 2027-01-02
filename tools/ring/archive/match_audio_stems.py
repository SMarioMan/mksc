#!/usr/bin/env python3
"""Pro-grade Band-Limited 2D Log-STFT Sliding-NCC Audio Stem Matcher.

Compares low-rate GBA waves (8,000 Hz / 10,512 Hz) against high-rate N64 ROM
soundbanks using the same principles as VGM restoration communities:
  1. Band-limited pre-conditioning: Lanczos-4 low-pass + resample each HQ
     candidate down to the exact GBA target sample rate before comparing.
  2. 2D Log-STFT Sliding Normalized Cross-Correlation (STFT-NCC) across a
     pitch-ratio sweep ([-12, +12] semitones, refined to 0.25 semitones),
     handling trimmed prefixes/tails automatically.
  3. Synchronized 0..Nyquist log-spectrogram PNG generation for visual
     verification alongside audio playback.
"""
import base64
import io
import math
import os
import struct
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

STFT_C_SRC = r'''
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <math.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

#define FFT_N 256
#define FFT_HOP 64
#define FFT_BINS 127 /* bins 1..127 (skip DC) */

static float g_hann[FFT_N];
static float g_cos[FFT_N / 2];
static float g_sin[FFT_N / 2];

static void init_fft(void) {
    for (int i = 0; i < FFT_N; i++)
        g_hann[i] = 0.5f * (1.0f - cosf((float)(2.0 * M_PI * i / (FFT_N - 1))));
    for (int i = 0; i < FFT_N / 2; i++) {
        double a = -2.0 * M_PI * i / FFT_N;
        g_cos[i] = (float)cos(a);
        g_sin[i] = (float)sin(a);
    }
}

static void fft256(float *re, float *im) {
    int j = 0;
    for (int i = 0; i < FFT_N; i++) {
        if (i < j) {
            float tr = re[i]; re[i] = re[j]; re[j] = tr;
            float ti = im[i]; im[i] = im[j]; im[j] = ti;
        }
        int m = FFT_N >> 1;
        while (m >= 1 && j >= m) { j -= m; m >>= 1; }
        j += m;
    }
    for (int len = 2; len <= FFT_N; len <<= 1) {
        int half = len >> 1;
        int step = FFT_N / len;
        for (int i = 0; i < FFT_N; i += len) {
            for (int k = 0; k < half; k++) {
                float wr = g_cos[k * step], wi = g_sin[k * step];
                int u = i + k, v = i + k + half;
                float tr = wr * re[v] - wi * im[v];
                float ti = wr * im[v] + wi * re[v];
                re[v] = re[u] - tr; im[v] = im[u] - ti;
                re[u] += tr;        im[u] += ti;
            }
        }
    }
}

static inline float lanczos4(float x) {
    float ax = fabsf(x);
    if (ax < 1e-6f) return 1.0f;
    if (ax >= 4.0f) return 0.0f;
    float px = (float)M_PI * x;
    return (sinf(px) / px) * (sinf(px * 0.25f) / (px * 0.25f));
}

static float *resample_bandlimited(const int16_t *in, int in_n, double src_rate, double dst_rate, int *out_n) {
    int n = (int)lrint((double)in_n * dst_rate / src_rate);
    if (n < FFT_N) { *out_n = 0; return NULL; }
    if (n > 65536) n = 65536;
    float *out = (float *)malloc((size_t)n * sizeof(float));
    double ratio = src_rate / dst_rate;
    double scale = (ratio > 1.0) ? (1.0 / ratio) : 1.0;
    double radius = 4.0 / scale;
    for (int i = 0; i < n; i++) {
        double center = (i + 0.5) * ratio - 0.5;
        int lo = (int)floor(center - radius);
        int hi = (int)ceil(center + radius);
        if (lo < 0) lo = 0;
        if (hi >= in_n) hi = in_n - 1;
        double acc = 0.0, wsum = 0.0;
        for (int k = lo; k <= hi; k++) {
            float w = lanczos4((float)((k - center) * scale));
            acc += (double)in[k] * w;
            wsum += w;
        }
        out[i] = (wsum > 1e-9) ? (float)(acc / wsum) : 0.0f;
    }
    /* Normalize to unit RMS */
    double e = 0.0;
    for (int i = 0; i < n; i++) e += (double)out[i] * out[i];
    float rms = (float)sqrt(e / n);
    if (rms > 1e-6f) {
        float inv = 1.0f / rms;
        for (int i = 0; i < n; i++) out[i] *= inv;
    }
    *out_n = n;
    return out;
}

static void trim_silence_f(const float *x, int n, int *s_out, int *e_out) {
    float pk = 0.0f;
    for (int i = 0; i < n; i++) { float a = fabsf(x[i]); if (a > pk) pk = a; }
    float thr = pk * 0.04f;
    int s = 0, e = n - 1;
    while (s < n && fabsf(x[s]) < thr) s++;
    while (e > s && fabsf(x[e]) < thr) e--;
    *s_out = s; *e_out = e + 1;
}

static float *compute_log_stft(const float *x, int n, int *nframes_out) {
    int nf = (n - FFT_N) / FFT_HOP + 1;
    if (nf < 2) { *nframes_out = 0; return NULL; }
    float *spec = (float *)malloc((size_t)nf * FFT_BINS * sizeof(float));
    float re[FFT_N], im[FFT_N];
    for (int f = 0; f < nf; f++) {
        const float *p = x + f * FFT_HOP;
        for (int i = 0; i < FFT_N; i++) { re[i] = p[i] * g_hann[i]; im[i] = 0.0f; }
        fft256(re, im);
        float *dst = spec + f * FFT_BINS;
        for (int b = 0; b < FFT_BINS; b++) {
            float mag = sqrtf(re[b + 1] * re[b + 1] + im[b + 1] * im[b + 1]);
            dst[b] = logf(1.0f + 4.0f * mag);
        }
    }
    *nframes_out = nf;
    return spec;
}

/* Sliding 2D Normalized Cross-Correlation combining global 2D NCC + per-bin CMN (temporal modulation) NCC.
 * Per-bin CMN removes static 1/f spectral tilt so broadband noise/wind SFX cannot match vocal clips. */
static float eval_shift_ncc(const float *sr, int nf_r, const float *sc, int nf_c, int sh, int req_ov) {
    int r0 = (sh < 0) ? -sh : 0;
    int c0 = (sh > 0) ? sh : 0;
    int ov = nf_r - r0;
    if (nf_c - c0 < ov) ov = nf_c - c0;
    if (ov < req_ov) return -1.0f;

    /* Per-frequency-bin means across the overlap window */
    double mr_b[FFT_BINS], mc_b[FFT_BINS];
    double mr_all = 0.0, mc_all = 0.0;
    for (int b = 0; b < FFT_BINS; b++) { mr_b[b] = 0.0; mc_b[b] = 0.0; }
    for (int f = 0; f < ov; f++) {
        const float *pr = sr + (r0 + f) * FFT_BINS;
        const float *pc = sc + (c0 + f) * FFT_BINS;
        for (int b = 0; b < FFT_BINS; b++) {
            mr_b[b] += pr[b];
            mc_b[b] += pc[b];
        }
    }
    for (int b = 0; b < FFT_BINS; b++) {
        mr_all += mr_b[b];
        mc_all += mc_b[b];
        mr_b[b] /= ov;
        mc_b[b] /= ov;
    }
    int tot = ov * FFT_BINS;
    mr_all /= tot;
    mc_all /= tot;

    double num_g = 0, dr_g = 0, dc_g = 0;
    double num_c = 0, dr_c = 0, dc_c = 0;
    for (int f = 0; f < ov; f++) {
        const float *pr = sr + (r0 + f) * FFT_BINS;
        const float *pc = sc + (c0 + f) * FFT_BINS;
        for (int b = 0; b < FFT_BINS; b++) {
            double ag = pr[b] - mr_all, bg = pc[b] - mc_all;
            num_g += ag * bg; dr_g += ag * ag; dc_g += bg * bg;
            double ac = pr[b] - mr_b[b], bc = pc[b] - mc_b[b];
            num_c += ac * bc; dr_c += ac * ac; dc_c += bc * bc;
        }
    }
    float ncc_g = (dr_g > 1e-9 && dc_g > 1e-9) ? (float)(num_g / sqrt(dr_g * dc_g)) : -1.0f;
    float ncc_c = (dr_c > 1e-9 && dc_c > 1e-9) ? (float)(num_c / sqrt(dr_c * dc_c)) : -1.0f;
    float ncc = 0.45f * ncc_g + 0.55f * ncc_c;
    float cov = (float)ov / (float)nf_r;
    return ncc * (0.85f + 0.15f * (cov > 1.0f ? 1.0f : cov));
}

static float sliding_stft_ncc(const float *sr, int nf_r, const float *sc, int nf_c, int *best_shift) {
    int min_ov = (nf_r < nf_c ? nf_r : nf_c);
    int req_ov = (int)(min_ov * 0.65);
    if (req_ov < 4) req_ov = (min_ov < 4 ? min_ov : 4);
    int s_lo = -(nf_r - req_ov);
    int s_hi = (nf_c - req_ov);
    float best = -1.0f;
    int bshift = 0;
    for (int sh = s_lo; sh <= s_hi; sh += 2) {
        float score = eval_shift_ncc(sr, nf_r, sc, nf_c, sh, req_ov);
        if (score > best) { best = score; bshift = sh; }
    }
    for (int sh = bshift - 2; sh <= bshift + 2; sh++) {
        if (sh < s_lo || sh > s_hi) continue;
        float score = eval_shift_ncc(sr, nf_r, sc, nf_c, sh, req_ov);
        if (score > best) { best = score; bshift = sh; }
    }
    *best_shift = bshift;
    return best;
}

/* Mode 1: batch match: stdin =
   u32 mode (1=match, 2=dump_spec)
   For mode 1:
     f64 ref_rate, u32 ref_n, int16[ref_n] ref_pcm
     f64 semi_lo, f64 semi_hi, f64 semi_step
     u32 ncands
     repeat ncands: f64 base_rate, u32 cn, int16[cn]
   stdout: repeat ncands: f32 best_score, f32 best_semi, i32 best_shift_frames
   For mode 2 (dump log-stft of one resampled clip):
     f64 src_rate, f64 dst_rate, u32 n, int16[n]
   stdout: u32 nframes, u32 nbins, float[nframes*nbins]
*/
int main(void) {
    init_fft();
    uint32_t mode = 0;
    if (fread(&mode, 4, 1, stdin) != 1) return 1;
    if (mode == 2) {
        double src_rate, dst_rate; uint32_t n;
        if (fread(&src_rate, 8, 1, stdin) != 1) return 1;
        if (fread(&dst_rate, 8, 1, stdin) != 1) return 1;
        if (fread(&n, 4, 1, stdin) != 1) return 1;
        int16_t *pcm = (int16_t *)malloc(n * 2);
        if (fread(pcm, 2, n, stdin) != n) return 1;
        int rn = 0;
        float *rf = resample_bandlimited(pcm, (int)n, src_rate, dst_rate, &rn);
        int nf = 0;
        float *spec = rf ? compute_log_stft(rf, rn, &nf) : NULL;
        uint32_t hdr[2] = { (uint32_t)nf, FFT_BINS };
        fwrite(hdr, 4, 2, stdout);
        if (spec && nf > 0) fwrite(spec, sizeof(float), (size_t)nf * FFT_BINS, stdout);
        free(spec); free(rf); free(pcm);
        return 0;
    }

    double ref_rate; uint32_t ref_n;
    if (fread(&ref_rate, 8, 1, stdin) != 1) return 1;
    if (fread(&ref_n, 4, 1, stdin) != 1) return 1;
    int16_t *ref_i16 = (int16_t *)malloc(ref_n * 2);
    if (fread(ref_i16, 2, ref_n, stdin) != ref_n) return 1;

    /* Convert ref to trimmed normalized float */
    float *ref_f = (float *)malloc(ref_n * sizeof(float));
    double re_sum = 0.0;
    for (uint32_t i = 0; i < ref_n; i++) { ref_f[i] = (float)ref_i16[i]; re_sum += (double)ref_f[i] * ref_f[i]; }
    float ref_rms = (float)sqrt(re_sum / (ref_n ? ref_n : 1));
    if (ref_rms > 1e-6f) for (uint32_t i = 0; i < ref_n; i++) ref_f[i] /= ref_rms;
    int rs, re_idx;
    trim_silence_f(ref_f, (int)ref_n, &rs, &re_idx);
    int nf_r = 0;
    float *sr = compute_log_stft(ref_f + rs, re_idx - rs, &nf_r);

    double semi_lo, semi_hi, semi_step;
    uint32_t ncands;
    if (fread(&semi_lo, 8, 1, stdin) != 1) return 1;
    if (fread(&semi_hi, 8, 1, stdin) != 1) return 1;
    if (fread(&semi_step, 8, 1, stdin) != 1) return 1;
    if (fread(&ncands, 4, 1, stdin) != 1) return 1;

    for (uint32_t c = 0; c < ncands; c++) {
        double base_rate; uint32_t cn;
        if (fread(&base_rate, 8, 1, stdin) != 1) break;
        if (fread(&cn, 4, 1, stdin) != 1) break;
        int16_t *cpcm = (int16_t *)malloc(cn * 2);
        if (fread(cpcm, 2, cn, stdin) != cn) { free(cpcm); break; }

        float best_sc = -1.0f, best_semi = 0.0f;
        int best_sh = 0;
        if (sr && nf_r >= 2 && cn >= 256) {
            /* Coarse sweep */
            for (double s = semi_lo; s <= semi_hi + 1e-6; s += semi_step) {
                double rate = base_rate * pow(2.0, s / 12.0);
                int rn = 0;
                float *cf = resample_bandlimited(cpcm, (int)cn, rate, ref_rate, &rn);
                if (!cf) continue;
                int cs, ce;
                trim_silence_f(cf, rn, &cs, &ce);
                int nf_c = 0;
                float *sc = compute_log_stft(cf + cs, ce - cs, &nf_c);
                if (sc && nf_c >= 2) {
                    int sh = 0;
                    float score = sliding_stft_ncc(sr, nf_r, sc, nf_c, &sh);
                    if (score > best_sc) { best_sc = score; best_semi = (float)s; best_sh = sh; }
                }
                free(sc); free(cf);
            }
            /* Fine refine +/- semi_step in 0.25 steps if promising */
            if (best_sc > 0.45f && semi_step >= 0.5) {
                double clo = best_semi - semi_step, chi = best_semi + semi_step;
                for (double s = clo; s <= chi + 1e-6; s += 0.25) {
                    double rate = base_rate * pow(2.0, s / 12.0);
                    int rn = 0;
                    float *cf = resample_bandlimited(cpcm, (int)cn, rate, ref_rate, &rn);
                    if (!cf) continue;
                    int cs, ce;
                    trim_silence_f(cf, rn, &cs, &ce);
                    int nf_c = 0;
                    float *sc = compute_log_stft(cf + cs, ce - cs, &nf_c);
                    if (sc && nf_c >= 2) {
                        int sh = 0;
                        float score = sliding_stft_ncc(sr, nf_r, sc, nf_c, &sh);
                        if (score > best_sc) { best_sc = score; best_semi = (float)s; best_sh = sh; }
                    }
                    free(sc); free(cf);
                }
            }
        }
        fwrite(&best_sc, 4, 1, stdout);
        fwrite(&best_semi, 4, 1, stdout);
        fwrite(&best_sh, 4, 1, stdout);
        free(cpcm);
    }
    free(sr); free(ref_f); free(ref_i16);
    return 0;
}
'''

_BIN_PATH = Path('/tmp/stft_matcher_v2')
_VADPCM_PATH = Path('/tmp/vadpcm_dec')


def ensure_bins():
    if not _BIN_PATH.exists():
        c_file = Path('/tmp/stft_matcher_v2.c')
        c_file.write_text(STFT_C_SRC)
        subprocess.check_call(['gcc', '-O3', str(c_file), '-o', str(_BIN_PATH), '-lm'])
    if not _VADPCM_PATH.exists():
        vad_c = Path('/tmp/vadpcm_dec.c')
        vad_c.write_text(r'''
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
static int16_t clamp16(int32_t v) { return v > 32767 ? 32767 : (v < -32768 ? -32768 : (int16_t)v); }
int main(void) {
    uint32_t hdr[2];
    if (fread(hdr, 4, 2, stdin) != 2) return 1;
    uint32_t order = hdr[0], npred = hdr[1];
    int16_t *book = malloc(order * npred * 8 * sizeof(int16_t));
    if (fread(book, 2, order * npred * 8, stdin) != order * npred * 8) return 1;
    uint8_t frame[9]; int16_t state[16] = {0};
    while (fread(frame, 1, 9, stdin) == 9) {
        int scale = 1 << (frame[0] >> 4), opt = frame[0] & 0xF;
        if (opt >= (int)npred) opt = 0;
        int16_t *t1 = &book[opt * 16], *t2 = &book[opt * 16 + 8], in[16], out[16];
        for (int i = 0; i < 8; i++) {
            int h = (frame[1+i] >> 4) & 0xF; if (h >= 8) h -= 16;
            int l = frame[1+i] & 0xF;        if (l >= 8) l -= 16;
            in[2*i] = h * scale; in[2*i+1] = l * scale;
        }
        int16_t p1 = state[14], p2 = state[15];
        for (int g = 0; g < 2; g++) {
            for (int i = 0; i < 8; i++) {
                int32_t acc = (int32_t)in[g*8+i] << 11;
                acc += (int32_t)t1[i] * p1 + (int32_t)t2[i] * p2;
                for (int j = 0; j < i; j++) acc += (int32_t)t2[i-1-j] * in[g*8+j];
                out[g*8+i] = clamp16(acc >> 11);
            }
            p1 = out[g*8+6]; p2 = out[g*8+7];
        }
        for (int i = 0; i < 16; i++) state[i] = out[i];
        fwrite(out, 2, 16, stdout);
    }
    return 0;
}
''')
        subprocess.check_call(['gcc', '-O2', str(vad_c), '-o', str(_VADPCM_PATH)])


def decode_vadpcm(raw: bytes, order: int, npred: int, book_vals) -> tuple:
    ensure_bins()
    inp = struct.pack('<II', order, npred) + struct.pack(f'<{len(book_vals)}h', *book_vals) + raw
    out = subprocess.check_output([str(_VADPCM_PATH)], input=inp)
    return struct.unpack(f'<{len(out)//2}h', out)


def stft_match_batch(ref_pcm16, ref_rate: float, cands, semi_lo=-10.0, semi_hi=10.0, semi_step=1.0):
    """cands: list of (base_rate, pcm16_tuple). Returns list of (score, semi, shift_frames)."""
    ensure_bins()
    buf = bytearray()
    buf += struct.pack('<IdI', 1, ref_rate, len(ref_pcm16))
    buf += struct.pack(f'<{len(ref_pcm16)}h', *ref_pcm16)
    buf += struct.pack('<dddI', semi_lo, semi_hi, semi_step, len(cands))
    for base_rate, pcm in cands:
        buf += struct.pack('<dI', base_rate, len(pcm))
        buf += struct.pack(f'<{len(pcm)}h', *pcm)
    out = subprocess.check_output([str(_BIN_PATH)], input=bytes(buf))
    res = []
    for i in range(len(cands)):
        sc, semi, sh = struct.unpack_from('<ffi', out, i * 12)
        res.append((sc, semi, sh))
    return res


def _magma_rgb(v: float):
    """Simple magma-like colormap for v in [0, 1]."""
    v = max(0.0, min(1.0, v))
    if v < 0.25:
        t = v / 0.25
        return (int(50 * t), int(15 * t), int(110 * t))
    elif v < 0.5:
        t = (v - 0.25) / 0.25
        return (int(50 + 130 * t), int(15 + 35 * t), int(110 + 20 * t))
    elif v < 0.75:
        t = (v - 0.5) / 0.25
        return (int(180 + 65 * t), int(50 + 100 * t), int(130 - 60 * t))
    else:
        t = (v - 0.75) / 0.25
        return (int(245 + 10 * t), int(150 + 105 * t), int(70 + 160 * t))


def render_spectrogram_pair_b64(ref_pcm16, ref_rate: float, cand_pcm16, cand_rate: float) -> str:
    """Render stacked (top=GBA ref, bottom=band-limited HQ cand) log-spectrogram PNG as data URI."""
    ensure_bins()
    def get_spec(pcm, srate):
        inp = struct.pack('<IddI', 2, srate, ref_rate, len(pcm)) + struct.pack(f'<{len(pcm)}h', *pcm)
        out = subprocess.check_output([str(_BIN_PATH)], input=inp)
        nf, nb = struct.unpack_from('<II', out, 0)
        vals = struct.unpack_from(f'<{nf*nb}f', out, 8) if nf > 0 else ()
        return nf, nb, vals

    nf1, nb1, v1 = get_spec(ref_pcm16, ref_rate)
    nf2, nb2, v2 = get_spec(cand_pcm16, cand_rate)
    if nf1 == 0 or nf2 == 0:
        return ''
    w = max(nf1, nf2, 40)
    h_half = 48
    img = Image.new('RGB', (w, h_half * 2 + 2), (24, 24, 28))
    px = img.load()

    def draw_band(nf, nb, vals, y0):
        vmax = max(vals) if vals else 1.0
        if vmax < 1e-6: vmax = 1.0
        for x in range(min(nf, w)):
            base = x * nb
            for y in range(h_half):
                b = int((h_half - 1 - y) * (nb - 1) / (h_half - 1))
                px[x, y0 + y] = _magma_rgb(vals[base + b] / vmax)

    draw_band(nf1, nb1, v1, 0)
    draw_band(nf2, nb2, v2, h_half + 2)
    if w < 220:
        img = img.resize((220, h_half * 2 + 2), Image.Resampling.BILINEAR)
    buf = io.BytesIO()
    img.save(buf, format='PNG', optimize=True)
    return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')


if __name__ == '__main__':
    ensure_bins()
    print('STFT matcher C binary compiled OK:', _BIN_PATH)
