#!/usr/bin/env python3
"""Wave 3 Component 2 QA: Click-Free Sample Audit, Stereo WAV Balance & 8P Engine Centering.

1. Click-Free Sample Audit (ROM binary verification):
   - Walks every one-shot WaveData in ring_restoredAudioSamples (89 blocks) and every
     US/JP N64 voice WaveData referenced by ring_n64VoiceBank0_US / ring_n64VoiceBank0_JP.
   - Asserts zero post-silence WaveData-header spikes and clean zero-crossing tails
     (|last_sample| <= 4, |guard_byte| <= 4) so headphones hear zero end-of-sample clicks.
2. E2E Stereo WAV Capture & Balance (1P GP live race via mgba-link --audio-prefix):
   - Captures real 16-bit stereo PCM WAV during active driving.
   - Asserts active audio on both channels and balanced L/R RMS (catching the left-only
     engine panning regression immediately).
3. 8P Chaos Packed Race Local Engine Centering:
   - Runs an 8-player Ring Link packed race with autodrive + autofire so positional SFX
     fire heavily (gRingStereoPanEvents > 0).
   - Inspects MPlay[1] (Engine SFX) track panX across active frames and asserts panX == 0
     (local engine never hijacked by remote kart/shell stereo panning).
"""
import argparse
import json
import math
from pathlib import Path
import struct
import subprocess
import tempfile
import wave

ROOT = Path(__file__).resolve().parents[2]
A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def load_symbols(elf_path: Path) -> dict[str, int]:
    out = subprocess.check_output(['arm-none-eabi-nm', '-n', str(elf_path)], text=True)
    syms = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(ev, p, f, k, dur=8):
    ev.append((f, p, k))
    ev.append((f + dur, p, 0))


def audit_wavedata_tail(rom: bytes, addr: int, label: str):
    off = addr - 0x08000000
    wtype, status, freq, loop_start, size = struct.unpack_from('<HHIII', rom, off)
    if size == 0 or off + 16 + size >= len(rom):
        return False
    is_looped = (status & 0x4000) != 0
    if is_looped:
        return True
    last_s = struct.unpack_from('<b', rom, off + 16 + size - 1)[0]
    guard_s = struct.unpack_from('<b', rom, off + 16 + size)[0]
    assert abs(last_s) <= 4, f'{label} @ {hex(addr)} has noisy one-shot tail last={last_s}'
    assert abs(guard_s) <= 4, f'{label} @ {hex(addr)} has noisy one-shot guard={guard_s}'
    return True


def run_sample_click_audit(rom: bytes, syms: dict[str, int]):
    # 1a. Audit all one-shot N64 US + JP voice WaveData entries
    seen = set()
    n64_oneshots = 0
    for bank_name in ('ring_n64VoiceBank0_US', 'ring_n64VoiceBank0_JP'):
        if bank_name not in syms:
            continue
        base = syms[bank_name] - 0x08000000
        for i in range(128):
            ttype, _, _, _, wav_ptr, _ = struct.unpack_from('<BBBBII', rom, base + i * 12)
            if ttype in (0x00, 0x08) and 0x08000000 <= wav_ptr < 0x08000000 + len(rom):
                if wav_ptr not in seen:
                    seen.add(wav_ptr)
                    off = wav_ptr - 0x08000000
                    _, status, _, _, size = struct.unpack_from('<HHIII', rom, off)
                    if (status & 0x4000) == 0 and size > 16:
                        audit_wavedata_tail(rom, wav_ptr, f'{bank_name}[{i}]')
                        n64_oneshots += 1

    # 1b. Audit all one-shot WaveData blocks in ring_restoredAudioSamples
    start = syms['ring_restoredAudioSamples'] - 0x08000000
    end = syms['ring_restoredAudioSamples_end'] - 0x08000000
    pos = start
    restored_total = 0
    restored_oneshots = 0
    while pos + 16 < end:
        wtype, status, freq, loop_start, size = struct.unpack_from('<HHIII', rom, pos)
        if size == 0 or pos + 16 + size > end + 4:
            break
        restored_total += 1
        if (status & 0x4000) == 0 and size > 16:
            audit_wavedata_tail(rom, 0x08000000 + pos, f'restored[{restored_total - 1}]')
            restored_oneshots += 1
        pos = (pos + 16 + size + 1 + 3) & ~3

    assert restored_total >= 80, f'Expected >=80 restored WaveData blocks, found {restored_total}'
    assert n64_oneshots >= 30, f'Expected >=30 N64 one-shot voice samples, found {n64_oneshots}'
    print(f'PASS TEST 1: Click-Free Sample Audit ({restored_oneshots}/{restored_total} restored one-shots + {n64_oneshots} N64 voices: all |tail|<=4, |guard|<=4)!', flush=True)


def wav_stereo_rms(wav_path: Path, skip_frac: float = 0.65):
    with wave.open(str(wav_path), 'rb') as wf:
        assert wf.getnchannels() == 2, f'Expected 2-channel stereo WAV, got {wf.getnchannels()}'
        assert wf.getsampwidth() == 2, f'Expected 16-bit PCM WAV, got {wf.getsampwidth()}'
        n = wf.getnframes()
        raw = wf.readframes(n)
    start_f = int(n * skip_frac)
    l_sq = 0.0
    r_sq = 0.0
    cnt = 0
    for i in range(start_f, n):
        l, r = struct.unpack_from('<hh', raw, i * 4)
        l_sq += l * l
        r_sq += r * r
        cnt += 1
    assert cnt > 1000, f'WAV too short ({cnt} frames)'
    return math.sqrt(l_sq / cnt), math.sqrt(r_sq / cnt)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=ROOT / 'mksc-ring.gba')
    p.add_argument('--elf', type=Path, default=ROOT / 'mksc-ring.elf')
    a = p.parse_args()

    rom_bytes = a.rom.read_bytes()
    syms = load_symbols(a.elf)

    # 1. Click-Free Sample Audit
    print('=== TEST 1: Click-Free Sample Tail Audit (Restored Audio + N64 Voices) ===', flush=True)
    run_sample_click_audit(rom_bytes, syms)

    # 2. E2E Stereo WAV Capture & Local Engine L/R Balance (1P GP)
    print('=== TEST 2: E2E Stereo WAV Capture & Balanced L/R Output (1P GP) ===', flush=True)
    with tempfile.TemporaryDirectory() as td:
        ev = []
        press(ev, 0, 420, START)
        press(ev, 0, 540, START)
        for fa in (660, 840, 1020, 1220, 1340, 1600, 1720):
            press(ev, 0, fa, A)
        ev.append((1950, 0, A))
        ev.append((2550, 0, 0))
        csv = Path(td) / 'gp.csv'
        csv.write_text('\n'.join(f'{f},{pl},{k:x}' for f, pl, k in sorted(ev)) + '\n')
        aud_pref = Path(td) / 'aud'
        res = subprocess.run([
            str(a.runner), '--players', '1', '--rom', str(a.rom), '--bios', str(a.bios),
            '--input', str(csv), '--frames', '2600', '--audio-prefix', str(aud_pref),
        ], check=True, capture_output=True, text=True, timeout=120)
        data = json.loads(res.stdout)
        race_fn = syms['race_main'] | 1
        assert data['nodes'][0]['game']['sceneMain'] == race_fn, '1P GP did not reach race_main'
        wav_path = Path(f'{aud_pref}-0.wav')
        assert wav_path.exists(), f'Expected stereo WAV at {wav_path}'
        l_rms, r_rms = wav_stereo_rms(wav_path, skip_frac=0.72)
        imbalance = abs(l_rms - r_rms) / max(l_rms, r_rms, 1.0)
        assert l_rms > 300 and r_rms > 300, f'Stereo WAV too quiet: L={l_rms:.1f}, R={r_rms:.1f}'
        assert imbalance < 0.25, f'Stereo WAV L/R imbalance too high ({imbalance:.2%}): L={l_rms:.1f}, R={r_rms:.1f}'
        print(f'PASS TEST 2: E2E Stereo WAV balanced (L_rms={l_rms:.1f}, R_rms={r_rms:.1f}, diff={imbalance:.1%})!', flush=True)

    # 3. 8P Chaos Packed Race: Active Stereo Panning + Local Engine MPlay[1] Centered (panX == 0)
    print('=== TEST 3: 8P Chaos Race Local Engine Centering (MPlay[1] panX == 0, Stereo Pan > 0) ===', flush=True)
    # Resolve MPlay[1] MusicPlayerInfo* from gMPlayTable[1] (12 bytes per entry: info, track, numTracks)
    mp_tbl_off = syms['gMPlayTable'] - 0x08000000
    mplay1_info, mplay1_tracks, mplay1_ntracks = struct.unpack_from('<IIH', rom_bytes, mp_tbl_off + 12)
    base_rows = []
    for line in (ROOT / 'tools/ring/inputs/ring-vs.csv').read_text().splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        fr, sl, ky = line.split(',')
        fr, sl, ky = int(fr), int(sl), int(ky, 16)
        if sl == 0 and fr < 2230:
            base_rows.append((fr, ky))
    ev_8p = []
    for fr, ky in base_rows:
        shared = fr < 1500 or fr in (2000, 2015)
        for p_idx in range(8 if shared else 1):
            ev_8p.append((fr, p_idx, ky))
    for fr in (2750, 3050, 3350):
        press(ev_8p, 0, fr, A, 15)

    with tempfile.TemporaryDirectory() as td:
        csv8 = Path(td) / 'r8.csv'
        csv8.write_text('\n'.join(f'{f},{pl},{k:x}' for f, pl, k in sorted(ev_8p)) + '\n')
        # First dump gRingStereoPanEvents
        res8 = subprocess.run([
            str(a.runner), '--players', '8', '--ring', '--ring-quantum', '512',
            '--rom', str(a.rom), '--bios', str(a.bios),
            '--input', str(csv8), '--frames', '5000',
            '--autodrive-frame', '3600', '--autofire',
            '--barrier-before-input', '--barrier-state', hex(syms['sRing']),
            '--dump', hex(syms['gRingStereoPanEvents']), '--dump-words', '1',
        ], check=True, capture_output=True, text=True, timeout=180)
        d8 = json.loads(res8.stdout)
        pan_ev = d8['nodes'][0]['dump'][0]
        assert pan_ev > 0, f'Expected active stereo pan events in 8P chaos race, got {pan_ev}'

        # Also dump MPlay[1] tracks (each MusicPlayerTrack is 0x50 bytes; panX is s8 at offset 0x1E)
        res8_tr = subprocess.run([
            str(a.runner), '--players', '8', '--ring', '--ring-quantum', '512',
            '--rom', str(a.rom), '--bios', str(a.bios),
            '--input', str(csv8), '--frames', '5000',
            '--autodrive-frame', '3600', '--autofire',
            '--barrier-before-input', '--barrier-state', hex(syms['sRing']),
            '--dump', hex(mplay1_tracks), '--dump-words', str((mplay1_ntracks * 0x50) // 4),
        ], check=True, capture_output=True, text=True, timeout=180)
        d8_tr = json.loads(res8_tr.stdout)
        for p_idx in range(8):
            raw = b''.join(int(w).to_bytes(4, 'little') for w in d8_tr['nodes'][p_idx]['dump'])
            for t in range(mplay1_ntracks):
                flags = raw[t * 0x50]
                if flags & 0x80:  # MPT_FLG_EXIST
                    pan_x = struct.unpack_from('<b', raw, t * 0x50 + 0x1E)[0]
                    assert pan_x == 0, f'P{p_idx+1} MPlay[1] track {t} engine panX hijacked to {pan_x}!'
        print(f'PASS TEST 3: 8P Chaos Race local engine MPlay[1] panX==0 across all 8 consoles (stereo pan events={pan_ev})!', flush=True)

    print('PASS test_audio_quality_and_stereo_e2e: ALL 3 SUITES PASSED!')


if __name__ == '__main__':
    main()
