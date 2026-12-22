#!/usr/bin/env python3
"""Build the separate ring variant without replacing the matching stock ROM."""
from pathlib import Path
import subprocess
import argparse
import hashlib
p = argparse.ArgumentParser(description=__doc__)
p.add_argument("--jobs", type=int, choices=range(1, 65), default=5, help="Parallel compiler jobs")
p.add_argument("--boot-ring", action="store_true", help="Boot directly into the ring connection menu")
p.add_argument("--sunset-art", choices=("original", "japanese"), default="original",
               help="Choose Sunset Wilds artwork; the default preserves the US art")
p.add_argument("--code-padding", type=lambda value: int(value, 0), default=0,
               help="Insert aligned ROM padding before game code to test relocation")
music = p.add_mutually_exclusive_group()
music.add_argument("--music", choices=("normal", "shared"), default="normal", help="Music policy; effects remain enabled")
music.add_argument("--shared-music", dest="music", action="store_const", const="shared")
p.add_argument("--music-restoration", action="store_true",
               help="Use bundled Music Restoration samples/instruments with fast 21,024 Hz mixer")
p.add_argument("--music-restoration-ips", type=Path,
               help="Optional supplied Music Restore IPS: re-import its samples and instruments into data/restored-audio")
p.add_argument("--audio-freq", type=int, choices=(10512, 13379, 15768, 18157, 21024), default=None,
               help="Audio mixer output rate when --music-restoration is enabled (default: 21024)")
p.add_argument("--unlock-all", action="store_true",
               help="Unlock all Special, Extra (SNES), Retro Battle, and Mirror modes by default even on a fresh save")
p.add_argument("--region", choices=("us", "eu"), default="us",
               help="Target ROM region header (us=AMKE, eu=AMKP; EU retail ROM is byte-identical to US except game code & header checksum)")
p.add_argument("--jp-bc2", action="store_true",
               help="Use the Japanese Battle Course 2 layout (course index 45) via checked BPS delta")
a = p.parse_args()
if a.music_restoration_ips:
    a.music_restoration_ips = a.music_restoration_ips.resolve()
    a.music_restoration = True
audio_freq = a.audio_freq if a.audio_freq is not None else (21024 if a.music_restoration else 10512)
if a.code_padding < 0 or a.code_padding > 65536 or a.code_padding % 4:
    p.error("Code padding must be a multiple of four from 0 to 65536 bytes")
root = Path(__file__).resolve().parents[2]
out = root / 'build-ring'
out.mkdir(exist_ok=True)
# Compiler defines are not make dependencies. Rebuild when policy changes.
if a.music_restoration_ips:
    audio_hash = hashlib.sha256(a.music_restoration_ips.read_bytes()).hexdigest()
elif a.music_restoration:
    audio_hash = hashlib.sha256((root / 'data/restored-audio/samples.bin').read_bytes()).hexdigest()
else:
    audio_hash = "original"
configuration = f"{int(a.boot_ring)}:{a.music}:{a.sunset_art}:{audio_hash}:{audio_freq}:{int(bool(a.unlock_all))}:{int(bool(a.jp_bc2))}"
stamp = out / 'ring-options.txt'
if not stamp.exists() or stamp.read_text() != configuration:
    for obj in out.rglob('*.o'):
        obj.unlink()
    (out / 'retro-battle.stamp').unlink(missing_ok=True)
    stamp.write_text(configuration)
link = (root / 'ld_script.ld').read_text()
# Native decompression scratch extends beyond the frame heap. Put counters
# above the last native global (0x0203EC8C), outside all graphics scratch.
link = link.replace('        . = 0x3EBE8;\n        gMenuState = .; . += 4;', '        . = 0x3D400;\n        src/ringProjection.O3.o(.bss);\n        src/ringProjection.O3.o(COMMON);\n        src/ringSoundControl.O3.o(.bss);\n        src/ringSoundControl.O3.o(COMMON);\n        src/ringIdentity.O3.o(.bss);\n        src/ringIdentity.O3.o(COMMON);\n        ASSERT(. <= 0x3E000, "Subpixel EWRAM overlaps stereo PCM buffer");\n        . = 0x3E000;\n        ring_pcmBufferLeft = .; . += 0x630;\n        src/ringBattleAi.o(.bss);\n        src/ringBattleAi.o(COMMON);\n        src/ringMap.O3.o(.bss);\n        src/ringMap.O3.o(COMMON);\n        . = ALIGN(4);\n        ring_prevSrcPalette = .; . += 0x400;\n        ASSERT(. <= 0x3EB90, "Stereo/Battle/Map EWRAM overlaps native EWRAM globals");\n        . = 0x3EBE8;\n        gMenuState = .; . += 4;\n        . = 0x3EC90;\n        ring_audioTiming = .; . += 64;\n        ring_audioDmaOverride = .; . += 4;\n        ring_audioMenuStarts = .; . += 44;\n        . = 0x3ED00;\n        src/ringSessionState.o(.bss);\n        src/ringSessionState.o(COMMON);\n        src/ringColor.o(.bss);\n        src/ringColor.o(COMMON);\n        src/ringSave.o(.bss);\n        src/ringSave.o(COMMON);\n        src/ringSettings.o(.bss);\n        src/ringSettings.o(COMMON);\n        src/ringOptions.o(.bss);\n        src/ringOptions.o(COMMON);\n        src/ringTimeTrial.o(.bss);\n        src/ringTimeTrial.o(COMMON);\n        src/ringMirror.o(.bss);\n        src/ringMirror.o(COMMON);\n        src/ringSinglePak.o(.bss);\n        src/ringSinglePak.o(COMMON);\n        ASSERT(. <= 0x40000, "Audio counters exceed external RAM");')
# irq_init() copies a fixed 512 bytes from intr_main (220 bytes) into
# sIntrMain (IWRAM 0x03002400). Place position-independent ARM code in the
# copied ROM bytes after intr_main and run it from that IWRAM tail.
link = link.replace('        asm/crt0.o(.text);', '''        asm/crt0.o(.text);
        . = ALIGN(4);
        src/collision.o(.ring_tail);
        ASSERT(. <= intr_main + 0x200, "IWRAM tail code exceeds irq_init's 512-byte intr_main copy");
        __ring_tail_end = .;''')
if a.code_padding:
    link = link.replace('        __ring_tail_end = .;',
                        '        __ring_tail_end = .;\n        . += %d;' % a.code_padding)
link = link.replace('        src/vcount.o(COMMON);', '''        src/vcount.o(COMMON);
        . = 0x6B40;
        src/ringLink.o(.ring_state);
        src/ringLink.o(.bss);
        src/ringLink.o(COMMON);
        ASSERT(. < 0x7500, "Ring state overlaps the system stack reserve");''')
link = link.replace('        data/characterTiles.o(.rodata*);', '''        data/characterTiles.o(.rodata*);
        src/ringLink.o(.text);
        src/ringColor.o(.text);
        src/ringColor.o(.rodata*);
        src/ringSave.o(.text);
        src/ringSave.o(.rodata*);
        src/ringSettings.o(.text);
        src/ringSettings.o(.rodata*);
        src/ringOptions.o(.text);
        src/ringOptions.o(.rodata*);
        src/ringTimeTrial.o(.text);
        src/ringTimeTrial.o(.rodata*);
        src/ringBattleAi.o(.text);
        src/ringBattleAi.o(.rodata*);
        src/ringGhostArchive.o(.text);
        src/ringGhostArchive.o(.rodata*);
        src/ringMirror.o(.text);
        src/ringMirror.o(.rodata*);
        src/ringSinglePak.o(.text);
        src/ringSinglePak.o(.rodata*);
        src/ringTarget.O3.o(.text);
        src/ringProjection.O3.o(.text);
        src/ringProjection.O3.o(.rodata*);
        src/ringSoundControl.O3.o(.text);
        src/ringIdentity.O3.o(.text);
        src/ringIdentity.O3.o(.rodata*);
        src/ringMap.O3.o(.text);
        src/ringMap.O3.o(.rodata*);
        src/ringLink.o(.rodata*);
        src/mp2000/m4a.o(.rodata*);
        src/track.o(.rodata*);
        src/dmaQueue.o(.rodata*);
        src/script.o(.rodata*);
        src/map.o(.rodata*);
        src/palette.o(.rodata*);
        src/list.o(.rodata*);
        src/actorList.O3.o(.rodata*);
        src/frameHeap.o(.rodata*);
        src/camera.o(.rodata*);
        asm/ringBattleData.o(.rodata);
        asm/ringBootloaderData.o(.rodata);
        asm/ringRestoredAudio.o(.rodata);''')
link = link.replace('    /* Discard everything not specifically mentioned above. */', '''    .ring_irq ALIGN(ADDR(.bss) + SIZEOF(.bss), 4) : AT(ALIGN(LOADADDR(.text) + SIZEOF(.text), 4))
    {
        __ring_irq_start = .;
        src/ringLink.o(.ring_irq);
        src/camera.o(.ring_irq);
        src/oam.O3.o(.ring_irq);
        src/collision.o(.ring_irq);
        src/ringColor.o(.ring_irq);
        src/ringProjection.O3.o(.ring_irq);
        src/ringTarget.O3.o(.ring_irq);
        asm/m4a_1.o(.ring_irq);
        . = ALIGN(4);
        __ring_irq_end = .;

    }
    __ring_irq_load = LOADADDR(.ring_irq);
    /* sIntrMain (pinned at 0x03002400) receives intr_main's 512-byte copy. */
    ring_collideFastIwram = 0x03002400 + (ring_collideFast - intr_main);
    ASSERT(__ring_irq_end <= 0x03007960, "Ring IRQ code overlaps the system stack reserve")
    ASSERT(__ring_irq_load + SIZEOF(.ring_irq) <= 0x08FE0000, "ROM content overlaps reserved batteryless save slot at 0x08FE0000")

    /* Discard everything not specifically mentioned above. */''')
(out / 'ld_script.ld').write_text(link)
symbols = (root / 'symbols.txt').read_text()
for name, address in [('gKeyBuf', '0x03006B00'), ('gKeyTriggerBuf', '0x03006B10'),
                      ('gKeyRepeatTriggerBuf', '0x03006B20'), ('sio2_sKeyBuf', '0x03006B30')]:
    import re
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
    build_hash = 'UNKNOWN'
hash_stamp = out / 'build-hash.txt'
if not hash_stamp.exists() or hash_stamp.read_text().strip() != build_hash:
    (out / 'src/ringLink.o').unlink(missing_ok=True)
    hash_stamp.write_text(build_hash)
subprocess.run(['make', 'RING=1', f'GAME_CODE={game_code}', f'RING_BUILD_HASH={build_hash}', f'RING_MUSIC_RESTORE={int(bool(a.music_restoration))}', f'RING_AUDIO_FREQ={audio_freq}', f'RING_BOOT={int(a.boot_ring)}', f'RING_MUSIC={a.music}', f'RING_SUNSET_ART={a.sunset_art}', f'RING_JP_BC2={int(bool(a.jp_bc2))}', f'RING_UNLOCK_ALL={int(bool(a.unlock_all))}', f'-j{a.jobs}', 'mksc-ring.gba', 'mksc-ring.sym'], cwd=root, check=True)
