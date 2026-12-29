'use strict';

/**
 * Pure client-side BPS1 & IPS ROM patcher for Mario Kart: Super Circuit - Definitive Edition.
 * Zero external dependencies. Runs 100% locally in the user's browser.
 */

const MKSC_US_CRC32 = 0xed316e37;
const MKSC_EU_CRC32 = 0x20025842;
const MKSC_ROM_SIZE = 0x400000; // 4 MiB stock ROM

const GITHUB_RELEASES_API = 'https://api.github.com/repos/SMarioMan/mksc/releases/latest';

// Precompute IEEE 802.3 CRC32 lookup table
const CRC32_TABLE = (() => {
  const tbl = new Uint32Array(256);
  for (let i = 0; i < 256; i++) {
    let c = i;
    for (let j = 0; j < 8; j++) {
      c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
    }
    tbl[i] = c >>> 0;
  }
  return tbl;
})();

function crc32(bytes, start = 0, end = bytes.length) {
  let crc = 0xffffffff;
  for (let i = start; i < end; i++) {
    crc = CRC32_TABLE[(crc ^ bytes[i]) & 0xff] ^ (crc >>> 8);
  }
  return (crc ^ 0xffffffff) >>> 0;
}

function hex32(n) {
  return (n >>> 0).toString(16).padStart(8, '0');
}

function readU32LE(buf, off) {
  return (
    (buf[off]) |
    (buf[off + 1] << 8) |
    (buf[off + 2] << 16) |
    (buf[off + 3] << 24)
  ) >>> 0;
}

/**
 * Retail EU (AMKP) is byte-identical to US (AMKE) except byte 0xAF ('P' vs 'E')
 * and the 1-byte GBA header complement at 0xBD. Convert between them in memory
 * so either stock ROM can be patched with a US or EU BPS file seamlessly.
 */
function convertMkscRegion(romBytes, targetRegion) {
  const out = new Uint8Array(romBytes);
  out[0xaf] = targetRegion === 'EU' ? 0x50 : 0x45; // 'P' or 'E'
  let sum = 0;
  for (let i = 0xa0; i < 0xbd; i++) {
    sum = (sum + out[i]) & 0xff;
  }
  out[0xbd] = (-(sum + 0x19)) & 0xff;
  return out;
}

function detectMkscRom(bytes) {
  const romCrc = crc32(bytes);
  let gameCode = '';
  if (bytes.length >= 0xb0) {
    gameCode = String.fromCharCode(bytes[0xac], bytes[0xad], bytes[0xae], bytes[0xaf]);
  }
  if (bytes.length === MKSC_ROM_SIZE && romCrc === MKSC_US_CRC32) {
    return { valid: true, region: 'US', gameCode, crc: romCrc };
  }
  if (bytes.length === MKSC_ROM_SIZE && romCrc === MKSC_EU_CRC32) {
    return { valid: true, region: 'EU', gameCode, crc: romCrc };
  }
  return { valid: false, region: null, gameCode, crc: romCrc };
}

/**
 * Apply and CRC32-verify a BPS1 patch.
 * Automatically normalizes US <-> EU stock MKSC header if the patch expects the sibling region.
 */
function applyBps(sourceBytes, patchBytes) {
  if (
    patchBytes.length < 16 ||
    patchBytes[0] !== 0x42 || // 'B'
    patchBytes[1] !== 0x50 || // 'P'
    patchBytes[2] !== 0x53 || // 'S'
    patchBytes[3] !== 0x31    // '1'
  ) {
    throw new Error('Invalid BPS1 patch header.');
  }

  const footerStart = patchBytes.length - 12;
  const expectedSrcCrc = readU32LE(patchBytes, footerStart);
  const expectedTgtCrc = readU32LE(patchBytes, footerStart + 4);
  const expectedPatchCrc = readU32LE(patchBytes, footerStart + 8);

  const actualPatchCrc = crc32(patchBytes, 0, patchBytes.length - 4);
  if (actualPatchCrc !== expectedPatchCrc) {
    throw new Error(
      `Patch file is corrupted (CRC32 ${hex32(actualPatchCrc)}, expected ${hex32(expectedPatchCrc)}).`
    );
  }

  let src = sourceBytes;
  let actualSrcCrc = crc32(src);
  if (actualSrcCrc !== expectedSrcCrc) {
    // Seamless US <-> EU normalization for stock MKSC
    if (actualSrcCrc === MKSC_EU_CRC32 && expectedSrcCrc === MKSC_US_CRC32) {
      src = convertMkscRegion(src, 'US');
      actualSrcCrc = crc32(src);
    } else if (actualSrcCrc === MKSC_US_CRC32 && expectedSrcCrc === MKSC_EU_CRC32) {
      src = convertMkscRegion(src, 'EU');
      actualSrcCrc = crc32(src);
    }
  }

  if (actualSrcCrc !== expectedSrcCrc) {
    throw new Error(
      `Source ROM CRC32 mismatch (got ${hex32(actualSrcCrc)}, patch expects ${hex32(expectedSrcCrc)}). ` +
      'Make sure you selected a clean, unmodified Mario Kart: Super Circuit (USA or Europe) ROM.'
    );
  }

  let pos = 4;
  function readVarint() {
    let val = 0;
    let shift = 1;
    while (pos < footerStart) {
      const x = patchBytes[pos++];
      val += (x & 0x7f) * shift;
      if (x & 0x80) return val;
      shift *= 128;
      val += shift;
    }
    throw new Error('Unexpected end of BPS patch while reading varint.');
  }

  const srcSize = readVarint();
  const tgtSize = readVarint();
  const metaSize = readVarint();
  pos += metaSize;

  if (src.length !== srcSize) {
    throw new Error(`Source ROM size mismatch (got ${src.length} B, patch expects ${srcSize} B).`);
  }

  const target = new Uint8Array(tgtSize);
  let outPos = 0;
  let srcRel = 0;
  let tgtRel = 0;

  while (pos < footerStart) {
    const data = readVarint();
    const cmd = data & 3;
    const len = Math.floor(data / 4) + 1;

    if (outPos + len > tgtSize) {
      throw new Error('BPS patch writes past target size.');
    }

    if (cmd === 0) {
      // SourceRead
      for (let i = 0; i < len; i++) {
        target[outPos] = src[outPos];
        outPos++;
      }
    } else if (cmd === 1) {
      // TargetRead
      target.set(patchBytes.subarray(pos, pos + len), outPos);
      pos += len;
      outPos += len;
    } else if (cmd === 2) {
      // SourceCopy
      const raw = readVarint();
      const delta = (raw & 1) ? -Math.floor(raw / 2) : Math.floor(raw / 2);
      srcRel += delta;
      for (let i = 0; i < len; i++) {
        target[outPos++] = src[srcRel++];
      }
    } else {
      // TargetCopy (byte-by-byte to support overlapping RLE copies)
      const raw = readVarint();
      const delta = (raw & 1) ? -Math.floor(raw / 2) : Math.floor(raw / 2);
      tgtRel += delta;
      for (let i = 0; i < len; i++) {
        target[outPos++] = target[tgtRel++];
      }
    }
  }

  if (outPos !== tgtSize) {
    throw new Error(`BPS output incomplete (${outPos} / ${tgtSize} bytes).`);
  }

  const actualTgtCrc = crc32(target);
  if (actualTgtCrc !== expectedTgtCrc) {
    throw new Error(
      `Patched ROM CRC32 verification failed (got ${hex32(actualTgtCrc)}, expected ${hex32(expectedTgtCrc)}).`
    );
  }

  return { data: target, crc: actualTgtCrc };
}

/**
 * Apply a standard IPS patch ('PATCH' ... 'EOF').
 */
function applyIps(sourceBytes, patchBytes) {
  if (
    patchBytes.length < 8 ||
    patchBytes[0] !== 0x50 || // 'P'
    patchBytes[1] !== 0x41 || // 'A'
    patchBytes[2] !== 0x54 || // 'T'
    patchBytes[3] !== 0x43 || // 'C'
    patchBytes[4] !== 0x48    // 'H'
  ) {
    throw new Error('Invalid IPS patch header.');
  }

  // First pass: determine max output size
  let maxLen = sourceBytes.length;
  let pos = 5;
  while (pos + 3 <= patchBytes.length) {
    if (
      patchBytes[pos] === 0x45 &&
      patchBytes[pos + 1] === 0x4f &&
      patchBytes[pos + 2] === 0x46
    ) {
      pos += 3;
      if (pos + 3 === patchBytes.length) {
        maxLen = (patchBytes[pos] << 16) | (patchBytes[pos + 1] << 8) | patchBytes[pos + 2];
      }
      break;
    }
    const offset = (patchBytes[pos] << 16) | (patchBytes[pos + 1] << 8) | patchBytes[pos + 2];
    pos += 3;
    const size = (patchBytes[pos] << 8) | patchBytes[pos + 1];
    pos += 2;
    if (size === 0) {
      const rleSize = (patchBytes[pos] << 8) | patchBytes[pos + 1];
      pos += 3;
      if (offset + rleSize > maxLen) maxLen = offset + rleSize;
    } else {
      pos += size;
      if (offset + size > maxLen) maxLen = offset + size;
    }
  }

  const target = new Uint8Array(maxLen);
  target.set(sourceBytes.subarray(0, Math.min(sourceBytes.length, maxLen)));

  pos = 5;
  while (pos + 3 <= patchBytes.length) {
    if (
      patchBytes[pos] === 0x45 &&
      patchBytes[pos + 1] === 0x4f &&
      patchBytes[pos + 2] === 0x46
    ) {
      break;
    }
    const offset = (patchBytes[pos] << 16) | (patchBytes[pos + 1] << 8) | patchBytes[pos + 2];
    pos += 3;
    const size = (patchBytes[pos] << 8) | patchBytes[pos + 1];
    pos += 2;
    if (size === 0) {
      const rleSize = (patchBytes[pos] << 8) | patchBytes[pos + 1];
      const val = patchBytes[pos + 2];
      pos += 3;
      target.fill(val, offset, offset + rleSize);
    } else {
      target.set(patchBytes.subarray(pos, pos + size), offset);
      pos += size;
    }
  }

  return { data: target, crc: crc32(target) };
}

function applyPatch(sourceBytes, patchBytes) {
  if (
    patchBytes.length >= 4 &&
    patchBytes[0] === 0x42 &&
    patchBytes[1] === 0x50 &&
    patchBytes[2] === 0x53 &&
    patchBytes[3] === 0x31
  ) {
    return { format: 'BPS1', ...applyBps(sourceBytes, patchBytes) };
  }
  if (
    patchBytes.length >= 5 &&
    patchBytes[0] === 0x50 &&
    patchBytes[1] === 0x41 &&
    patchBytes[2] === 0x54 &&
    patchBytes[3] === 0x43 &&
    patchBytes[4] === 0x48
  ) {
    return { format: 'IPS', ...applyIps(sourceBytes, patchBytes) };
  }
  throw new Error('Unsupported patch format. Please provide a .bps (BPS1) or .ips patch file.');
}

// Export for Node.js unit tests
if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    crc32,
    hex32,
    convertMkscRegion,
    detectMkscRom,
    applyBps,
    applyIps,
    applyPatch,
    MKSC_US_CRC32,
    MKSC_EU_CRC32,
  };
}

// Browser UI controller
if (typeof document !== 'undefined') {
  document.addEventListener('DOMContentLoaded', () => {
    const romDrop = document.getElementById('rom-drop');
    const romInput = document.getElementById('rom-input');
    const romStatus = document.getElementById('rom-status');

    const tabRelease = document.getElementById('tab-release');
    const tabLocal = document.getElementById('tab-local');
    const panelRelease = document.getElementById('panel-release');
    const panelLocal = document.getElementById('panel-local');

    const releaseSelect = document.getElementById('release-select');
    const refreshBtn = document.getElementById('refresh-releases');
    const releaseStatus = document.getElementById('release-status');

    const patchDrop = document.getElementById('patch-drop');
    const patchInput = document.getElementById('patch-input');
    const patchStatus = document.getElementById('patch-status');

    const patchBtn = document.getElementById('patch-btn');
    const resultStatus = document.getElementById('result-status');

    let romBytes = null;
    let romInfo = null;
    let localPatchBytes = null;
    let localPatchName = '';
    let patchMode = 'release';
    let releaseAssets = [];

    function setBox(el, kind, html) {
      el.className = `status-box visible ${kind}`;
      el.innerHTML = html;
    }

    function clearBox(el) {
      el.className = 'status-box';
      el.innerHTML = '';
    }

    function updatePatchButton() {
      const hasRom = Boolean(romBytes);
      const hasPatch =
        patchMode === 'local'
          ? Boolean(localPatchBytes)
          : Boolean(releaseSelect.value);
      patchBtn.disabled = !(hasRom && hasPatch);
    }

    function wireDropzone(zone, input, onFile) {
      zone.addEventListener('dragover', (e) => {
        e.preventDefault();
        zone.classList.add('dragover');
      });
      zone.addEventListener('dragleave', () => zone.classList.remove('dragover'));
      zone.addEventListener('drop', (e) => {
        e.preventDefault();
        zone.classList.remove('dragover');
        if (e.dataTransfer.files && e.dataTransfer.files[0]) {
          onFile(e.dataTransfer.files[0]);
        }
      });
      input.addEventListener('change', () => {
        if (input.files && input.files[0]) {
          onFile(input.files[0]);
        }
      });
    }

    async function handleRomFile(file) {
      clearBox(resultStatus);
      const buf = new Uint8Array(await file.arrayBuffer());
      romBytes = buf;
      romInfo = detectMkscRom(buf);
      const mb = (buf.length / (1024 * 1024)).toFixed(2);
      if (romInfo.valid) {
        setBox(
          romStatus,
          'ok',
          `Verified stock <strong>Mario Kart: Super Circuit (${romInfo.region} / ${romInfo.gameCode})</strong> ` +
            `— <span class="mono">${mb} MiB</span>, CRC32 <span class="mono">0x${hex32(romInfo.crc)}</span>.`
        );
      } else {
        setBox(
          romStatus,
          'warn',
          `Loaded <strong>${file.name}</strong> (<span class="mono">${mb} MiB</span>, CRC32 ` +
            `<span class="mono">0x${hex32(romInfo.crc)}</span>). Expected stock US ` +
            `(<span class="mono">0x${hex32(MKSC_US_CRC32)}</span>) or EU ` +
            `(<span class="mono">0x${hex32(MKSC_EU_CRC32)}</span>) ROM. BPS patching requires a clean base ROM.`
        );
      }
      updatePatchButton();
    }

    async function handlePatchFile(file) {
      clearBox(resultStatus);
      const buf = new Uint8Array(await file.arrayBuffer());
      localPatchBytes = buf;
      localPatchName = file.name;
      const isBps =
        buf.length >= 4 && buf[0] === 0x42 && buf[1] === 0x50 && buf[2] === 0x53 && buf[3] === 0x31;
      const isIps =
        buf.length >= 5 &&
        buf[0] === 0x50 &&
        buf[1] === 0x41 &&
        buf[2] === 0x54 &&
        buf[3] === 0x43 &&
        buf[4] === 0x48;
      if (isBps || isIps) {
        setBox(
          patchStatus,
          'ok',
          `Loaded <strong>${file.name}</strong> (${isBps ? 'BPS1' : 'IPS'}, ` +
            `<span class="mono">${(buf.length / 1024).toFixed(1)} KiB</span>).`
        );
      } else {
        setBox(
          patchStatus,
          'err',
          `<strong>${file.name}</strong> does not have a valid BPS1 or IPS header.`
        );
        localPatchBytes = null;
      }
      updatePatchButton();
    }

    async function fetchLatestRelease() {
      releaseSelect.innerHTML = '<option value="">Checking GitHub Releases...</option>';
      releaseAssets = [];
      clearBox(releaseStatus);
      try {
        const res = await fetch(GITHUB_RELEASES_API, {
          headers: { Accept: 'application/vnd.github+json' },
        });
        if (!res.ok) {
          throw new Error(`HTTP ${res.status}`);
        }
        const rel = await res.json();
        const bpsAssets = (rel.assets || []).filter((a) =>
          /\.(bps|ips)$/i.test(a.name)
        );
        releaseAssets = bpsAssets;
        if (bpsAssets.length === 0) {
          releaseSelect.innerHTML = '<option value="">No .bps/.ips release assets found yet</option>';
          setBox(
            releaseStatus,
            'info',
            'No published <code>.bps</code> release assets were found yet. Switch to ' +
              '<strong>Local Patch File</strong> to apply a <code>.bps</code> or <code>.ips</code> file from disk.'
          );
        } else {
          releaseSelect.innerHTML = bpsAssets
            .map(
              (a, idx) =>
                `<option value="${idx}">${a.name} (${(a.size / 1024).toFixed(0)} KiB)</option>`
            )
            .join('');
          setBox(
            releaseStatus,
            'info',
            `Loaded <strong>${rel.name || rel.tag_name}</strong> from GitHub Releases ` +
              `(${bpsAssets.length} patch file${bpsAssets.length === 1 ? '' : 's'}).`
          );
        }
      } catch (err) {
        releaseSelect.innerHTML = '<option value="">Unable to reach GitHub Releases</option>';
        setBox(
          releaseStatus,
          'warn',
          `Could not fetch latest GitHub release (${err.message}). ` +
            'Use the <strong>Local Patch File</strong> tab to drop a <code>.bps</code> or <code>.ips</code> file directly.'
        );
      }
      updatePatchButton();
    }

    tabRelease.addEventListener('click', () => {
      patchMode = 'release';
      tabRelease.classList.add('active');
      tabLocal.classList.remove('active');
      panelRelease.classList.remove('hidden');
      panelLocal.classList.add('hidden');
      updatePatchButton();
    });

    tabLocal.addEventListener('click', () => {
      patchMode = 'local';
      tabLocal.classList.add('active');
      tabRelease.classList.remove('active');
      panelLocal.classList.remove('hidden');
      panelRelease.classList.add('hidden');
      updatePatchButton();
    });

    refreshBtn.addEventListener('click', fetchLatestRelease);
    releaseSelect.addEventListener('change', updatePatchButton);

    wireDropzone(romDrop, romInput, handleRomFile);
    wireDropzone(patchDrop, patchInput, handlePatchFile);

    patchBtn.addEventListener('click', async () => {
      if (!romBytes) return;
      patchBtn.disabled = true;
      setBox(resultStatus, 'info', 'Patching ROM in browser memory...');

      try {
        let patchData = localPatchBytes;
        let outName = 'mksc-definitive.gba';

        if (patchMode === 'release') {
          const asset = releaseAssets[Number(releaseSelect.value)];
          if (!asset) throw new Error('No release patch selected.');
          setBox(resultStatus, 'info', `Downloading <strong>${asset.name}</strong>...`);
          const res = await fetch(asset.browser_download_url);
          if (!res.ok) throw new Error(`Failed to download patch (HTTP ${res.status}).`);
          patchData = new Uint8Array(await res.arrayBuffer());
          outName = asset.name.replace(/\.(bps|ips)$/i, '.gba');
        } else if (localPatchName) {
          outName = localPatchName.replace(/\.(bps|ips)$/i, '.gba');
        }

        const result = applyPatch(romBytes, patchData);
        const blob = new Blob([result.data], { type: 'application/octet-stream' });
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = outName;
        document.body.appendChild(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 10000);

        const outMb = (result.data.length / (1024 * 1024)).toFixed(2);
        setBox(
          resultStatus,
          'ok',
          `Success! Downloaded <strong>${outName}</strong> (${result.format}, ` +
            `<span class="mono">${outMb} MiB</span>, verified CRC32 ` +
            `<span class="mono">0x${hex32(result.crc)}</span>).`
        );
      } catch (err) {
        setBox(resultStatus, 'err', `Patch failed: ${err.message}`);
      } finally {
        updatePatchButton();
      }
    });

    fetchLatestRelease();
  });
}
