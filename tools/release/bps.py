#!/usr/bin/env python3
"""Pure-Python BPS (Beat Patch System) encoder, decoder, and ROM-leak verifier."""
from __future__ import annotations
import struct
import zlib

BPS_MAGIC = b'BPS1'


def _encode_varint(val: int) -> bytes:
    out = bytearray()
    while True:
        x = val & 0x7F
        val >>= 7
        if val == 0:
            out.append(0x80 | x)
            return bytes(out)
        out.append(x)
        val -= 1


def _decode_varint(data: bytes, pos: int) -> tuple[int, int]:
    val = 0
    shift = 1
    while True:
        x = data[pos]
        pos += 1
        val += (x & 0x7F) * shift
        if x & 0x80:
            return val, pos
        shift <<= 7
        val += shift


def _encode_signed(delta: int) -> bytes:
    if delta < 0:
        return _encode_varint(((-delta) << 1) | 1)
    return _encode_varint(delta << 1)


def _decode_signed(data: bytes, pos: int) -> tuple[int, int]:
    raw, pos = _decode_varint(data, pos)
    if raw & 1:
        return -(raw >> 1), pos
    return raw >> 1, pos


def create_bps(source: bytes, target: bytes, metadata: bytes = b'') -> bytes:
    """Create a valid BPS1 patch encoding relocated source blocks as SourceCopy."""
    src_len = len(source)
    tgt_len = len(target)

    # Index 8-byte blocks of source (step 4 for speed & strong coverage on 4-byte aligned ARM/Thumb).
    index: dict[bytes, int] = {}
    for off in range(0, src_len - 8, 4):
        key = source[off:off + 8]
        if key not in index:
            index[key] = off

    out = bytearray(BPS_MAGIC)
    out += _encode_varint(src_len)
    out += _encode_varint(tgt_len)
    out += _encode_varint(len(metadata))
    out += metadata

    src_rel = 0
    pos = 0
    lit_buf = bytearray()

    def flush_lit():
        if lit_buf:
            out.extend(_encode_varint(((len(lit_buf) - 1) << 2) | 1))
            out.extend(lit_buf)
            lit_buf.clear()

    while pos < tgt_len:
        # 1. SourceRead: identical bytes at the exact same offset.
        if pos < src_len and source[pos] == target[pos]:
            run = 1
            limit = min(src_len, tgt_len)
            while pos + run < limit and source[pos + run] == target[pos + run]:
                run += 1
            if run >= 4 or not lit_buf:
                flush_lit()
                out.extend(_encode_varint(((run - 1) << 2) | 0))
                pos += run
                continue

        # 2. SourceCopy: relocated match in source (>= 8 bytes).
        if pos + 8 <= tgt_len:
            match_off = index.get(target[pos:pos + 8])
            if match_off is not None:
                run = 8
                max_run = min(src_len - match_off, tgt_len - pos)
                while run < max_run and source[match_off + run] == target[pos + run]:
                    run += 1
                flush_lit()
                out.extend(_encode_varint(((run - 1) << 2) | 2))
                out.extend(_encode_signed(match_off - src_rel))
                src_rel = match_off + run
                pos += run
                continue

        lit_buf.append(target[pos])
        pos += 1

    flush_lit()

    src_crc = zlib.crc32(source) & 0xFFFFFFFF
    tgt_crc = zlib.crc32(target) & 0xFFFFFFFF
    out += struct.pack('<II', src_crc, tgt_crc)
    patch_crc = zlib.crc32(out) & 0xFFFFFFFF
    out += struct.pack('<I', patch_crc)
    return bytes(out)


def apply_bps(source: bytes, patch: bytes) -> bytes:
    """Apply and CRC-verify a BPS1 patch."""
    if len(patch) < 16 or patch[:4] != BPS_MAGIC:
        raise ValueError('Not a valid BPS1 patch')
    expected_patch_crc = struct.unpack_from('<I', patch, len(patch) - 4)[0]
    actual_patch_crc = zlib.crc32(patch[:-4]) & 0xFFFFFFFF
    if actual_patch_crc != expected_patch_crc:
        raise ValueError('BPS patch CRC mismatch')

    expected_src_crc, expected_tgt_crc = struct.unpack_from('<II', patch, len(patch) - 12)
    if (zlib.crc32(source) & 0xFFFFFFFF) != expected_src_crc:
        raise ValueError('BPS source CRC mismatch')

    pos = 4
    src_len, pos = _decode_varint(patch, pos)
    tgt_len, pos = _decode_varint(patch, pos)
    meta_len, pos = _decode_varint(patch, pos)
    pos += meta_len
    if len(source) != src_len:
        raise ValueError(f'BPS source size mismatch: {len(source)} != {src_len}')

    out = bytearray()
    src_rel = 0
    tgt_rel = 0
    end = len(patch) - 12
    while pos < end:
        cmd, pos = _decode_varint(patch, pos)
        act = cmd & 3
        length = (cmd >> 2) + 1
        if act == 0:  # SourceRead
            out.extend(source[len(out):len(out) + length])
        elif act == 1:  # TargetRead
            out.extend(patch[pos:pos + length])
            pos += length
        elif act == 2:  # SourceCopy
            delta, pos = _decode_signed(patch, pos)
            src_rel += delta
            out.extend(source[src_rel:src_rel + length])
            src_rel += length
        else:  # TargetCopy
            delta, pos = _decode_signed(patch, pos)
            tgt_rel += delta
            for _ in range(length):
                out.append(out[tgt_rel])
                tgt_rel += 1

    if len(out) != tgt_len:
        raise ValueError(f'BPS target size mismatch: {len(out)} != {tgt_len}')
    if (zlib.crc32(out) & 0xFFFFFFFF) != expected_tgt_crc:
        raise ValueError('BPS target CRC mismatch')
    return bytes(out)


def verify_no_rom_leak(patch: bytes, source: bytes, min_run: int = 32) -> None:
    """Fail if any literal TargetRead run of >= min_run non-trivial bytes appears in source."""
    pos = 4
    _, pos = _decode_varint(patch, pos)
    _, pos = _decode_varint(patch, pos)
    meta_len, pos = _decode_varint(patch, pos)
    pos += meta_len
    end = len(patch) - 12
    while pos < end:
        cmd, pos = _decode_varint(patch, pos)
        act = cmd & 3
        length = (cmd >> 2) + 1
        if act == 1:
            lit = patch[pos:pos + length]
            pos += length
            if length >= min_run:
                for off in range(0, length - min_run + 1, min_run):
                    chunk = lit[off:off + min_run]
                    # Ignore trivial padding/zeros/0xFF fills
                    if len(set(chunk)) < 4:
                        continue
                    found = source.find(chunk)
                    if found >= 0:
                        raise ValueError(
                            f'ROM leak detected in BPS TargetRead: {min_run}B at literal+{off} matches source@0x{found:X}'
                        )
        elif act in (2, 3):
            _, pos = _decode_signed(patch, pos)
