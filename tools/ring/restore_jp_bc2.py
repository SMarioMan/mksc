#!/usr/bin/env python3
"""Import the Japanese Battle Course 2 layout (course index 45) as a small BPS delta.

The normal build consumes only the small BPS fixture. To recreate it, provide
both original ROMs to this script; neither ROM is copied into the repository.
Course headers use relative offsets, so appending the record preserves relocation.
"""
import argparse
import hashlib
from pathlib import Path
import struct
import sys

from restore_battle_assets import apply_bps
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'release'))
from bps import create_bps, verify_no_rom_leak

BASE = 0x258000
COURSE = 45
JAPANESE_SHA1 = '88ffde363b05264a99a4d5ada0c80a00196a94d7'
US_SHA1 = '9d327c030c3e2d9007990518594f70c3340ac56f'
FIXTURE = Path(__file__).parent / 'fixtures/japanese-bc2-layout.bps'


def course_record(rom):
    offs = [struct.unpack_from('<I', rom, BASE + i * 4)[0] for i in range(48)]
    begin = offs[COURSE]
    next_offs = sorted(o for o in offs if o > begin)
    end = next_offs[0] if next_offs else 0x308000 - BASE
    return rom[BASE + begin:BASE + end]


def restore(course_data, source, overwrite_table=True):
    course = apply_bps(course_record(source), FIXTURE.read_bytes())
    assert len(course) == 4600, f'Unexpected JP Battle Course 2 size: {len(course)}'
    destination = len(course_data)
    course_data += course
    if overwrite_table:
        struct.pack_into('<I', course_data, COURSE * 4, destination)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--us-rom', required=True, type=Path)
    parser.add_argument('--japanese-rom', required=True, type=Path)
    args = parser.parse_args()
    us, japanese = args.us_rom.read_bytes(), args.japanese_rom.read_bytes()
    assert hashlib.sha1(us).hexdigest() == US_SHA1
    assert hashlib.sha1(japanese).hexdigest() == JAPANESE_SHA1
    src_rec = course_record(us)
    dst_rec = course_record(japanese)
    patch = create_bps(src_rec, dst_rec)
    assert apply_bps(src_rec, patch) == dst_rec
    verify_no_rom_leak(patch, us)
    FIXTURE.write_bytes(patch)
    print(f'Imported Japanese Battle Course 2 layout: {len(patch)}-byte verified zero-leak delta')


if __name__ == '__main__':
    main()
