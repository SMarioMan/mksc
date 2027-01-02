#!/usr/bin/env python3
"""Unit tests for the static GitHub Pages browser ROM patcher (docs/patcher.js)."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import sys

RELEASE_DIR = Path(__file__).resolve().parent
ROOT = RELEASE_DIR.parents[1]
sys.path.insert(0, str(RELEASE_DIR))

from bps import create_bps  # noqa: E402


@unittest.skipUnless(shutil.which('node'), 'node is required to test docs/patcher.js')
class PatcherWebTests(unittest.TestCase):
    def _run_node(self, script: str) -> str:
        res = subprocess.run(
            ['node', '-e', script],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if res.returncode != 0:
            self.fail(f'node exited {res.returncode}:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}')
        return res.stdout

    def test_synthetic_bps1_and_ips_and_error_handling(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            src = bytes((i * 37 + 11) & 0xFF for i in range(4096))
            tgt = bytearray(src)
            tgt[128:192] = bytes((i ^ 0xA5) for i in range(64))
            tgt.extend(src[512:768])  # forces SourceCopy
            tgt = bytes(tgt)
            patch = create_bps(src, tgt)

            src_p = td_path / 'src.bin'
            tgt_p = td_path / 'tgt.bin'
            bps_p = td_path / 'test.bps'
            src_p.write_bytes(src)
            tgt_p.write_bytes(tgt)
            bps_p.write_bytes(patch)

            script = f"""
const fs = require('fs');
const assert = require('assert');
const p = require('./docs/patcher.js');

const src = new Uint8Array(fs.readFileSync({json.dumps(str(src_p))}));
const tgt = new Uint8Array(fs.readFileSync({json.dumps(str(tgt_p))}));
const bps = new Uint8Array(fs.readFileSync({json.dumps(str(bps_p))}));

// 1. Valid BPS1 round-trip
const r = p.applyPatch(src, bps);
assert.strictEqual(r.format, 'BPS1');
assert.strictEqual(r.data.length, tgt.length);
assert.strictEqual(r.crc, p.crc32(tgt));
assert.deepStrictEqual(Buffer.from(r.data), Buffer.from(tgt));

// 2. Corrupted patch CRC32 rejected
const badPatch = new Uint8Array(bps);
badPatch[10] ^= 0xFF;
assert.throws(() => p.applyPatch(src, badPatch), /corrupted/i);

// 3. Wrong source ROM rejected
const badSrc = new Uint8Array(src);
badSrc[0] ^= 0x01;
assert.throws(() => p.applyPatch(badSrc, bps), /CRC32 mismatch/i);

// 4. IPS + RLE extension
const ipsSrc = new Uint8Array([0, 1, 2, 3, 4, 5, 6, 7]);
const ipsPatch = new Uint8Array([
  0x50,0x41,0x54,0x43,0x48,
  0x00,0x00,0x01, 0x00,0x02, 0xaa,0xbb,
  0x00,0x00,0x05, 0x00,0x00, 0x00,0x04, 0xff,
  0x45,0x4f,0x46
]);
const rIps = p.applyPatch(ipsSrc, ipsPatch);
assert.strictEqual(rIps.format, 'IPS');
assert.deepStrictEqual(Array.from(rIps.data), [0, 0xaa, 0xbb, 3, 4, 0xff, 0xff, 0xff, 0xff]);
console.log('OK');
"""
            out = self._run_node(script)
            self.assertIn('OK', out)

    def test_real_mksc_us_and_eu_normalization(self):
        base_path = ROOT / 'baserom.gba'
        ring_path = ROOT / 'mksc-ring.gba'
        if not (base_path.exists() and ring_path.exists()):
            self.skipTest('baserom.gba or mksc-ring.gba not present')

        with tempfile.TemporaryDirectory() as td:
            bps_p = Path(td) / 'mksc-def.bps'
            bps_p.write_bytes(create_bps(base_path.read_bytes(), ring_path.read_bytes()))
            script = f"""
const fs = require('fs');
const assert = require('assert');
const p = require('./docs/patcher.js');

const us = new Uint8Array(fs.readFileSync({json.dumps(str(base_path))}));
const expected = new Uint8Array(fs.readFileSync({json.dumps(str(ring_path))}));
const patch = new Uint8Array(fs.readFileSync({json.dumps(str(bps_p))}));

const usInfo = p.detectMkscRom(us);
assert.strictEqual(usInfo.valid, true);
assert.strictEqual(usInfo.region, 'US');
assert.strictEqual(usInfo.gameCode, 'AMKE');

const rUs = p.applyPatch(us, patch);
assert.strictEqual(rUs.crc, p.crc32(expected));

// Auto-normalize EU (AMKP) ROM against US BPS1 patch
const eu = p.convertMkscRegion(us, 'EU');
const euInfo = p.detectMkscRom(eu);
assert.strictEqual(euInfo.valid, true);
assert.strictEqual(euInfo.region, 'EU');
assert.strictEqual(euInfo.gameCode, 'AMKP');

const rEu = p.applyPatch(eu, patch);
assert.strictEqual(rEu.crc, p.crc32(expected));
console.log('OK');
"""
            out = self._run_node(script)
            self.assertIn('OK', out)

    def test_select_default_release_asset(self):
        script = """
const assert = require('assert');
const p = require('./docs/patcher.js');

// Empty release
assert.strictEqual(p.selectDefaultReleaseAsset([]), -1);

// Future single-patch release
assert.strictEqual(
  p.selectDefaultReleaseAsset([{ name: 'mksc-definitive.bps' }]),
  0
);

// Definitive US + EU pair -> prefers primary mksc-definitive.bps
assert.strictEqual(
  p.selectDefaultReleaseAsset([
    { name: 'mksc-definitive-eu.bps' },
    { name: 'mksc-definitive.bps' },
  ]),
  1
);

// Legacy v0.1.0 8-patch release -> prefers mksc-ring.ips
assert.strictEqual(
  p.selectDefaultReleaseAsset([
    { name: 'mksc-ring-boot-japanese-sunset.ips' },
    { name: 'mksc-ring-boot.ips' },
    { name: 'mksc-ring-shared.ips' },
    { name: 'mksc-ring.ips' },
  ]),
  3
);
console.log('OK');
"""
        out = self._run_node(script)
        self.assertIn('OK', out)


if __name__ == '__main__':
    unittest.main()
