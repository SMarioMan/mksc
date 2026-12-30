#!/usr/bin/env python3
"""Verify RingSettings v2, 17-row scrolling Options & Sound Test menu, live Sound Test
track/tempo continuity across Audio Quality & Stereo toggles, live Color Profile
switching, Ring Link Boot + hold-B bypass, non-destructive Unlock All, Flash
persistence, and 100% stock MKSC save compatibility."""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile
from PIL import Image

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))

# Row indices in src/ringOptions.c (grouped: Host -> Audio -> HUD -> TT -> System)
def opt_rows(has_n64_voices: bool):
    v = 1 if has_n64_voices else 0
    return {
        'BC2': 0,
        'BATTLE_CPU': 1,
        'LINK_SCORING': 2,
        'SHARED_AUDIO': 3,
        'AUTO_DRIVE': 4,
        'AUDIO': 5,
        'STEREO': 6,
        'CON9_AUDIO': 7 + v,
        'BALLOONS': 8 + v,
        'PLAYER_MARKERS': 9 + v,
        'MINIMAP_MARKERS': 10 + v,
        'COLOR': 11 + v,
        'SPRITE_LOD': 12 + v,
        'SUNSET': 13 + v,
        'TT_DELTAS': 14 + v,
        'TT_QUICK_RESET': 15 + v,
        'RUMBLE': 16 + v,
        'RING_BOOT': 17 + v,
        'UNLOCK_ALL': 18 + v,
    }

OPT_UNLOCK_ALL = 1 << 0
OPT_SHARED_AUDIO = 1 << 1
OPT_RESTORED_AUDIO = 1 << 2
OPT_STEREO_PANNING = 1 << 3
OPT_JP_SUNSET = 1 << 4
OPT_JP_BC2 = 1 << 5
OPT_TT_LAP_DELTAS = 1 << 6
OPT_DIRECTOR_AUDIO = 1 << 7
OPT_RING_BOOT = 1 << 8
OPT_BALLOON_COLORS = 1 << 9
OPT_PLAYER_MARKERS = 1 << 10
OPT_MINIMAP_COLORS = 1 << 11
OPT_MODERN_SCORING = 1 << 12
OPT_TT_QUICK_RESET = 1 << 13

EXPECTED_DEFAULT_FLAGS = (
    OPT_RESTORED_AUDIO
    | OPT_STEREO_PANNING
    | OPT_JP_SUNSET
    | OPT_JP_BC2
    | OPT_TT_LAP_DELTAS
    | OPT_BALLOON_COLORS
    | OPT_PLAYER_MARKERS
    | OPT_MINIMAP_COLORS
    | OPT_MODERN_SCORING
    | OPT_TT_QUICK_RESET
)


def load_symbols(path):
    syms = {}
    for line in Path(path).read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(events, player, frame, keys, dur=6):
    events.append((frame, player, keys))
    events.append((frame + dur, player, 0))


def run_emu(runner, bios, rom, players, frames, events, dump_addr=None, dump_words=1,
            screens=None, save_file=None, ring=False):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', str(players),
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
        ]
        if ring:
            cmd.append('--ring')
        if dump_addr is not None:
            cmd += ['--dump', hex(dump_addr), '--dump-words', str(dump_words)]
        if screens is not None:
            cmd += ['--screens', str(screens)]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        dumps = []
        if dump_addr is not None:
            data = json.loads(res.stdout)
            dumps = [n['dump'] for n in data.get('nodes', [])]
        return res.stdout, dumps


def open_options_events(player=0):
    ev = []
    press(ev, player, 420, START)
    press(ev, player, 500, START)
    press(ev, player, 570, DOWN)
    press(ev, player, 590, DOWN)
    press(ev, player, 610, DOWN)
    press(ev, player, 640, A)
    return ev


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', required=True, type=Path)
    p.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    p.add_argument('--sym', type=Path, default=Path('mksc-ring.sym'))
    p.add_argument('--stock-rom', type=Path, default=Path('mksc.gba'))
    p.add_argument('--preview-dir', type=Path, default=None)
    a = p.parse_args()

    syms = load_symbols(a.sym)
    rom_bytes = a.rom.read_bytes()
    bgm_info_addr = struct.unpack_from('<I', rom_bytes, syms['gMPlayTable'] - 0x08000000)[0]
    sound_info_addr = syms['gSoundInfo']
    SETTINGS_ADDR = 0x02032B80 + 0x8D0
    TROPHY_ADDR = 0x02032B80 + 0x28

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        sav = td / 'opt.sav'
        out_dir = a.preview_dir or td
        out_dir.mkdir(parents=True, exist_ok=True)

        # 1. Verify fresh Definitive defaults + capture Title, top Options, scrolled Options, Sound Test
        ev_title = []
        press(ev_title, 0, 420, START)
        press(ev_title, 0, 500, START)
        press(ev_title, 0, 570, DOWN)
        press(ev_title, 0, 590, DOWN)
        press(ev_title, 0, 610, DOWN)
        _, def_dump = run_emu(a.runner, a.bios, a.rom, 1, 635, ev_title,
                              dump_addr=SETTINGS_ADDR, dump_words=4,
                              screens=out_dir / 'title', save_file=sav)
        Image.open(out_dir / 'title-0.ppm').save(out_dir / 'options_title.png')
        magic = def_dump[0][0]
        w1 = def_dump[0][1]
        w2 = def_dump[0][2]
        version = w1 & 0xFF
        battle_fill = (w1 >> 8) & 0xFF
        flags = (w1 >> 16) & 0xFFFF
        sprite_lod = w2 & 0xFF
        color_prof = (w2 >> 8) & 0xFF
        assert magic == 0x54534B4D, f'Bad magic: {hex(magic)}'
        assert version == 2, f'Expected RingSettings v2, got {version}'
        assert battle_fill == 0, f'Expected default battleCpuFill==0, got {battle_fill}'
        assert flags == EXPECTED_DEFAULT_FLAGS, f'Default flags {hex(flags)} != {hex(EXPECTED_DEFAULT_FLAGS)}'
        assert sprite_lod == 0 and color_prof == 0, f'Expected lod=0, color=0, got {sprite_lod}, {color_prof}'
        print(f'PASS Definitive v2 defaults: magic=MKST v{version}, flags={hex(flags)}, fill=0, lod=0, color=AUTO')

        ev_opt = open_options_events()
        run_emu(a.runner, a.bios, a.rom, 1, 710, ev_opt, screens=out_dir / 'opt_top', save_file=sav)
        Image.open(out_dir / 'opt_top-0.ppm').save(out_dir / 'options_top.png')

        # Scroll down 16 times to bottom row (row 16: SPRITE DETAIL) to verify viewport scrolling & scrollbar
        ev_bot = list(ev_opt)
        f = 720
        for _ in range(16):
            press(ev_bot, 0, f, DOWN)
            f += 14
        run_emu(a.runner, a.bios, a.rom, 1, f + 25, ev_bot, screens=out_dir / 'opt_bot', save_file=sav)
        Image.open(out_dir / 'opt_bot-0.ppm').save(out_dir / 'options_bottom.png')

        # Sound Test tab screenshot
        ev_st = list(ev_opt)
        press(ev_st, 0, 720, R)
        run_emu(a.runner, a.bios, a.rom, 1, 760, ev_st, screens=out_dir / 'st', save_file=sav)
        Image.open(out_dir / 'st-0.ppm').save(out_dir / 'soundtest_tab.png')
        print('PASS Options viewport scroll & screenshots captured (top HOST rows + bottom LOCAL rows + Sound Test)')

        # 2. Live Sound Test Track Continuity on AUDIO QUALITY & STEREO toggles!
        # Start in Options -> R to Sound Test (bgmIdx=2 MAIN MENU) -> DOWN x3 to SHY GUY BEACH (idx=5, song_course_beach)
        # -> SELECT (FAST tempo = 320) -> A (play!) -> L back to Options -> DOWN x4 to AUDIO QUALITY (row 4)
        # -> RIGHT (switch ENHANCED 21kHz -> ORIGINAL 10.5kHz)
        ev_cont = open_options_events()
        press(ev_cont, 0, 720, R)       # Sound Test tab
        press(ev_cont, 0, 740, DOWN)    # idx 3
        press(ev_cont, 0, 754, DOWN)    # idx 4
        press(ev_cont, 0, 768, DOWN)    # idx 5 = SHY GUY BEACH
        press(ev_cont, 0, 785, SELECT)  # FAST tempo (320)
        press(ev_cont, 0, 805, A)       # Play SHY GUY BEACH at FAST tempo
        press(ev_cont, 0, 835, L)       # Back to Options tab
        for i in range(opt_rows('ring_n64VoiceBank0_US' in syms)['AUDIO']):
            press(ev_cont, 0, 855 + i * 14, DOWN)
        press(ev_cont, 0, 920, RIGHT)   # Toggle AUDIO QUALITY -> ORIGINAL (10512 Hz)
        _, bgm1 = run_emu(a.runner, a.bios, a.rom, 1, 965, ev_cont,
                          dump_addr=bgm_info_addr, dump_words=10)
        _, snd1 = run_emu(a.runner, a.bios, a.rom, 1, 965, ev_cont,
                          dump_addr=sound_info_addr, dump_words=8)
        song_hdr1 = bgm1[0][0]
        status1 = bgm1[0][1]
        clock1 = bgm1[0][3]
        tempo_u1 = (bgm1[0][7] >> 16) & 0xFFFF
        pcm_freq1 = snd1[0][5]
        assert song_hdr1 == syms['song_course_beach'], (
            f'AUDIO QUALITY toggle reverted track! expected song_course_beach {hex(syms["song_course_beach"])}, got {hex(song_hdr1)}')
        assert (status1 & 0xFFFF) != 0 and (status1 & 0x80000000) == 0, f'Track not playing: status={hex(status1)}'
        assert tempo_u1 == 320, f'Expected FAST tempo (320) preserved after AUDIO QUALITY toggle, got {tempo_u1}'
        assert pcm_freq1 == 10512, f'Expected 10512 Hz after AUDIO QUALITY toggle, got {pcm_freq1}'
        print(f'PASS Live Sound Test AUDIO QUALITY toggle: song_course_beach preserved at tempo={tempo_u1}, freq={pcm_freq1}Hz, clock={clock1}')

        # Now DOWN to STEREO (row 5), press RIGHT -> verify STEREO flips OFF while song_course_beach
        # keeps running CONTINUOUSLY (clock advances past clock1 without restarting!).
        press(ev_cont, 0, 975, DOWN)    # row 5 = STEREO
        press(ev_cont, 0, 995, RIGHT)   # Toggle STEREO -> OFF
        _, bgm2 = run_emu(a.runner, a.bios, a.rom, 1, 1035, ev_cont,
                          dump_addr=bgm_info_addr, dump_words=10)
        _, stereo_d = run_emu(a.runner, a.bios, a.rom, 1, 1035, ev_cont,
                              dump_addr=syms['gRingStereoEnabled'], dump_words=1)
        song_hdr2 = bgm2[0][0]
        clock2 = bgm2[0][3]
        tempo_u2 = (bgm2[0][7] >> 16) & 0xFFFF
        assert song_hdr2 == syms['song_course_beach'], f'STEREO toggle changed track: {hex(song_hdr2)}'
        assert clock2 > clock1 + 40, f'STEREO toggle restarted track! clock {clock1} -> {clock2}'
        assert tempo_u2 == 320, f'STEREO toggle changed tempo: {tempo_u2}'
        assert (stereo_d[0][0] & 0xFF) == 0, 'gRingStereoEnabled did not flip to 0'
        print(f'PASS Live Sound Test STEREO toggle: continuous playback (clock {clock1}->{clock2}, gRingStereoEnabled=0)')

        # Now R to Sound Test, B to STOP playback (playingId = -1), L back to Options (cursor still on STEREO row 5),
        # UP to AUDIO QUALITY (row 4), RIGHT (toggle back to ENHANCED 21024 Hz) -> verify BGM STAYS SILENT!
        press(ev_cont, 0, 1045, R)      # Sound Test
        press(ev_cont, 0, 1065, B)      # Stop audio (playingId = -1)
        press(ev_cont, 0, 1085, L)      # Back to Options
        press(ev_cont, 0, 1105, UP)     # Row 4 = AUDIO QUALITY
        press(ev_cont, 0, 1125, RIGHT)  # Toggle back to ENHANCED (21024 Hz)
        _, bgm3 = run_emu(a.runner, a.bios, a.rom, 1, 1165, ev_cont,
                          dump_addr=bgm_info_addr, dump_words=10)
        _, snd3 = run_emu(a.runner, a.bios, a.rom, 1, 1165, ev_cont,
                          dump_addr=sound_info_addr, dump_words=8)
        status3 = bgm3[0][1]
        pcm_freq3 = snd3[0][5]
        assert (status3 & 0xFFFF) == 0 or (status3 & 0x80000000) != 0, (
            f'AUDIO QUALITY toggle started music while Sound Test was stopped! status={hex(status3)}')
        assert pcm_freq3 == 21024, f'Expected 21024 Hz after toggling back, got {pcm_freq3}'
        print(f'PASS Live Sound Test stopped-state continuity: stayed silent (status={hex(status3)}), freq={pcm_freq3}Hz')

        # 3. Toggle every new setting, verify live Color Profile PLTT update, save to Flash, reboot & check persistence!
        ev_save = open_options_events()
        # Start at row 0 (BC2: JP -> US)
        f = 720
        R_MAP = opt_rows('ring_n64VoiceBank0_US' in syms)
        toggles = {
            R_MAP['BC2']: 1,              # JP -> US (0)
            R_MAP['BATTLE_CPU']: 2,       # NONE -> FILL TO 8 (2)
            R_MAP['LINK_SCORING']: 1,     # MODERN -> ORIGINAL (0)
            R_MAP['SHARED_AUDIO']: 1,     # OFF -> ON (1)
            R_MAP['AUTO_DRIVE']: 2,       # OFF -> ALL -> P2-P8 (2)
            R_MAP['BALLOONS']: 1,         # COLORED -> ORIGINAL (0)
            R_MAP['PLAYER_MARKERS']: 1,   # ON -> OFF (0)
            R_MAP['MINIMAP_MARKERS']: 1,  # COLORED -> ORIGINAL (0)
            R_MAP['COLOR']: 2,            # AUTO -> GBA -> DS (2)
            R_MAP['TT_QUICK_RESET']: 1,   # ON -> OFF (0)
            R_MAP['RING_BOOT']: 1,        # OFF -> ON (1)
            R_MAP['UNLOCK_ALL']: 1,       # OFF -> ON (1)
        }
        cur = 0
        for row in sorted(toggles):
            while cur < row:
                press(ev_save, 0, f, DOWN)
                f += 14
                cur += 1
            for _ in range(toggles[row]):
                press(ev_save, 0, f, RIGHT)
                f += 14
        # Check live color profile before exiting Options!
        cp_addr = syms['ring_colorProfile']
        _, cp_dump = run_emu(a.runner, a.bios, a.rom, 1, f + 15, ev_save,
                             dump_addr=cp_addr & ~3, dump_words=1)
        cp_val = (cp_dump[0][0] >> ((cp_addr & 3) * 8)) & 0xFF
        assert cp_val == 1, f'Expected ring_colorProfile==1 (DS), got {cp_val}'
        press(ev_save, 0, f + 10, B)  # Exit & save to Flash
        _, dumps1 = run_emu(a.runner, a.bios, a.rom, 1, f + 130, ev_save,
                            dump_addr=SETTINGS_ADDR, dump_words=4, save_file=sav)
        w1 = dumps1[0][1]
        w2 = dumps1[0][2]
        got_fill = (w1 >> 8) & 0xFF
        got_flags = (w1 >> 16) & 0xFFFF
        got_color = (w2 >> 8) & 0xFF
        got_auto_drive = (w2 >> 16) & 0xFF
        exp_flags = (
            EXPECTED_DEFAULT_FLAGS
            ^ OPT_JP_BC2 ^ OPT_SHARED_AUDIO ^ OPT_MODERN_SCORING
            ^ OPT_BALLOON_COLORS ^ OPT_PLAYER_MARKERS ^ OPT_MINIMAP_COLORS
            ^ OPT_RING_BOOT ^ OPT_UNLOCK_ALL ^ OPT_TT_QUICK_RESET
        )
        assert got_fill == 2, f'Expected fill==2, got {got_fill}'
        assert got_flags == exp_flags, f'Saved flags {hex(got_flags)} != expected {hex(exp_flags)}'
        assert got_color == 2, f'Expected saved colorProfile==2 (DS), got {got_color}'
        assert got_auto_drive == 2, f'Expected saved autoDrive==2 (P2-P8), got {got_auto_drive}'
        print(f'PASS All new Options toggled & saved: flags={hex(got_flags)}, fill={got_fill}, colorProfile={got_color} (DS), autoDrive={got_auto_drive}')

        # 4. Reboot with RING LINK BOOT: ON saved in Flash!
        #    (a) Normal boot -> must enter ring_main!
        #    (b) Hold B on boot -> must bypass to title_main!
        out_ring, _ = run_emu(a.runner, a.bios, a.rom, 1, 420, [],
                              dump_addr=SETTINGS_ADDR, dump_words=1, save_file=sav)
        ring_scene = json.loads(out_ring)['nodes'][0]['game']['sceneMain']
        assert ring_scene == (syms['ring_main'] | 1), (
            f'RING LINK BOOT=ON did not boot into ring_main! got {hex(ring_scene)}')
        ev_hold_b = [(0, 0, B), (380, 0, 0)]
        out_b, _ = run_emu(a.runner, a.bios, a.rom, 1, 420, ev_hold_b,
                           dump_addr=SETTINGS_ADDR, dump_words=1, save_file=sav)
        b_scene = json.loads(out_b)['nodes'][0]['game']['sceneMain']
        assert b_scene == (syms['title_main'] | 1), (
            f'Hold-B bypass did not route to title_main! got {hex(b_scene)}')
        # Also verify persisted settings & untouched trophies + color profile reapplied on boot!
        _, boot_cp = run_emu(a.runner, a.bios, a.rom, 1, 420, ev_hold_b,
                             dump_addr=cp_addr & ~3, dump_words=1, save_file=sav)
        boot_cp_val = (boot_cp[0][0] >> ((cp_addr & 3) * 8)) & 0xFF
        assert boot_cp_val == 1, f'Saved DS colorProfile not applied on reboot: {boot_cp_val}'
        _, trophy_dump = run_emu(a.runner, a.bios, a.rom, 1, 420, ev_hold_b,
                                 dump_addr=TROPHY_ADDR, dump_words=4, save_file=sav)
        assert trophy_dump[0][0] == 0xFFFFFFFF, f'UNLOCK ALL mutated stock trophies: {hex(trophy_dump[0][0])}'
        print('PASS Flash persistence, RING LINK BOOT + Hold-B bypass, DS color profile on boot, & non-destructive Unlock All')

        # 5. Stock MKSC Save Compatibility Test!
        # Boot stock mksc.gba to create an authentic stock save, verify its 0x000..0x8AF bytes are
        # preserved 100% verbatim after Definitive Edition initializes v2 RingSettings and saves Options!
        if a.stock_rom.exists():
            stock_sav = td / 'stock_compat.sav'
            ev_mk_stock = []
            press(ev_mk_stock, 0, 420, START)
            press(ev_mk_stock, 0, 500, START)
            run_emu(a.runner, a.bios, a.stock_rom, 1, 650, ev_mk_stock, save_file=stock_sav)
            # Dump stock save RAM [0x02032B80 .. +0x8B0) on stock ROM
            _, stock_before = run_emu(a.runner, a.bios, a.stock_rom, 1, 420, [],
                                      dump_addr=0x02032B80, dump_words=0x8B0 // 4, save_file=stock_sav)
            # Boot Definitive Edition with the stock save, open Options, toggle row 0, exit & save
            ev_def = open_options_events()
            press(ev_def, 0, 720, RIGHT)
            press(ev_def, 0, 745, B)
            run_emu(a.runner, a.bios, a.rom, 1, 880, ev_def, save_file=stock_sav)
            # Reboot Definitive Edition AND reboot Stock ROM to confirm 0x000..0x8AF is 100% untouched!
            _, def_after = run_emu(a.runner, a.bios, a.rom, 1, 420, [],
                                   dump_addr=0x02032B80, dump_words=0x8B0 // 4, save_file=stock_sav)
            _, stock_after = run_emu(a.runner, a.bios, a.stock_rom, 1, 420, [],
                                     dump_addr=0x02032B80, dump_words=0x8B0 // 4, save_file=stock_sav)
            # Word 0..3 is header/checksum (updated because 0x8D0 changed); verify all payload 0x10..0x8AF!
            assert def_after[0][4:] == stock_before[0][4:], 'Definitive Edition altered stock save payload (0x010..0x8AF)!'
            assert stock_after[0][4:] == stock_before[0][4:], 'Stock MKSC could not reload save after Definitive Edition saved Options!'
            print('PASS Stock Save Compatibility: 0x010..0x8AF 100% identical & stock mksc.gba reloads save cleanly!')


if __name__ == '__main__':
    main()
