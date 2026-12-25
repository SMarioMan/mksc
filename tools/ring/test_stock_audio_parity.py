#!/usr/bin/env python3
"""Verify Definitive Edition in Stock Audio mode matches real stock MKSC PCM.

Records actual mGBA WAV output (via mgba-link) on:
  1. Vanilla stock mksc.gba (verified against rom.sha1 if present)
  2. Definitive Edition toggled to AUDIO QUALITY = STOCK (saved via Options menu)
     - Both STEREO PANNING = OFF (mono baseline) and STEREO PANNING = ON
  3. Definitive Edition in AUDIO QUALITY = RESTORED (negative control)

Compares Title Screen music PCM waveform correlation, RMS loudness delta,
peak/clipping, sample-exact error, and gSoundInfo mixer configuration.
"""
import argparse
import hashlib
import json
import math
import struct
import subprocess
import tempfile
import wave
from pathlib import Path

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))
SETTINGS_MAGIC = 0x54534B4D


def load_symbols(path: Path):
    text = subprocess.check_output(['arm-none-eabi-nm', '-n', str(path)], text=True) \
        if path.suffix == '.elf' else path.read_text()
    syms = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(events, player, frame, keys, dur=6):
    events.append((frame, player, keys))
    events.append((frame + dur, player, 0))


def run_emu(runner, bios, rom, frames, events, audio_prefix=None, dump_addr=None,
            dump_words=1, save_file=None):
    with tempfile.TemporaryDirectory() as td:
        csv_path = Path(td) / 'in.csv'
        csv_path.write_text(''.join(f'{f},{p},{k:x}\n' for f, p, k in sorted(events)))
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv_path), '--frames', str(frames),
        ]
        if audio_prefix is not None:
            cmd += ['--audio-prefix', str(audio_prefix)]
        if dump_addr is not None:
            cmd += ['--dump', hex(dump_addr), '--dump-words', str(dump_words)]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if proc.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({proc.returncode}): {proc.stderr}\n{proc.stdout}')
        data = json.loads(proc.stdout)
        return data['nodes'][0].get('dump', [])


def read_wav(path: Path):
    with wave.open(str(path), 'rb') as w:
        ch = w.getnchannels()
        sw = w.getsampwidth()
        rate = w.getframerate()
        n = w.getnframes()
        raw = w.readframes(n)
    assert ch == 2 and sw == 2, (ch, sw)
    samples = struct.unpack(f'<{n * 2}h', raw)
    left = samples[0::2]
    right = samples[1::2]
    return rate, left, right


def rms(xs):
    if not xs:
        return 0.0
    return math.sqrt(sum(x * x for x in xs) / len(xs))


def db(val, ref=32768.0):
    if val <= 0.0:
        return -120.0
    return 20.0 * math.log10(val / ref)


def slice_window(left, right, rate, start_s, dur_s):
    s = int(start_s * rate)
    e = min(len(left), s + int(dur_s * rate))
    return left[s:e], right[s:e]


def compare_pair(a_l, a_r, b_l, b_r, rate, max_lag_frames=20):
    """Compare stereo PCM windows allowing a small integer sample/frame lag."""
    # Coarse search on mono sum with stride 4, then fine +/-4 around best lag.
    a_m = [0.5 * (x + y) for x, y in zip(a_l, a_r)]
    b_m = [0.5 * (x + y) for x, y in zip(b_l, b_r)]
    n = min(len(a_m), len(b_m))
    max_lag = min(int(rate * max_lag_frames / 60.0), n // 4)
    # Use a 2-second central window for correlation speed.
    win = min(int(rate * 2.0), n - 2 * max_lag)
    base = max_lag

    def corr_at(lag, step=1):
        num = 0.0
        da = 0.0
        db_ = 0.0
        for i in range(0, win, step):
            x = a_m[base + i]
            y = b_m[base + i + lag]
            num += x * y
            da += x * x
            db_ += y * y
        denom = math.sqrt(da * db_)
        return num / denom if denom > 0 else 0.0

    best_lag = 0
    best_c = -2.0
    # Scan every 8 samples first (fast, catches any multi-frame boot offset).
    for lag in range(-max_lag, max_lag + 1, 8):
        c = corr_at(lag, step=16)
        if c > best_c:
            best_c = c
            best_lag = lag
    # Refine +/-16 samples at full 1-sample resolution.
    lo = max(-max_lag, best_lag - 16)
    hi = min(max_lag, best_lag + 16)
    for lag in range(lo, hi + 1):
        c = corr_at(lag, step=4)
        if c > best_c:
            best_c = c
            best_lag = lag

    # Compute exact metrics at best_lag over full overlapping window.
    start_a = max(0, -best_lag)
    start_b = max(0, best_lag)
    length = min(len(a_l) - start_a, len(b_l) - start_b)
    diff_sq = 0.0
    max_diff = 0
    exact = 0
    exact_pm1 = 0
    sum_l_sq = 0.0
    sum_r_sq = 0.0
    ref_l_sq = 0.0
    ref_r_sq = 0.0
    peak_a = 0
    peak_b = 0
    for i in range(length):
        al, ar = a_l[start_a + i], a_r[start_a + i]
        bl, br = b_l[start_b + i], b_r[start_b + i]
        dl = al - bl
        dr = ar - br
        if dl == 0 and dr == 0:
            exact += 1
            exact_pm1 += 1
        elif i > 0 and i + 1 < length:
            bi = start_b + i
            if ((al == bl or al == b_l[bi - 1] or al == b_l[bi + 1]) and
                (ar == br or ar == b_r[bi - 1] or ar == b_r[bi + 1])):
                exact_pm1 += 1
        md = max(abs(dl), abs(dr))
        if md > max_diff:
            max_diff = md
        diff_sq += 0.5 * (dl * dl + dr * dr)
        sum_l_sq += al * al
        sum_r_sq += ar * ar
        ref_l_sq += bl * bl
        ref_r_sq += br * br
        peak_a = max(peak_a, abs(al), abs(ar))
        peak_b = max(peak_b, abs(bl), abs(br))

    rms_a = math.sqrt(0.5 * (sum_l_sq + sum_r_sq) / max(1, length))
    rms_b = math.sqrt(0.5 * (ref_l_sq + ref_r_sq) / max(1, length))
    rms_err = math.sqrt(diff_sq / max(1, length))
    snr_db = 20.0 * math.log10(rms_a / rms_err) if rms_err > 0 else float('inf')
    loud_delta_db = (20.0 * math.log10(rms_b / rms_a)) if (rms_a > 0 and rms_b > 0) else 0.0

    return {
        'lag_samples': best_lag,
        'lag_ms': round(1000.0 * best_lag / rate, 3),
        'correlation': round(best_c, 6),
        'exact_stereo_pct': round(100.0 * exact / max(1, length), 2),
        'exact_pm1_pct': round(100.0 * exact_pm1 / max(1, length), 4),
        'max_abs_diff': max_diff,
        'rms_stock_db': round(db(rms_a), 2),
        'rms_test_db': round(db(rms_b), 2),
        'loudness_delta_db': round(loud_delta_db, 3),
        'rms_err': round(rms_err, 2),
        'snr_db': round(snr_db, 2) if math.isfinite(snr_db) else 'inf',
        'peak_stock': peak_a,
        'peak_test': peak_b,
        'compared_samples': length,
    }


def save_options_mode(runner, bios, rom, sav_path, toggle_audio, toggle_stereo):
    ev = []
    # Title -> Options (row 3: Single/Multi/Link/Options)
    press(ev, 0, 420, START)
    press(ev, 0, 500, START)
    press(ev, 0, 570, DOWN)
    press(ev, 0, 590, DOWN)
    press(ev, 0, 610, DOWN)
    press(ev, 0, 640, A)
    # Row 4: AUDIO QUALITY, Row 5: STEREO
    f = 730
    for _ in range(4):
        press(ev, 0, f, DOWN)
        f += 18
    if toggle_audio:
        press(ev, 0, f, RIGHT)
        f += 20
    if toggle_stereo:
        press(ev, 0, f, DOWN)
        f += 18
        press(ev, 0, f, RIGHT)
        f += 20
    press(ev, 0, f + 20, B)
    run_emu(runner, bios, rom, f + 130, ev, save_file=sav_path)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', required=True, type=Path)
    p.add_argument('--bios', required=True, type=Path)
    p.add_argument('--stock-rom', required=True, type=Path)
    p.add_argument('--stock-elf', required=True, type=Path)
    p.add_argument('--ring-rom', required=True, type=Path)
    p.add_argument('--ring-elf', required=True, type=Path)
    p.add_argument('--results', required=True, type=Path)
    p.add_argument('--frames', type=int, default=650)
    a = p.parse_args()
    a.results.mkdir(parents=True, exist_ok=True)

    stock_syms = load_symbols(a.stock_elf)
    ring_syms = load_symbols(a.ring_elf)
    settings_addr = ring_syms.get('gSave', 0x02032B80) + 0x8D0

    # Check stock ROM hash if rom.sha1 exists next to it.
    sha1_file = a.stock_rom.parent / 'rom.sha1'
    stock_sha1 = hashlib.sha1(a.stock_rom.read_bytes()).hexdigest()
    if sha1_file.exists():
        expected = sha1_file.read_text().strip().split()[0]
        assert stock_sha1 == expected, f'Stock ROM SHA1 mismatch: {stock_sha1} != {expected}'

    # 1. Create saved configs via the REAL Options menu.
    sav_stock_mono = a.results / 'def-stock-mono.sav'
    sav_stock_stereo = a.results / 'def-stock-stereo.sav'
    for s in (sav_stock_mono, sav_stock_stereo):
        if s.exists():
            s.unlink()

    save_options_mode(a.runner, a.bios, a.ring_rom, sav_stock_mono, toggle_audio=True, toggle_stereo=True)
    save_options_mode(a.runner, a.bios, a.ring_rom, sav_stock_stereo, toggle_audio=True, toggle_stereo=False)

    # Verify the saved RingSettings flags after reboot!
    dump_mono = run_emu(a.runner, a.bios, a.ring_rom, 400, [], dump_addr=settings_addr, dump_words=2, save_file=sav_stock_mono)
    dump_stereo = run_emu(a.runner, a.bios, a.ring_rom, 400, [], dump_addr=settings_addr, dump_words=2, save_file=sav_stock_stereo)
    assert dump_mono[0] == SETTINGS_MAGIC, f'Bad magic in mono sav: {hex(dump_mono[0])}'
    assert dump_stereo[0] == SETTINGS_MAGIC, f'Bad magic in stereo sav: {hex(dump_stereo[0])}'
    flags_mono = (dump_mono[1] >> 16) & 0xFFFF
    flags_stereo = (dump_stereo[1] >> 16) & 0xFFFF
    assert (flags_mono & (1 << 2)) == 0, f'Expected RESTORED_AUDIO=0 in mono sav, flags={hex(flags_mono)}'
    assert (flags_mono & (1 << 3)) == 0, f'Expected STEREO_PANNING=0 in mono sav, flags={hex(flags_mono)}'
    assert (flags_stereo & (1 << 2)) == 0, f'Expected RESTORED_AUDIO=0 in stereo sav, flags={hex(flags_stereo)}'
    assert (flags_stereo & (1 << 3)) != 0, f'Expected STEREO_PANNING=1 in stereo sav, flags={hex(flags_stereo)}'

    # 2. Record Title Screen music PCM on all 4 configurations.
    sinfo_stock = run_emu(a.runner, a.bios, a.stock_rom, a.frames, [],
                          audio_prefix=a.results / 'stock',
                          dump_addr=stock_syms['gSoundInfo'], dump_words=4)
    sinfo_mono = run_emu(a.runner, a.bios, a.ring_rom, a.frames, [],
                         audio_prefix=a.results / 'def_stock_mono',
                         dump_addr=ring_syms['gSoundInfo'], dump_words=4,
                         save_file=sav_stock_mono)
    sinfo_stereo = run_emu(a.runner, a.bios, a.ring_rom, a.frames, [],
                           audio_prefix=a.results / 'def_stock_stereo',
                           dump_addr=ring_syms['gSoundInfo'], dump_words=4,
                           save_file=sav_stock_stereo)
    sinfo_restored = run_emu(a.runner, a.bios, a.ring_rom, a.frames, [],
                             audio_prefix=a.results / 'def_restored',
                             dump_addr=ring_syms['gSoundInfo'], dump_words=4)

    def parse_sinfo(words):
        # SoundInfo layout:
        #   +0x00 ident (u32)
        #   +0x04 pcmDmaCounter(u8), reverb(u8), maxChans(u8), masterVolume(u8)
        #   +0x08 freq(u8), mode(u8), c15(u8), pcmDmaPeriod(u8)
        #   +0x0C maxLines(u8), gap[3]
        return {
            'ident': hex(words[0]),
            'reverb': (words[1] >> 8) & 0xFF,
            'maxChans': (words[1] >> 16) & 0xFF,
            'masterVol': (words[1] >> 24) & 0xFF,
            'freq': words[2] & 0xFF,
            'mode': (words[2] >> 8) & 0xFF,
            'c15': (words[2] >> 16) & 0xFF,
            'pcmDmaPeriod': (words[2] >> 24) & 0xFF,
        }

    rate_s, s_l, s_r = read_wav(a.results / 'stock-0.wav')
    rate_m, m_l, m_r = read_wav(a.results / 'def_stock_mono-0.wav')
    rate_st, st_l, st_r = read_wav(a.results / 'def_stock_stereo-0.wav')
    rate_re, re_l, re_r = read_wav(a.results / 'def_restored-0.wav')
    assert rate_s == rate_m == rate_st, (rate_s, rate_m, rate_st)

    def find_music_onset(l, r_, rate, start_s=4.5, thresh=200):
        s = int(start_s * rate)
        # Skip brief pre-title transition bursts by requiring sustained energy
        # across the next 50 ms (>= 10% of samples above threshold).
        span = max(1, int(0.05 * rate))
        min_hits = max(1, span // 10)
        for i in range(s, len(l) - span):
            if abs(l[i]) > thresh or abs(r_[i]) > thresh:
                hits = sum(1 for k in range(i, i + span, 8)
                           if abs(l[k]) > thresh or abs(r_[k]) > thresh)
                if hits * 8 >= min_hits:
                    return i
        return s

    def stereo_width(l, r_, start, length):
        e = sum((l[start + i] - r_[start + i]) ** 2 for i in range(length))
        m = max(abs(l[start + i] - r_[start + i]) for i in range(length))
        return {'lr_rms': round(math.sqrt(e / max(1, length)), 2), 'lr_max': m}

    # 1. Boot intro window (0.0s .. 4.0s, unshifted).
    intro_len = int(4.0 * rate_s)
    intro_mono = compare_pair(s_l[:intro_len], s_r[:intro_len],
                              m_l[:intro_len], m_r[:intro_len], rate_s, max_lag_frames=1)
    intro_stereo = compare_pair(s_l[:intro_len], s_r[:intro_len],
                                st_l[:intro_len], st_r[:intro_len], rate_s, max_lag_frames=1)

    # 2. Title Screen music window (onset-aligned after intro silence).
    os_ = find_music_onset(s_l, s_r, rate_s, 4.5)
    om_ = find_music_onset(m_l, m_r, rate_m, 4.5)
    ost_ = find_music_onset(st_l, st_r, rate_st, 4.5)
    ore_ = find_music_onset(re_l, re_r, rate_re, 4.5)
    win = min(int(3.5 * rate_s), len(s_l) - os_, len(m_l) - om_, len(st_l) - ost_)

    ws_l, ws_r = s_l[os_:os_ + win], s_r[os_:os_ + win]
    wm_l, wm_r = m_l[om_:om_ + win], m_r[om_:om_ + win]
    wst_l, wst_r = st_l[ost_:ost_ + win], st_r[ost_:ost_ + win]
    re_win = min(int(3.5 * rate_re), len(re_l) - ore_)
    wre_l, wre_r = re_l[ore_:ore_ + re_win], re_r[ore_:ore_ + re_win]
    if rate_re != rate_s and rate_s == 2 * rate_re:
        wre_l = tuple(x for v in wre_l for x in (v, v))
        wre_r = tuple(x for v in wre_r for x in (v, v))

    cmp_mono = compare_pair(ws_l, ws_r, wm_l, wm_r, rate_s, max_lag_frames=1)
    cmp_stereo = compare_pair(ws_l, ws_r, wst_l, wst_r, rate_s, max_lag_frames=1)
    cmp_restored = compare_pair(ws_l, ws_r, wre_l[:win], wre_r[:win], rate_s, max_lag_frames=1)

    report = {
        'stock_sha1': stock_sha1,
        'wav_rates': {'stock': rate_s, 'def_stock_mono': rate_m, 'def_stock_stereo': rate_st, 'def_restored': rate_re},
        'gSoundInfo': {
            'stock': parse_sinfo(sinfo_stock),
            'def_stock_mono': parse_sinfo(sinfo_mono),
            'def_stock_stereo': parse_sinfo(sinfo_stereo),
            'def_restored': parse_sinfo(sinfo_restored),
        },
        'stereo_width_title': {
            'stock': stereo_width(s_l, s_r, os_, win),
            'def_stock_mono': stereo_width(m_l, m_r, om_, win),
            'def_stock_stereo': stereo_width(st_l, st_r, ost_, win),
        },
        'intro_vs_stock': {
            'def_stock_mono': intro_mono,
            'def_stock_stereo': intro_stereo,
        },
        'title_vs_stock': {
            'def_stock_mono': cmp_mono,
            'def_stock_stereo': cmp_stereo,
            'def_restored_control': cmp_restored,
        },
    }
    (a.results / 'report.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))

    # Assertions:
    # 1. Mixer config (freq, mode, pcmDmaPeriod, reverb, maxChans, masterVol) must match stock.
    for key in ('def_stock_mono', 'def_stock_stereo'):
        got = report['gSoundInfo'][key]
        exp = report['gSoundInfo']['stock']
        for field in ('freq', 'mode', 'pcmDmaPeriod', 'reverb', 'maxChans', 'masterVol'):
            assert got[field] == exp[field], f'{key} {field} mismatch: {got[field]} != {exp[field]}'
    assert report['gSoundInfo']['def_restored']['freq'] != report['gSoundInfo']['stock']['freq'], (
        'Restored control did not switch frequency!')

    # 2. Boot intro must be bit-exact.
    assert intro_mono['exact_stereo_pct'] == 100.0 and intro_mono['max_abs_diff'] == 0, intro_mono
    assert intro_stereo['exact_stereo_pct'] == 100.0 and intro_stereo['max_abs_diff'] == 0, intro_stereo

    # 3. Stock mode (mono) must match stock MKSC identically on Title Screen music too.
    #    DirectSound PCM is bit-exact; allow <=0.5% for ~1-scanline (~0.1 ms) main-loop
    #    VCOUNT differences when m4aSoundMain writes GB PSG note-on registers (NR14/NR24/NR44).
    assert report['stereo_width_title']['def_stock_mono']['lr_rms'] == 0.0, 'Mono mode leaked stereo!'
    assert cmp_mono['correlation'] >= 0.999 and cmp_mono['exact_pm1_pct'] >= 99.5, (
        f'FAIL: Title music deviates from stock (check reverb / linear interp): {cmp_mono}')
    assert abs(cmp_mono['loudness_delta_db']) <= 0.05, f'Loudness mismatch: {cmp_mono}'
    # Negative control: Restored 21 kHz mode must be clearly distinct.
    assert cmp_restored['correlation'] < 0.5, f'Restored control unexpectedly matched stock: {cmp_restored}'

    print('PASS stock audio parity verified against real stock mksc.gba!')


if __name__ == '__main__':
    main()
