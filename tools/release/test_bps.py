#!/usr/bin/env python3
"""ROM-free unit tests for tools/release/bps.py."""
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bps


class BpsTest(unittest.TestCase):
    def test_roundtrip_relocated_blocks(self):
        src = bytes((i * 37 + 13) & 0xFF for i in range(4096))
        # Shift a block and insert new mod code in the middle.
        mod_code = bytes((i * 17 + 99) & 0xFF for i in range(128))
        tgt = src[:512] + mod_code + src[1024:3072] + src[512:1024] + src[3072:]
        patch = bps.create_bps(src, tgt)
        self.assertEqual(bps.apply_bps(src, patch), tgt)
        # Relocated source blocks must be encoded as SourceCopy, not literal TargetRead.
        bps.verify_no_rom_leak(patch, src, min_run=32)

    def test_leak_verifier_catches_literal_rom_bytes(self):
        src = bytes((i * 53 + 7) & 0xFF for i in range(256))
        # Manually craft a malicious BPS that embeds 64 literal source bytes in TargetRead.
        import struct, zlib
        out = bytearray(b'BPS1')
        out += bps._encode_varint(len(src))
        out += bps._encode_varint(64)
        out += bps._encode_varint(0)
        out += bps._encode_varint(((64 - 1) << 2) | 1)  # TargetRead 64B
        out += src[64:128]
        out += struct.pack('<II', zlib.crc32(src) & 0xFFFFFFFF, zlib.crc32(src[64:128]) & 0xFFFFFFFF)
        out += struct.pack('<I', zlib.crc32(out) & 0xFFFFFFFF)
        with self.assertRaises(ValueError):
            bps.verify_no_rom_leak(bytes(out), src, min_run=32)


if __name__ == '__main__':
    unittest.main()
