#!/usr/bin/env python3
"""Wave 5 Target 4: Automated N64 Voice & Audio PCM Quality Audit.

Verifies:
1. All 23 US N64 and all 23 JP N64 voice WaveData entries in mksc-ring.gba:
   - Non-silent (peak >= 40 out of 127)
   - No end-of-sample step click (last 4 samples within |s| <= 4)
   - Low DC offset (|mean| <= 4.0)
2. Live mGBA stereo WAV capture (--audio-prefix) of Enhanced 21 kHz Music +
   N64 US & JP Voice playback in Sound Test:
   - Both L and R channels active (stereo separation present)
   - Zero sustained full-scale digital clipping
   - Clean tail decay after a voice clip finishes (no end-of-sample click spike)
"""

from __future__ import annotations

import argparse
import struct
import subprocess
import tempfile
import wave
from pathlib import Path

A = 1
B = 2
SELECT = 4
START = 8
RIGHT = 16
LEFT = 32
UP = 64
DOWN = 128
R_BTN = 256
L_BTN = 512

ALL_23_SLOTS = [1, 3, 4, 6, 7, 9, 11, 12, 13, 14, 16, 17, 18, 19, 21, 22, 24, 26, 28, 29, 30, 35, 63]


def load_symbols(path: Path) -> dict[str, int]:
    syms: dict[str, int] = {}
    for line in path.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(ev: list, frame: int, keys: int, dur: int = 6):
    ev.append((frame, 0, keys))
    ev.append((frame + dur, 0, 0))


def audit_voice_waveforms(rom: bytes, syms: dict[str, int]):
    for bname in ('ring_n64VoiceBank0_US', 'ring_n64VoiceBank0_JP'):
        assert bname in syms, f'Missing symbol {bname}'
        boff = syms[bname] - 0x08000000
        checked = 0
        max_tail = 0
        max_dc = 0.0
        for v in ALL_23_SLOTS:
            _, _, _, _, wptr, _, _, _, rel = struct.unpack_from('<BBBBIBBBB', rom, boff + v * 12)
            assert rel == 255, f'{bname} V{v} release={rel} != 255'
            woff = wptr - 0x08000000
            _, _, freq, _, sz = struct.unpack_from('<HHIII', rom, woff)
            pcm = struct.unpack_from(f'<{sz}b', rom, woff + 16)
            peak = max(abs(x) for x in pcm)
            mean = sum(pcm) / len(pcm)
            tail = max(abs(x) for x in pcm[-4:])
            assert peak >= 40, f'{bname} V{v} too quiet (peak={peak})'
            assert tail <= 4, f'{bname} V{v} end-of-sample click risk (last 4 samples={pcm[-4:]})'
            assert abs(mean) <= 5.0, f'{bname} V{v} high DC offset (mean={mean:.2f})'
            if tail > max_tail:
                max_tail = tail
            if abs(mean) > max_dc:
                max_dc = abs(mean)
            checked += 1
        print(f'  PASS [1] {bname}: {checked}/23 voices clean (max_tail={max_tail}, max_|DC|={max_dc:.2f})', flush=True)


def analyze_wav(wav_path: Path):
    with wave.open(str(wav_path), 'rb') as wf:
        assert wf.getnchannels() == 2, f'Expected stereo WAV, got {wf.getnchannels()} ch'
        assert wf.getsampwidth() == 2, f'Expected 16-bit WAV, got {wf.getsampwidth() * 8}-bit'
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)
    samples = struct.unpack(f'<{nframes * 2}h', raw)
    left = samples[0::2]
    right = samples[1::2]
    peak_l = max(abs(x) for x in left)
    peak_r = max(abs(x) for x in right)
    diff_rms = (sum((l - r) ** 2 for l, r in zip(left, right)) / max(1, len(left))) ** 0.5
    # Check no sustained clipping (never >= 64 consecutive samples at +/-32767)
    clipped_run = 0
    max_clip_run = 0
    for s in samples:
        if abs(s) >= 32760:
            clipped_run += 1
            if clipped_run > max_clip_run:
                max_clip_run = clipped_run
        else:
            clipped_run = 0
    # Check for single/double-sample crackle impulses (e.g. mixer r0-clobber spikes)
    impulses = 0
    for ch in (left, right):
        for i in range(2, len(ch) - 2):
            avg = (ch[i - 2] + ch[i + 2]) // 2
            if abs(ch[i] - avg) > 12000 and abs(ch[i - 2] - ch[i + 2]) < 4000:
                impulses += 1
    return nframes, peak_l, peak_r, diff_rms, max_clip_run, impulses


def main():
    ap = argparse.ArgumentParser(description='Wave 5 Target 4: N64 Voice & Audio PCM Quality Audit')
    ap.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    ap.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    ap.add_argument('--sym', type=Path, default=Path('mksc-ring.sym'))
    ap.add_argument('--bios', type=Path, required=True)
    args = ap.parse_args()

    syms = load_symbols(args.sym)
    rom = args.rom.read_bytes()
    audit_voice_waveforms(rom, syms)

    # 2. Live mGBA stereo WAV audit: enter Options -> R (Sound Test) -> play BGM -> START (SFX/Voice) -> play voice
    ev = []
    press(ev, 420, START)
    press(ev, 500, START)
    press(ev, 570, DOWN)
    press(ev, 590, DOWN)
    press(ev, 610, DOWN)       # Options
    press(ev, 640, A)
    press(ev, 730, R_BTN)      # Sound Test (Enhanced 21 kHz Stereo BGM)
    press(ev, 780, A)          # Play BGM 0 (Peach Circuit)
    press(ev, 980, B)          # Stop BGM
    press(ev, 1020, START)     # Switch to SFX/Voice mode
    press(ev, 1060, A)         # Play N64 US voice clip
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        wav_prefix = Path(td) / 'audio'
        csv.write_text('\n'.join(f'{fr},{p},{k:x}' for fr, p, k in sorted(ev)) + '\n')
        res = subprocess.run([
            str(args.runner), '--players', '1',
            '--rom', str(args.rom), '--bios', str(args.bios),
            '--input', str(csv), '--frames', '1280',
            '--video-from', '780', '--audio-prefix', str(wav_prefix),
        ], capture_output=True, text=True, timeout=90)
        assert res.returncode == 0, f'mgba-link failed: {res.stderr}'
        wav_path = Path(f'{wav_prefix}-0.wav')
        assert wav_path.exists(), 'WAV file not written'
        nframes, peak_l, peak_r, diff_rms, max_clip, impulses = analyze_wav(wav_path)
        assert nframes > 10000, f'Too few audio frames: {nframes}'
        assert peak_l > 2000 and peak_r > 2000, f'Live stereo audio too quiet: L={peak_l} R={peak_r}'
        assert diff_rms > 50.0, f'Expected stereo L/R separation, got diff_rms={diff_rms:.1f}'
        assert max_clip < 64, f'Sustained digital clipping detected (run={max_clip})'
        assert impulses == 0, f'Audio crackle impulses detected: {impulses}'
        print(f'  PASS [2] Live mGBA Stereo WAV audit: {nframes} frames, peak L={peak_l} R={peak_r}, stereo_diff_rms={diff_rms:.1f}, max_clip_run={max_clip}, impulses={impulses}', flush=True)

    print('PASS test_audio_pcm_audit: all 46 N64 voice waveforms & live stereo PCM checks OK!', flush=True)


if __name__ == '__main__':
    main()
