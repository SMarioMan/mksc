#!/usr/bin/env python3
"""Runtime Options save-file builder for single-ROM testing.

Creates valid 64 KiB Flash64 saves with arbitrary MKST v2 option combinations
against the single shipping Definitive Edition ROM (mksc-ring.gba), eliminating
the need for special compile-time ROM build variants in test suites.
"""

from __future__ import annotations

from pathlib import Path
import struct
import subprocess
import tempfile

MKST_MAGIC = 0x54534B4D
MKST_VERSION = 3
MKST_SAVE_OFFSET = 0x8D0

# Bit positions matching include/ringSettings.h
OPT_BITS = {
    'unlock_all': 0,
    'shared_audio': 1,
    'stereo': 2,
    'jp_sunset': 3,
    'jp_bc2': 4,
    'tt_splits': 5,
    'director_audio': 6,
    'boot_ring': 7,
    'balloon_colors': 8,
    'player_markers': 9,
    'minimap_colors': 10,
    'modern_scoring': 11,
    'tt_quick_reset': 12,
}

# Definitive Edition default flag bitmask
DEFAULT_FLAGS = (
    (1 << OPT_BITS['stereo'])
    | (1 << OPT_BITS['jp_sunset'])
    | (1 << OPT_BITS['jp_bc2'])
    | (1 << OPT_BITS['tt_splits'])
    | (1 << OPT_BITS['balloon_colors'])
    | (1 << OPT_BITS['player_markers'])
    | (1 << OPT_BITS['minimap_colors'])
    | (1 << OPT_BITS['modern_scoring'])
    | (1 << OPT_BITS['tt_quick_reset'])
)

COLOR_PROFILES = {'auto': 0, 'gba': 1, 'ds': 2, 'gbp': 3}
AUTO_DRIVE = {'off': 0, 'all': 1, 'peers': 2}
SPRITE_LOD = {'auto': 0, 'full': 1, 'stock': 2}
MUSIC_MODES = {'original': 0, 'enhanced': 1, 'off': 2}


FLASH_CHECKSUM_XOR = 0x2CB4
FLASH_SAVE_RECORD_SIZE = 0x0BF4


def _recompute_flash_sector_checksum(buf: bytearray, sector_off: int, size: int = FLASH_SAVE_RECORD_SIZE) -> None:
    """Recompute MKSC's exact 16-bit Flash64 checksum: sum(u16[1..size/2-1]) ^ 0x2CB4."""
    count = (size - 2) // 2
    csum = (sum(struct.unpack_from(f'<{count}H', buf, sector_off + 2)) & 0xFFFF) ^ FLASH_CHECKSUM_XOR
    struct.pack_into('<H', buf, sector_off, csum)


def patch_flash64_options(
    sav_bytes: bytes,
    *,
    cpu_fill: int | None = None,
    color_profile: str | int | None = None,
    auto_drive: str | int | None = None,
    sprite_lod: str | int | None = None,
    rumble_mode: int | None = None,
    voice_mode: int | None = None,
    music_mode: str | int | None = None,
    **flag_overrides: bool,
) -> bytes:
    """Patch MKST v3 settings inside every active main-save sector (0x10/0x11)
    of a 64 KiB Flash64 image and update each sector's 16-bit checksum."""
    assert len(sav_bytes) == 65536, f'Expected 64 KiB Flash64 save, got {len(sav_bytes)} B'
    buf = bytearray(sav_bytes)
    patched = 0
    for s in range(16):
        off = s * 4096
        rec_id = buf[off + 6]
        if rec_id not in (0x10, 0x11):
            continue
        if all(b == 0xFF for b in buf[off:off + 16]):
            continue
        # Main save record (0x02032B80) maps directly to sector + 0; RingSettings is at +0x8D0.
        m_off = off + MKST_SAVE_OFFSET
        magic, ver, cur_fill, flags, cur_lod, cur_col, cur_ad, cur_rmb, cur_vox, cur_mus = struct.unpack_from(
            '<IBBHBBBBBB', buf, m_off
        )
        if magic != MKST_MAGIC or ver != MKST_VERSION:
            magic, ver, cur_fill, flags = MKST_MAGIC, MKST_VERSION, 0, DEFAULT_FLAGS
            cur_lod, cur_col, cur_ad, cur_rmb, cur_vox, cur_mus = 0, 0, 0, 0, 1, 1
        for k, v in flag_overrides.items():
            if k not in OPT_BITS:
                raise KeyError(f'Unknown MKST option flag: {k}')
            bit = 1 << OPT_BITS[k]
            if v:
                flags |= bit
            else:
                flags &= ~bit
        if cpu_fill is not None:
            cur_fill = int(cpu_fill) & 0xFF
        if color_profile is not None:
            cur_col = COLOR_PROFILES[color_profile] if isinstance(color_profile, str) else int(color_profile)
        if auto_drive is not None:
            cur_ad = AUTO_DRIVE[auto_drive] if isinstance(auto_drive, str) else int(auto_drive)
        if sprite_lod is not None:
            cur_lod = SPRITE_LOD[sprite_lod] if isinstance(sprite_lod, str) else int(sprite_lod)
        if rumble_mode is not None:
            cur_rmb = int(rumble_mode) & 0xFF
        if voice_mode is not None:
            cur_vox = int(voice_mode) & 0xFF
        if music_mode is not None:
            cur_mus = MUSIC_MODES[music_mode] if isinstance(music_mode, str) else int(music_mode)
        struct.pack_into(
            '<IBBHBBBBBB2B', buf, m_off,
            magic, ver, cur_fill, flags, cur_lod, cur_col, cur_ad, cur_rmb, cur_vox, cur_mus, 0, 0,
        )
        _recompute_flash_sector_checksum(buf, off)
        patched += 1
    assert patched >= 1, 'No active Flash64 main save sector (0x10/0x11) found to patch'
    return bytes(buf)


def build_options_save(
    runner: Path,
    bios: Path,
    rom: Path,
    out_sav: Path,
    base_sav: Path | None = None,
    **opts,
) -> Path:
    """Create a 64 KiB Flash64 save configured with the requested runtime Options."""
    if base_sav is not None and base_sav.exists() and base_sav.stat().st_size == 65536:
        raw = base_sav.read_bytes()
    else:
        with tempfile.TemporaryDirectory() as td:
            tmp_sav = Path(td) / 'base.sav'
            inp = Path(td) / 'in.csv'
            # Boot -> Title -> Options -> RIGHT/LEFT (mark dirty) -> B (flush 0x10/0x11)
            ev = [
                (420, 0, 8), (426, 0, 0),
                (500, 0, 8), (506, 0, 0),
                (570, 0, 128), (576, 0, 0),
                (590, 0, 128), (596, 0, 0),
                (610, 0, 128), (616, 0, 0),
                (640, 0, 1), (646, 0, 0),
                (730, 0, 16), (736, 0, 0),
                (750, 0, 32), (756, 0, 0),
                (780, 0, 2), (786, 0, 0),
            ]
            inp.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in ev) + '\n')
            subprocess.run([
                str(runner), '--players', '1', '--rom', str(rom), '--bios', str(bios),
                '--input', str(inp), '--frames', '960', '--save-file', str(tmp_sav),
            ], capture_output=True, text=True, timeout=60, check=True)
            raw = tmp_sav.read_bytes()
    out_sav.parent.mkdir(parents=True, exist_ok=True)
    out_sav.write_bytes(patch_flash64_options(raw, **opts))
    return out_sav
