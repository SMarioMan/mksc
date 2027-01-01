#!/usr/bin/env python3
"""Build the unified 8 MiB Definitive Edition Ring Link ROM without replacing the matching stock ROM.

All Definitive assets (Enhanced 21 kHz Audio + Stock 10.5 kHz Audio, Japanese & US
Sunset Wilds, Japanese & US Battle Course 2, Retro SNES Battle Arenas, GBP/DS color
LUTs, and Single-Pak 28-course/8-character assets) are bundled inside a single 8 MiB
ROM. Every in-game Options default can be overridden at build time via CLI flags or
selected with --profile {definitive,max-stress}.
"""
from pathlib import Path
import argparse
import hashlib
import os
import re
import shutil
import subprocess

PROFILES = {
    "definitive": {
        "bc2": "jp",
        "battle_cpu_fill": "none",
        "music": "normal",
        "link_scoring": "modern",
        "auto_drive": "off",
        "audio_quality": "enhanced",
        "stereo": "on",
        "sunset_art": "jp",
        "color_profile": "auto",
        "balloon_colors": "colored",
        "player_markers": "on",
        "minimap_markers": "colored",
        "boot_ring": False,
        "unlock_all": False,
        "tt_splits": "on",
        "tt_quick_reset": "on",
        "spectator_audio": "off",
        "sprite_detail": "auto",
    },
    "max-stress": {
        "bc2": "jp",
        "battle_cpu_fill": "none",
        "music": "normal",
        "link_scoring": "modern",
        "auto_drive": "off",
        "audio_quality": "enhanced",
        "stereo": "on",
        "sunset_art": "jp",
        "color_profile": "gbp",
        "balloon_colors": "colored",
        "player_markers": "on",
        "minimap_markers": "colored",
        "boot_ring": False,
        "unlock_all": True,
        "tt_splits": "on",
        "tt_quick_reset": "on",
        "spectator_audio": "off",
        "sprite_detail": "auto",
    },
}

BATTLE_CPU_MAP = {"none": 0, "4": 1, "8": 2}
COLOR_PROFILE_MAP = {"auto": 0, "gba": 1, "ds": 2, "gbp": 3}
SPRITE_DETAIL_MAP = {"auto": 0, "forced": 1, "off": 2}
AUTO_DRIVE_MAP = {"off": 0, "all": 1, "peers": 2}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--jobs", type=int, choices=range(1, 65), default=5, help="Parallel compiler jobs")
    p.add_argument("--profile", choices=tuple(PROFILES.keys()), default="definitive",
                   help="Preset for fresh-save option defaults (individual flags override)")
    p.add_argument("--output", type=Path, default=None,
                   help="Optional path to copy the built ROM (also writes mksc-ring.gba)")
    p.add_argument("--code-padding", type=lambda value: int(value, 0), default=0,
                   help="Insert aligned ROM padding before game code to test relocation")
    p.add_argument("--region", choices=("us", "eu"), default="us",
                   help="Target ROM region header (us=AMKE, eu=AMKP)")
    p.add_argument("--audio-freq", type=int, choices=(10512, 13379, 15768, 18157, 21024), default=21024,
                   help="Enhanced audio mixer output rate in Hz (default: 21024)")
    p.add_argument("--music-restoration-ips", type=Path,
                   help="Optional supplied Music Restore IPS: re-import its samples and instruments into data/restored-audio")
    p.add_argument("--mk64-usa", type=Path, default=None,
                   help="Optional Mario Kart 64 (USA) .z64/.zip to extract N64 US voices")
    p.add_argument("--mk64-jpn", type=Path, default=None,
                   help="Optional Mario Kart 64 (Japan) .z64/.zip to extract N64 JP voices")
    p.add_argument("--yoshis-story", type=Path, default=None,
                   help="Optional Yoshi's Story (USA) .z64/.zip to extract Yoshi voices V26/V28/V29")
    p.add_argument("--compact-8mb", action="store_true",
                   help="Omit N64 voice banks to keep the ROM within the 8 MiB flashcart ceiling")
    # Backwards-compatible no-op switches (Enhanced Audio and JP BC2 are always bundled)
    p.add_argument("--music-restoration", action="store_true",
                   help=argparse.SUPPRESS)
    p.add_argument("--jp-bc2", action="store_const", const="jp", dest="bc2",
                   help=argparse.SUPPRESS)

    # Explicit build-time default overrides for every Options menu setting
    p.add_argument("--bc2", choices=("jp", "us"), default=None,
                   help="Default Battle Course 2 layout on a fresh save")
    p.add_argument("--battle-cpu-fill", choices=("none", "4", "8"), default=None,
                   help="Default Battle CPU Fill mode on a fresh save")
    music = p.add_mutually_exclusive_group()
    music.add_argument("--music", choices=("normal", "shared"), default=None,
                       help="Default multiplayer audio policy on a fresh save")
    music.add_argument("--shared-music", dest="music", action="store_const", const="shared")
    p.add_argument("--link-scoring", choices=("modern", "original"), default=None,
                   help="Default VS/Battle Link Scoring mode on a fresh save")
    p.add_argument("--auto-drive", choices=("off", "all", "peers"), default=None,
                   help="Default Auto-Drive endurance test mode on a fresh save")
    p.add_argument("--audio-quality", choices=("enhanced", "original"), default=None,
                   help="Default Audio Quality on a fresh save")
    p.add_argument("--stereo", choices=("on", "off"), default=None,
                   help="Default Stereo audio setting on a fresh save")
    p.add_argument("--sunset-art", choices=("jp", "us", "japanese", "original"), default=None,
                   help="Default Sunset Wilds course art on a fresh save (aliases: japanese=jp, original=us)")
    p.add_argument("--color-profile", choices=("auto", "gba", "ds", "gbp"), default=None,
                   help="Default Display Color Profile on a fresh save")
    p.add_argument("--balloon-colors", choices=("colored", "original"), default=None,
                   help="Default Battle Balloon colors on a fresh save")
    p.add_argument("--player-markers", choices=("on", "off"), default=None,
                   help="Default overhead P1-P8 Player Markers on a fresh save")
    p.add_argument("--minimap-markers", choices=("colored", "original"), default=None,
                   help="Default Minimap Markers style on a fresh save")
    p.add_argument("--boot-ring", action=argparse.BooleanOptionalAction, default=None,
                   help="Default Ring Link Boot behavior on a fresh save (hold B at boot to bypass)")
    p.add_argument("--unlock-all", action=argparse.BooleanOptionalAction, default=None,
                   help="Default Unlock All toggle on a fresh save")
    p.add_argument("--tt-splits", choices=("on", "off"), default=None,
                   help="Default Time Trial lap split deltas on a fresh save")
    p.add_argument("--tt-quick-reset", choices=("on", "off"), default=None,
                   help="Default Time Trial L+R+SELECT quick reset on a fresh save")
    p.add_argument("--spectator-audio", choices=("off", "on"), default=None,
                   help="Default Spectator Audio (Console 9+) on a fresh save")
    p.add_argument("--sprite-detail", choices=("auto", "off", "forced"), default=None,
                   help="Default Sprite Detail (LOD) setting on a fresh save")
    p.add_argument("--ring-singlepak-boot", action="store_true", default=False,
                   help="Include experimental Ring Link auto-multiboot bootloader (default: off)")

    a = p.parse_args()
    if a.music_restoration_ips:
        a.music_restoration_ips = a.music_restoration_ips.resolve()
    if a.code_padding < 0 or a.code_padding > 65536 or a.code_padding % 4:
        p.error("Code padding must be a multiple of four from 0 to 65536 bytes")

    cfg = dict(PROFILES[a.profile])
    for key in cfg:
        val = getattr(a, key)
        if val is not None:
            cfg[key] = val
    if cfg["sunset_art"] == "japanese":
        cfg["sunset_art"] = "jp"
    elif cfg["sunset_art"] == "original":
        cfg["sunset_art"] = "us"

    root = Path(__file__).resolve().parents[2]
    out = root / 'build-ring'
    out.mkdir(exist_ok=True)

    # Split build-layout stamp from defaults-only stamp so toggling fresh-save
    # defaults only recompiles ringSettings.o (~1s) instead of all 200+ objects.
    if a.music_restoration_ips:
        audio_hash = hashlib.sha256(a.music_restoration_ips.read_bytes()).hexdigest()
    else:
        audio_hash = hashlib.sha256((root / 'data/restored-audio/samples.bin').read_bytes()).hexdigest()

    layout_cfg = f"v2:pad={a.code_padding}:audio={audio_hash}:freq={a.audio_freq}:region={a.region}"
    layout_stamp = out / 'ring-options.txt'
    if not layout_stamp.exists() or layout_stamp.read_text() != layout_cfg:
        for obj in out.rglob('*.o'):
            obj.unlink()
        (out / 'retro-battle.stamp').unlink(missing_ok=True)
        layout_stamp.write_text(layout_cfg)

    defaults_macros = [
        f"-DMKSC_RING_DEFAULT_JP_BC2={1 if cfg['bc2'] == 'jp' else 0}",
        f"-DMKSC_RING_DEFAULT_BATTLE_CPU_FILL={BATTLE_CPU_MAP[cfg['battle_cpu_fill']]}",
        f"-DMKSC_RING_DEFAULT_SHARED_AUDIO={1 if cfg['music'] == 'shared' else 0}",
        f"-DMKSC_RING_DEFAULT_MODERN_SCORING={1 if cfg['link_scoring'] == 'modern' else 0}",
        f"-DMKSC_RING_DEFAULT_AUTO_DRIVE={AUTO_DRIVE_MAP[cfg['auto_drive']]}",
        f"-DMKSC_RING_DEFAULT_RESTORED_AUDIO={1 if cfg['audio_quality'] == 'enhanced' else 0}",
        f"-DMKSC_RING_DEFAULT_STEREO={1 if cfg['stereo'] == 'on' else 0}",
        f"-DMKSC_RING_DEFAULT_JP_SUNSET={1 if cfg['sunset_art'] == 'jp' else 0}",
        f"-DMKSC_RING_DEFAULT_COLOR_PROFILE={COLOR_PROFILE_MAP[cfg['color_profile']]}",
        f"-DMKSC_RING_DEFAULT_BALLOON_COLORS={1 if cfg['balloon_colors'] == 'colored' else 0}",
        f"-DMKSC_RING_DEFAULT_PLAYER_MARKERS={1 if cfg['player_markers'] == 'on' else 0}",
        f"-DMKSC_RING_DEFAULT_MINIMAP_COLORS={1 if cfg['minimap_markers'] == 'colored' else 0}",
        f"-DMKSC_RING_DEFAULT_RING_BOOT={1 if cfg['boot_ring'] else 0}",
        f"-DMKSC_RING_DEFAULT_UNLOCK_ALL={1 if cfg['unlock_all'] else 0}",
        f"-DMKSC_RING_DEFAULT_TT_SPLITS={1 if cfg['tt_splits'] == 'on' else 0}",
        f"-DMKSC_RING_DEFAULT_TT_QUICK_RESET={1 if cfg['tt_quick_reset'] == 'on' else 0}",
        f"-DMKSC_RING_DEFAULT_DIRECTOR_AUDIO={1 if cfg['spectator_audio'] == 'on' else 0}",
        f"-DMKSC_RING_DEFAULT_SPRITE_LOD={SPRITE_DETAIL_MAP[cfg['sprite_detail']]}",
    ]
    defaults_str = " ".join(defaults_macros)
    defaults_stamp = out / 'ring-defaults.txt'
    if not defaults_stamp.exists() or defaults_stamp.read_text() != defaults_str:
        (out / 'src/ringSettings.o').unlink(missing_ok=True)
        defaults_stamp.write_text(defaults_str)

    link = (root / 'ld_script.ld').read_text()
    # Native decompression scratch extends beyond the frame heap. Put counters
    # above the last native global (0x0203EC8C), outside all graphics scratch.
    link = link.replace(
        '        . = 0x3EBE8;\n        gMenuState = .; . += 4;',
        '        . = 0x3C800;\n'
        '        ring_audioStack = .; . += 0x800;\n'
        '        . = 0x3D000;\n'
        '        src/ringProjection.O3.o(.bss);\n'
        '        src/ringProjection.O3.o(COMMON);\n'
        '        src/ringSoundControl.O3.o(.bss);\n'
        '        src/ringSoundControl.O3.o(COMMON);\n'
        '        src/ringIdentity.O3.o(.bss);\n'
        '        src/ringIdentity.O3.o(COMMON);\n'
        '        src/ringBattleAi.o(.bss);\n'
        '        src/ringBattleAi.o(COMMON);\n'
        '        ASSERT(. <= 0x3E000, "Subpixel EWRAM overlaps stereo PCM buffer");\n'
        '        . = 0x3E000;\n'
        '        ring_pcmBufferLeft = .; . += 0x630;\n'
        '        src/ringMap.O3.o(.bss);\n'
        '        src/ringMap.O3.o(COMMON);\n'
        '        . = ALIGN(4);\n'
        '        ring_prevSrcPalette = .; . += 0x400;\n'
        '        ASSERT(. <= 0x3EB90, "Stereo/Battle/Map EWRAM overlaps native EWRAM globals");\n'
        '        . = 0x3EBE8;\n'
        '        gMenuState = .; . += 4;\n'
        '        . = 0x3EC90;\n'
        '        ring_audioTiming = .; . += 64;\n'
        '        ring_audioDmaOverride = .; . += 4;\n'
        '        ring_audioMenuStarts = .; . += 44;\n'
        '        . = 0x3ED00;\n'
        '        src/ringRumble.o(.bss);\n'
        '        src/ringRumble.o(COMMON);\n'
        '        src/ringSessionState.o(.bss);\n'
        '        src/ringSessionState.o(COMMON);\n'
        '        src/ringSave.o(.bss);\n'
        '        src/ringSave.o(COMMON);\n'
        '        src/ringSettings.o(.bss);\n'
        '        src/ringSettings.o(COMMON);\n'
        '        src/ringTimeTrial.o(.bss);\n'
        '        src/ringTimeTrial.o(COMMON);\n'
        '        src/ringAutoDrive.o(.bss);\n'
        '        src/ringAutoDrive.o(COMMON);\n'
        '        src/ringGhostArchive.o(.bss);\n'
        '        src/ringGhostArchive.o(COMMON);\n'
        '        src/ringGhostWorld.o(.bss);\n'
        '        src/ringGhostWorld.o(COMMON);\n'
        '        src/ringMirror.o(.bss);\n'
        '        src/ringMirror.o(COMMON);\n'
        '        src/ringColor.o(.bss);\n'
        '        src/ringColor.o(COMMON);\n'
        '        src/ringSinglePak.o(.bss);\n'
        '        src/ringSinglePak.o(COMMON);\n'
        '        src/ringOptions.o(.bss);\n'
        '        src/ringOptions.o(COMMON);\n'
        '        ASSERT(. <= 0x40000, "Audio counters exceed external RAM");'
    )
    # irq_init() copies a fixed 512 bytes from intr_main (220 bytes) into
    # sIntrMain (IWRAM 0x03002400). Place position-independent ARM code in the
    # copied ROM bytes after intr_main and run it from that IWRAM tail.
    link = link.replace(
        '        asm/crt0.o(.text);',
        '        asm/crt0.o(.text);\n'
        '        . = ALIGN(4);\n'
        '        src/collision.o(.ring_tail);\n'
        '        ASSERT(. <= intr_main + 0x200, "IWRAM tail code exceeds irq_init\'s 512-byte intr_main copy");\n'
        '        __ring_tail_end = .;'
    )
    if a.code_padding:
        link = link.replace('        __ring_tail_end = .;',
                            '        __ring_tail_end = .;\n        . += %d;' % a.code_padding)
    link = link.replace(
        '        src/vcount.o(COMMON);',
        '        src/vcount.o(COMMON);\n'
        '        . = 0x6B40;\n'
        '        src/ringLink.o(.ring_state);\n'
        '        src/ringLink.o(.bss);\n'
        '        src/ringLink.o(COMMON);\n'
        '        ASSERT(. < 0x7500, "Ring state overlaps the system stack reserve");'
    )
    link = link.replace(
        '        data/characterTiles.o(.rodata*);',
        '        data/characterTiles.o(.rodata*);\n'
        '        src/ringLink.o(.text);\n'
        '        src/ringColor.o(.text);\n'
        '        src/ringColor.o(.rodata*);\n'
        '        src/ringSave.o(.text);\n'
        '        . = ALIGN(4);\n'
        '        src/ringSave.o(.text.nor_probe);\n'
        '        . = ALIGN(4);\n'
        '        __ringSave_norProbe_end = .;\n'
        '        src/ringSave.o(.text.nor_flush);\n'
        '        . = ALIGN(4);\n'
        '        __ringSave_norFlush_end = .;\n'
        '        src/ringSave.o(.text.nor_pingpong);\n'
        '        . = ALIGN(4);\n'
        '        __ringSave_norPingPong_end = .;\n'
        '        src/ringSave.o(.rodata*);\n'
        '        src/ringSettings.o(.text);\n'
        '        src/ringSettings.o(.rodata*);\n'
        '        src/ringOptions.o(.text);\n'
        '        src/ringOptions.o(.rodata*);\n'
        '        src/ringTimeTrial.o(.text);\n'
        '        src/ringTimeTrial.o(.rodata*);\n'
        '        src/ringBattleAi.o(.text);\n'
        '        src/ringBattleAi.o(.rodata*);\n'
        '        src/ringAutoDrive.o(.text);\n'
        '        src/ringAutoDrive.o(.rodata*);\n'
        '        src/ringGhostArchive.o(.text);\n'
        '        src/ringGhostArchive.o(.rodata*);\n'
        '        src/ringGhostWorld.o(.text);\n'
        '        src/ringGhostWorld.o(.rodata*);\n'
        '        src/ringMirror.o(.text);\n'
        '        src/ringMirror.o(.rodata*);\n'
        '        src/ringRumble.o(.text);\n'
        '        src/ringRumble.o(.rodata*);\n'
        '        src/ringSinglePak.o(.text);\n'
        '        src/ringSinglePak.o(.rodata*);\n'
        '        src/ringTarget.O3.o(.text);\n'
        '        src/ringProjection.O3.o(.text);\n'
        '        src/ringProjection.O3.o(.rodata*);\n'
        '        src/ringSoundControl.O3.o(.text);\n'
        '        src/ringIdentity.O3.o(.text);\n'
        '        src/ringIdentity.O3.o(.rodata*);\n'
        '        src/ringMap.O3.o(.text);\n'
        '        src/ringMap.O3.o(.rodata*);\n'
        '        src/ringLink.o(.rodata*);\n'
        '        src/mp2000/m4a.o(.rodata*);\n'
        '        src/track.o(.rodata*);\n'
        '        src/dmaQueue.o(.rodata*);\n'
        '        src/script.o(.rodata*);\n'
        '        src/map.o(.rodata*);\n'
        '        src/palette.o(.rodata*);\n'
        '        src/list.o(.rodata*);\n'
        '        src/actorList.O3.o(.rodata*);\n'
        '        src/frameHeap.o(.rodata*);\n'
        '        src/camera.o(.rodata*);\n'
        '        src/actor.o(.rodata*);\n'
        '        src/ghostInput.o(.rodata*);\n'
        '        src/scriptActor.o(.rodata*);\n'
        '        src/battleBalloons.o(.rodata*);\n'
        '        src/save.o(.rodata*);\n'
        '        src/flashStorage.o(.rodata*);\n'
        '        asm/ringBattleData.o(.rodata);\n'
        '        asm/ringBootloaderData.o(.rodata);\n'
        '        asm/ringRestoredAudio.o(.rodata);\n'
        '        asm/ringN64Voices.o(.rodata);'
    )
    if not a.compact_8mb:
        if a.mk64_usa and a.mk64_jpn:
            gen_cmd = [
                'python3', 'tools/ring/generate_n64_voices.py',
                '--mk64-usa', str(a.mk64_usa),
                '--mk64-jpn', str(a.mk64_jpn),
                '--out-bin', str(out / 'n64-voices.bin'),
                '--out-asm', str(out / 'n64-voices.s'),
            ]
            if a.yoshis_story:
                gen_cmd.extend(['--yoshis-story', str(a.yoshis_story)])
            subprocess.run(gen_cmd, cwd=root, check=True)
        elif (root / 'data/n64-voices').is_dir():
            gen_cmd = [
                'python3', 'tools/ring/generate_n64_voices.py',
                '--source-dir', str(root / 'data/n64-voices'),
                '--out-bin', str(out / 'n64-voices.bin'),
                '--out-asm', str(out / 'n64-voices.s'),
            ]
            subprocess.run(gen_cmd, cwd=root, check=True)
    n64_voices = (not a.compact_8mb) and (out / 'n64-voices.s').exists() and (out / 'n64-voices.bin').exists()
    rom_limit_hex = '0x08800000'
    rom_limit_mb = 8
    link = link.replace(
        '    /* Discard everything not specifically mentioned above. */',
        '    .ring_irq ALIGN(ADDR(.bss) + SIZEOF(.bss), 4) : AT(ALIGN(LOADADDR(.text) + SIZEOF(.text), 4))\n'
        '    {\n'
        '        __ring_irq_start = .;\n'
        '        src/ringLink.o(.ring_irq);\n'
        '        src/camera.o(.ring_irq);\n'
        '        src/oam.O3.o(.ring_irq);\n'
        '        src/collision.o(.ring_irq);\n'
        '        src/ringColor.o(.ring_irq);\n'
        '        src/ringProjection.O3.o(.ring_irq);\n'
        '        src/ringTarget.O3.o(.ring_irq);\n'
        '        src/ringIdentity.O3.o(.ring_irq);\n'
        '        asm/m4a_1.o(.ring_irq);\n'
        '        . = ALIGN(4);\n'
        '        __ring_irq_end = .;\n'
        '    }\n'
        '    __ring_irq_load = LOADADDR(.ring_irq);\n'
        '    /* sIntrMain (pinned at 0x03002400) receives intr_main\'s 512-byte copy. */\n'
        '    ring_collideFastIwram = 0x03002400 + (ring_collideFast - intr_main);\n'
        '    ASSERT(__ring_irq_end <= 0x03007960, "Ring IRQ code overlaps the system stack reserve")\n'
        f'    ASSERT(__ring_irq_load + SIZEOF(.ring_irq) <= {rom_limit_hex}, "ROM content exceeds {rom_limit_mb} MiB flashcart limit ({rom_limit_hex})")\n\n'
        '    /* Discard everything not specifically mentioned above. */'
    )
    (out / 'ld_script.ld').write_text(link)

    symbols = (root / 'symbols.txt').read_text()
    for name, address in [('gKeyBuf', '0x03006B00'), ('gKeyTriggerBuf', '0x03006B10'),
                          ('gKeyRepeatTriggerBuf', '0x03006B20'), ('sio2_sKeyBuf', '0x03006B30')]:
        symbols = re.sub(rf'^{name} = .*?;', f'{name} = {address};', symbols, flags=re.M)
    symbols = symbols.replace('gSelectedCharacters = 0x0300002C;', 'gSelectedCharacters = ring_selectedCharacters;')
    # Modern Thumb C uses EABI quotient names; the matching ROM already links
    # the equivalent agbcc signed/unsigned helpers. Keep one relocatable copy.
    symbols += '\n__aeabi_idiv = __divsi3;\n__aeabi_uidiv = __udivsi3;\n'
    (out / 'symbols.txt').write_text(symbols)

    subprocess.run(['make', 'tools', 'libraries'], cwd=root, check=True)
    if a.music_restoration_ips:
        subprocess.run(['make', f'-j{a.jobs}'], cwd=root, check=True)
        subprocess.run(['python3', 'tools/ring/restore_audio_assets.py', '--patch', str(a.music_restoration_ips), '--output', str(root / 'data/restored-audio')], cwd=root, check=True)

    game_code = 'AMKP' if a.region == 'eu' else 'AMKE'
    try:
        build_hash = subprocess.check_output(['git', 'rev-parse', '--short=7', 'HEAD'], cwd=root, text=True).strip()
    except Exception:
        build_hash = os.environ.get('RING_BUILD_HASH', 'UNKNOWN')
    hash_stamp = out / 'build-hash.txt'
    if not hash_stamp.exists() or hash_stamp.read_text().strip() != build_hash:
        (out / 'src/ringLink.o').unlink(missing_ok=True)
        hash_stamp.write_text(build_hash)

    sp_boot = '1' if a.ring_singlepak_boot else '0'
    sp_boot_stamp = out / 'ring-singlepak-boot.txt'
    if not sp_boot_stamp.exists() or sp_boot_stamp.read_text().strip() != sp_boot:
        for rel in ('src/ringLink.o', 'src/ringSinglePak.o', 'asm/ringBootloaderData.o'):
            (out / rel).unlink(missing_ok=True)
        sp_boot_stamp.write_text(sp_boot)

    nv_flag = '1' if n64_voices else '0'
    nv_stamp = out / 'ring-n64-voices.txt'
    if not nv_stamp.exists() or nv_stamp.read_text().strip() != nv_flag:
        for rel in ('src/ringSettings.o', 'src/ringOptions.o', 'asm/ringN64Voices.o', 'asm/m4a_1.o'):
            (out / rel).unlink(missing_ok=True)
        nv_stamp.write_text(nv_flag)

    sunset_make = 'japanese' if cfg['sunset_art'] == 'jp' else 'original'
    subprocess.run([
        'make', 'RING=1',
        f'GAME_CODE={game_code}',
        f'RING_BUILD_HASH={build_hash}',
        'RING_MUSIC_RESTORE=1',
        f'RING_N64_VOICES={nv_flag}',
        f'RING_AUDIO_FREQ={a.audio_freq}',
        f'RING_BOOT={1 if cfg["boot_ring"] else 0}',
        f'RING_MUSIC={cfg["music"]}',
        f'RING_SUNSET_ART={sunset_make}',
        'RING_JP_BC2=1',
        f'RING_UNLOCK_ALL={1 if cfg["unlock_all"] else 0}',
        f'RING_SINGLEPAK_BOOT={sp_boot}',
        f'RING_DEFAULTS={defaults_str}',
        f'-j{a.jobs}',
        'mksc-ring.gba', 'mksc-ring.sym',
    ], cwd=root, check=True)

    rom_path = root / 'mksc-ring.gba'
    rom_bytes = rom_path.read_bytes()
    if n64_voices:
        for marker in (b'N64 US', b'N64 JP'):
            if marker not in rom_bytes:
                raise RuntimeError(
                    f'N64 voices were enabled but {marker!r} is missing from {rom_path.name} '
                    '(stale ringOptions.o?)'
                )
    used = len(rom_bytes.rstrip(b'\xff'))
    print(f'Built {rom_path.name}: {len(rom_bytes)} B ({len(rom_bytes)/1048576:.3f} MiB), '
          f'used {used} B ({used/1048576:.3f} MiB), '
          f'headroom in {rom_limit_mb} MiB: {rom_limit_mb*1048576 - used} B', flush=True)
    if a.output:
        target = a.output.resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + '.tmp')
        shutil.copyfile(rom_path, tmp)
        tmp.replace(target)


if __name__ == '__main__':
    main()
