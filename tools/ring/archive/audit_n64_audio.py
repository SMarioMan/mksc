#!/usr/bin/env python3
"""Automated acoustic & pitch-sweep matcher comparing every MKSC voice and SFX
clip (bank_013, bank_044, bank_045) against all MK64 USA & JP Bank 0 clips.

Uses C-accelerated VADPCM decoding + sliding-window log-magnitude spectrogram
cross-correlation across a semitone pitch-ratio sweep to find the exact MK64
source instrument, authentic playback rate, sub-clip trim window, and RMS match.
"""
import argparse
import math
import struct
import subprocess
import tempfile
from pathlib import Path

USA_ROM = Path(
    "/home/antigravity/.gemini/jetski/brain/v1/default/jetski_remote_agents_3p_devbox/"
    "8301d61a-4c91-4979-a072-3a70ae4fbfdc/scratch/roms/mk64_usa.z64"
)
JPN_ROM = Path(
    "/home/antigravity/.gemini/jetski/brain/v1/default/jetski_remote_agents_3p_devbox/"
    "8301d61a-4c91-4979-a072-3a70ae4fbfdc/scratch/roms/mk64_jpn.z64"
)

# Known MK64 Bank 0 character voice instrument ranges (verified from MK64 CTL/TBL):
CHAR_GROUPS = {
    "Mario":  (list(range(0, 13)) + [104],          False),
    "Luigi":  (list(range(13, 25)) + list(range(105, 110)), True),
    "Yoshi":  ([25, 26],                             False),
    "Bowser": ([27, 28, 29, 30],                     False),
    "Toad":   (list(range(31, 46)) + list(range(110, 114)), True),
    "Wario":  (list(range(46, 56)) + list(range(114, 118)), True),
    "Peach":  (list(range(56, 68)) + list(range(118, 126)), True),
    "DK":     (list(range(99, 105)),                 False),
}

# Which character owns each MKSC voice slot:
MKSC_VOICE_CHAR = {
    ("B0", 1): "Mario",  ("B0", 3): "Mario",  ("B0", 4): "Mario",  ("B1_V", 20): "Mario",
    ("B0", 6): "Luigi",  ("B0", 7): "Luigi",  ("B0", 9): "Luigi",  ("B1_V", 21): "Luigi",
    ("B0", 11): "Toad",  ("B0", 12): "Toad",  ("B0", 13): "Toad",  ("B0", 14): "Toad",  ("B1_V", 23): "Toad",
    ("B0", 16): "Peach", ("B0", 17): "Peach", ("B0", 18): "Peach", ("B0", 19): "Peach", ("B1_V", 22): "Peach",
    ("B0", 21): "DK",    ("B0", 22): "DK",    ("B0", 24): "DK",    ("B1_V", 26): "DK",
    ("B0", 26): "Wario", ("B0", 28): "Wario", ("B0", 29): "Wario", ("B1_V", 25): "Wario",
    ("B0", 30): "Yoshi", ("B1_V", 24): "Yoshi",
    ("B0", 35): "Bowser",("B1_V", 27): "Bowser",
}

DUMP_ALL_C = r'''
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>

static uint16_t rd16be(const uint8_t* p) { return ((uint16_t)p[0] << 8) | p[1]; }
static int16_t rds16be(const uint8_t* p) { return (int16_t)rd16be(p); }
static uint32_t rd32be(const uint8_t* p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3];
}
static float rdf32be(const uint8_t* p) {
    uint32_t u = rd32be(p);
    float f; memcpy(&f, &u, 4); return f;
}
static int16_t clamp16(int32_t v) { return v > 32767 ? 32767 : (v < -32768 ? -32768 : (int16_t)v); }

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

int main(int argc, char** argv) {
    /* argv: <rom.z64> <ctl_hex> <tbl_hex> <out_dir> */
    if (argc < 5) return 2;
    FILE* f = fopen(argv[1], "rb");
    if (!f) return 3;
    fseek(f, 0, SEEK_END); size_t sz = ftell(f); rewind(f);
    uint8_t* rom = malloc(sz);
    size_t _r = fread(rom, 1, sz, f); (void)_r; fclose(f);

    uint32_t ctl_off = (uint32_t)strtoul(argv[2], NULL, 0);
    uint32_t tbl_off = (uint32_t)strtoul(argv[3], NULL, 0);
    uint32_t co = rd32be(rom + ctl_off + 4), cl = rd32be(rom + ctl_off + 8);
    uint32_t to = rd32be(rom + tbl_off + 4), tl = rd32be(rom + tbl_off + 8);
    const uint8_t* bank = rom + ctl_off + co;
    const uint8_t* base = bank + 16;
    const uint8_t* tbl_base = rom + tbl_off + to;

    char meta_path[512];
    snprintf(meta_path, sizeof(meta_path), "%s/meta.txt", argv[4]);
    FILE* mf = fopen(meta_path, "w");

    for (int inst = 0; inst < 126; inst++) {
        uint32_t ioff = rd32be(base + 4 + inst * 4);
        if (ioff == 0 || ioff + 24 >= cl - 16) continue;
        uint32_t s1 = rd32be(base + ioff + 16);
        float tun = rdf32be(base + ioff + 20);
        if (s1 == 0 || s1 + 16 >= cl - 16 || tun < 0.05f || tun > 8.0f) continue;
        uint32_t addr = rd32be(base + s1 + 4);
        uint32_t loop_off = rd32be(base + s1 + 8);
        uint32_t book_off = rd32be(base + s1 + 12);
        if (addr >= tl || loop_off + 12 >= cl - 16 || book_off + 16 >= cl - 16) continue;
        uint32_t lstart = rd32be(base + loop_off + 0);
        uint32_t lend = rd32be(base + loop_off + 4);
        uint32_t lcount = rd32be(base + loop_off + 8);
        if (lend == 0 || lend > 250000) continue;
        int16_t* pcm = decode_vadpcm(tbl_base + addr, tl - addr, base + book_off, (int)lend);
        if (!pcm) continue;
        char ppath[512];
        snprintf(ppath, sizeof(ppath), "%s/inst_%03d.s16", argv[4], inst);
        FILE* pf = fopen(ppath, "wb");
        fwrite(pcm, sizeof(int16_t), lend, pf);
        fclose(pf);
        fprintf(mf, "%d %.6f %u %u %u\n", inst, tun, lstart, lend, lcount);
        free(pcm);
    }
    fclose(mf);
    free(rom);
    return 0;
}
'''


def parse_mksc_bank(path: Path, syms: dict, rom: bytes):
    entries = []
    cur = -1
    lines = path.read_text().splitlines()
    for line in lines:
        s = line.strip()
        if s.startswith("@**************** Voice "):
            cur = int(s.split()[2])
        elif cur >= 0 and s.startswith(".word"):
            wsym = s.split()[1]
            if wsym in syms and wsym.startswith("wave_"):
                off = syms[wsym] - 0x08000000
                typ, stat, freq, loop, size = struct.unpack_from("<HHIII", rom, off)
                rate = freq / 1024.0
                pcm = struct.unpack_from(f"<{size}b", rom, off + 16)
                entries.append((cur, wsym, rate, size, stat != 0, loop, pcm))
            cur = -1
    return entries


def resample_linear(samples, src_rate, dst_rate):
    n = max(1, int(round(len(samples) * dst_rate / src_rate)))
    ratio = src_rate / dst_rate
    out = [0.0] * n
    L = len(samples)
    for i in range(n):
        pos = i * ratio
        idx = int(pos)
        if idx >= L - 1:
            out[i] = float(samples[L - 1])
        else:
            frac = pos - idx
            out[i] = samples[idx] + (samples[idx + 1] - samples[idx]) * frac
    return out


_BASIS_CACHE = {}

def compute_spec(samples, hop=64, win=128):
    if (hop, win) not in _BASIS_CACHE:
        hann = [0.5 * (1.0 - math.cos(2.0 * math.pi * n / (win - 1))) for n in range(win)]
        ks = [2, 3, 4, 5, 6, 8, 10, 12, 15, 18, 22, 26, 31, 37, 44, 52]
        cos_t = [[math.cos(2.0 * math.pi * k * n / win) * hann[n] for n in range(win)] for k in ks]
        sin_t = [[math.sin(2.0 * math.pi * k * n / win) * hann[n] for n in range(win)] for k in ks]
        _BASIS_CACHE[(hop, win)] = (len(ks), cos_t, sin_t)
    nbins, cos_t, sin_t = _BASIS_CACHE[(hop, win)]
    frames = []
    L = len(samples)
    if L < win:
        samples = list(samples) + [0.0] * (win - L)
        L = win
    for start in range(0, L - win + 1, hop):
        seg = samples[start : start + win]
        vec = []
        for b in range(nbins):
            re_v = 0.0
            im_v = 0.0
            ct = cos_t[b]
            st = sin_t[b]
            for n in range(win):
                x = seg[n]
                re_v += x * ct[n]
                im_v += x * st[n]
            vec.append(math.log1p(math.hypot(re_v, im_v)))
        frames.append(vec)
    return frames


def spec_corr(spec_a, spec_b):
    na, nb = len(spec_a), len(spec_b)
    if na == 0 or nb == 0:
        return 0.0, 0
    best = -1.0
    best_off = 0
    if na <= nb:
        va = [x for fr in spec_a for x in fr]
        ma = sum(va) / len(va)
        va = [x - ma for x in va]
        norm_a = math.sqrt(sum(x * x for x in va))
        if norm_a < 1e-6:
            return 0.0, 0
        step = max(1, (nb - na) // 24) if nb - na > 24 else 1
        for off in range(0, nb - na + 1, step):
            vb = [x for fr in spec_b[off : off + na] for x in fr]
            mb = sum(vb) / len(vb)
            num = 0.0
            dn = 0.0
            for x, y in zip(va, vb):
                dy = y - mb
                num += x * dy
                dn += dy * dy
            c = num / (norm_a * math.sqrt(dn)) if dn > 1e-6 else 0.0
            if c > best:
                best = c
                best_off = off
        return best, best_off
    else:
        L = nb
        va = [x for fr in spec_a[:L] for x in fr]
        vb = [x for fr in spec_b for x in fr]
        ma = sum(va) / len(va)
        mb = sum(vb) / len(vb)
        num = sum((x - ma) * (y - mb) for x, y in zip(va, vb))
        da = math.sqrt(sum((x - ma) ** 2 for x in va))
        db = math.sqrt(sum((y - mb) ** 2 for y in vb))
        return (num / (da * db) if da > 1e-6 and db > 1e-6 else 0.0), 0


def load_mk64_bank(dump_bin: Path, rom_path: Path, ctl: str, tbl: str, out_dir: Path):
    out_dir.mkdir(exist_ok=True)
    subprocess.run([str(dump_bin), str(rom_path), ctl, tbl, str(out_dir)], check=True)
    bank = {}
    for line in (out_dir / "meta.txt").read_text().splitlines():
        inst_s, tun_s, lstart_s, lend_s, lcnt_s = line.split()
        inst = int(inst_s)
        tun = float(tun_s)
        raw = (out_dir / f"inst_{inst:03d}.s16").read_bytes()
        pcm = struct.unpack(f"<{len(raw)//2}h", raw)
        pk = max((abs(x) for x in pcm), default=1)
        st = 0
        en = len(pcm)
        while st < en - 64 and abs(pcm[st]) < pk // 64:
            st += 1
        while en > st + 64 and abs(pcm[en - 1]) < pk // 64:
            en -= 1
        trimmed = pcm[st:en]
        norm = [x / max(1, pk) for x in trimmed]
        bank[inst] = (tun, int(lcnt_s) != 0, int(lstart_s), len(pcm), norm)
    return bank


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["voices", "sfx"], default="voices")
    args = ap.parse_args()

    rom = Path("mksc.gba").read_bytes()
    syms = {}
    for line in subprocess.check_output(["arm-none-eabi-nm", "mksc.elf"], text=True).splitlines():
        p = line.split()
        if len(p) == 3:
            syms[p[2]] = int(p[0], 16)

    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        c_src = td_p / "dump.c"
        c_bin = td_p / "dump"
        c_src.write_text(DUMP_ALL_C)
        subprocess.run(["gcc", "-O2", str(c_src), "-o", str(c_bin)], check=True)

        us_bank = load_mk64_bank(c_bin, USA_ROM, "0x966260", "0x979aa0", td_p / "us")
        jp_bank = load_mk64_bank(c_bin, JPN_ROM, "0x965840", "0x979100", td_p / "jp")

        b13 = parse_mksc_bank(Path("sound/bank/bank_013.s"), syms, rom)
        b44 = parse_mksc_bank(Path("sound/bank/bank_044.s"), syms, rom)
        b45 = parse_mksc_bank(Path("sound/bank/bank_045.s"), syms, rom)

        if args.mode == "voices":
            targets = [("B0", *e) for e in b13 if ("B0", e[0]) in MKSC_VOICE_CHAR] + [
                ("B1_V", *e) for e in b44 if ("B1_V", e[0]) in MKSC_VOICE_CHAR
            ]
            semitones = [-5, -4, -3, -2, -1, 0, 1, 2]
            spec_cache = {}
            print(f"{'Grp':5s} {'V#':3s} {'Char':6s} {'Wave':8s} {'GBAHz':5s} {'Gms':4s} {'RMS':4s} | {'ROM':3s} {'Inst':4s} {'Semi':4s} {'EffHz':5s} {'Corr':5s} {'Mms':4s} {'Off':4s} | {'2nd'}")
            print("-" * 108)
            for grp, vnum, wsym, rate, size, looped, loop, pcm in targets:
                ch = MKSC_VOICE_CHAR[(grp, vnum)]
                pk = max((abs(x) for x in pcm), default=1)
                rms = math.sqrt(sum(x * x for x in pcm) / max(1, len(pcm)))
                norm = [x / max(1, pk) for x in pcm]
                spec_g = compute_spec(resample_linear(norm, rate, 8000.0))
                g_ms = size / rate * 1000.0

                cands, jp_diff = CHAR_GROUPS[ch]
                roms_to_try = [("JP", jp_bank), ("US", us_bank)] if jp_diff else [("US", us_bank)]

                scores = []
                for rname, bk in roms_to_try:
                    for inst in cands:
                        if inst not in bk:
                            continue
                        tun, m_loop, _, _, m_norm = bk[inst]
                        for st in semitones:
                            eff_rate = 32000.0 * tun * (2.0 ** (st / 12.0))
                            m_ms = len(m_norm) / eff_rate * 1000.0
                            if m_ms < g_ms * 0.45:
                                continue
                            ckey = (rname, inst, st)
                            if ckey not in spec_cache:
                                spec_cache[ckey] = compute_spec(resample_linear(m_norm, eff_rate, 8000.0))
                            c, off = spec_corr(spec_g, spec_cache[ckey])
                            scores.append((c, rname, inst, st, eff_rate, m_ms, off * 8.0))
                scores.sort(reverse=True)
                best = scores[0]
                second = next((s for s in scores[1:] if s[2] != best[2]), scores[1])
                c1, r1, i1, s1, hz1, m1, o1 = best
                c2, r2, i2, s2, hz2, m2, o2 = second
                print(f"{grp:5s} {vnum:3d} {ch:6s} {wsym:8s} {rate:5.0f} {g_ms:4.0f} {rms:4.1f} | {r1:3s} {i1:4d} {s1:+4d} {hz1:5.0f} {c1:5.2f} {m1:4.0f} {o1:4.0f} | {r2} i{i2} ({c2:.2f} @{s2:+d}st)")
        else:
            # SFX mode: non-voice entries in bank_044 and bank_045 against non-voice MK64 Bank 0 SFX (68..98 + 0..125)
            targets = [("B44", *e) for e in b44 if not (20 <= e[0] <= 27)] + [("B45", *e) for e in b45]
            semitones = [-6, -4, -3, -2, -1, 0, 1, 2, 3, 4, 6]
            # Precompute specs for all MK64 USA Bank 0 instruments at native rate + semitones for non-voice slots (68..99)
            sfx_insts = [i for i in sorted(us_bank.keys()) if (i >= 68 and i <= 99) or i in (0, 1, 2, 3)]
            print(f"Scanning {len(targets)} MKSC SFX against {len(sfx_insts)} MK64 Bank 0 SFX instruments...")
            pre = []
            for inst in sfx_insts:
                tun, m_loop, _, _, m_norm = us_bank[inst]
                for st in semitones:
                    eff_rate = 32000.0 * tun * (2.0 ** (st / 12.0))
                    m_ms = len(m_norm) / eff_rate * 1000.0
                    spec_m = compute_spec(resample_linear(m_norm, eff_rate, 8000.0))
                    pre.append((inst, st, eff_rate, m_ms, m_loop, spec_m))

            print(f"{'Grp':4s} {'V#':3s} {'Wave':8s} {'GBAHz':5s} {'Gms':4s} {'Lp':2s} {'RMS':4s} | {'Inst':4s} {'Semi':4s} {'EffHz':5s} {'Corr':5s} {'Mms':4s} {'ML':2s} {'Off':4s} | {'2nd'}")
            print("-" * 108)
            for grp, vnum, wsym, rate, size, looped, loop, pcm in targets:
                pk = max((abs(x) for x in pcm), default=1)
                rms = math.sqrt(sum(x * x for x in pcm) / max(1, len(pcm)))
                norm = [x / max(1, pk) for x in pcm]
                spec_g = compute_spec(resample_linear(norm, rate, 8000.0))
                g_ms = size / rate * 1000.0
                scores = []
                for inst, st, eff_rate, m_ms, m_loop, spec_m in pre:
                    if m_ms < g_ms * 0.4:
                        continue
                    c, off = spec_corr(spec_g, spec_m)
                    scores.append((c, inst, st, eff_rate, m_ms, m_loop, off * 8.0))
                scores.sort(reverse=True)
                best = scores[0]
                second = next((s for s in scores[1:] if s[1] != best[1]), scores[1])
                c1, i1, s1, hz1, m1, ml1, o1 = best
                c2, i2, s2, hz2, m2, ml2, o2 = second
                print(f"{grp:4s} {vnum:3d} {wsym:8s} {rate:5.0f} {g_ms:4.0f} {'Y' if looped else 'N':2s} {rms:4.1f} | {i1:4d} {s1:+4d} {hz1:5.0f} {c1:5.2f} {m1:4.0f} {'Y' if ml1 else 'N':2s} {o1:4.0f} | i{i2} ({c2:.2f} @{s2:+d}st)")


if __name__ == "__main__":
    main()
