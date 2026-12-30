"""Shared symbol lookups for ring test harnesses.

The ring build's IWRAM layout moves whenever hot code or buffers change, so
tests must not hard-code addresses such as map.c's BG tilemap buffers.
"""
from pathlib import Path
import subprocess

STOCK_MAP_BUFFER = 0x030006E0


def map_buffer(rom):
    """Return map.c's sBuffer (two 32x32 BG tilemaps) for the ROM's sibling ELF.

    sBuffer is file-static and shares its name with other statics, so locate
    it as the 0x1000 bytes immediately preceding sBufferDirtyMask.
    """
    elf = Path(rom).with_suffix('.elf')
    if not elf.exists():
        fallback = Path(__file__).resolve().parents[2] / 'mksc-ring.elf'
        if fallback.exists():
            elf = fallback
    if not elf.exists():
        return STOCK_MAP_BUFFER
    for line in subprocess.check_output(['arm-none-eabi-nm', str(elf)], text=True).splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[2] == 'sBufferDirtyMask':
            return int(fields[0], 16) - 0x1000
    return STOCK_MAP_BUFFER


def runner_symbol_args(rom):
    """mgba-link options for layout- and colour-profile-dependent probes."""
    args = ['--map-buffer', hex(map_buffer(rom))]
    try:
        args += ['--color-lut', hex(symbol(rom, 'ring_colorLutGBP'))]
    except (KeyError, FileNotFoundError, subprocess.CalledProcessError):
        pass
    return args


def symbol(rom, name, elf=None):
    elf_path = Path(elf) if elf is not None else Path(rom).with_suffix('.elf')
    if not elf_path.exists():
        fallback = Path(__file__).resolve().parents[2] / 'mksc-ring.elf'
        if fallback.exists():
            elf_path = fallback
    for line in subprocess.check_output(['arm-none-eabi-nm', str(elf_path)], text=True).splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[2] == name:
            return int(fields[0], 16)
    raise KeyError(name)


def ring_state_addr(rom, elf=None):
    """Return hex address of RingState (sRing) for --barrier-state / --dump."""
    return hex(symbol(rom, 'sRing', elf=elf))


def color_profiles(rom, elf=None):
    """Return {profile: rgb555 -> displayed PRAM value} for the ROM.

    mGBA recognises the Game Boy Player logo, so emulated runs normally use
    the GBP LUT; real AGB hardware stores the raw colour.
    """
    image = Path(rom).read_bytes()
    profiles = {'agb': lambda color: color}
    for profile, name in (('gbp', 'ring_colorLutGBP'), ('ds', 'ring_colorLutDS')):
        try:
            base = symbol(rom, name, elf=elf) - 0x08000000
        except (KeyError, FileNotFoundError, subprocess.CalledProcessError):
            continue
        profiles[profile] = (lambda base: lambda color: int.from_bytes(
            image[base + 2 * (color & 0x7FFF):base + 2 * (color & 0x7FFF) + 2], 'little'))(base)
    return profiles
