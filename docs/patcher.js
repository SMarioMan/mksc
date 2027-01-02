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

function escapeHtml(str) {
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function formatSize(bytes) {
  if (bytes >= 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(2)} MiB`;
  }
  return `${Math.max(1, Math.round(bytes / 1024))} KiB`;
}

/**
 * Pick the best default patch asset index from a GitHub release's .bps/.ips list.
 * Prefers the unified Definitive Edition BPS patch, falling back gracefully for
 * legacy multi-patch releases (like v0.1.0).
 */
function selectDefaultReleaseAsset(assets) {
  if (!assets || assets.length === 0) return -1;
  if (assets.length === 1) return 0;

  const patterns = [
    /^mksc-definitive\.bps$/i,
    /^mksc-definitive(?!.*(-eu|unlock)).*\.bps$/i,
    /^mksc-ring\.bps$/i,
    /^mksc-ring\.ips$/i,
    /\.bps$/i,
  ];
  for (const re of patterns) {
    const idx = assets.findIndex((a) => re.test(a.name || ''));
    if (idx !== -1) return idx;
  }
  return 0;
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

async function computeSha1Hex(bytes) {
  if (typeof crypto === 'undefined' || !crypto.subtle) {
    return null;
  }
  const digest = await crypto.subtle.digest('SHA-1', bytes);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('')
    .toUpperCase();
}

async function downloadReleaseAsset(asset) {
  // Prefer GitHub API asset endpoint with octet-stream Accept header (CORS-safe redirect
  // to objects.githubusercontent.com), falling back to browser_download_url.
  if (asset.url) {
    try {
      const apiRes = await fetch(asset.url, {
        headers: { Accept: 'application/octet-stream' },
      });
      if (apiRes.ok) {
        return new Uint8Array(await apiRes.arrayBuffer());
      }
    } catch (_) {
      // Fall through to browser_download_url
    }
  }
  const res = await fetch(asset.browser_download_url);
  if (!res.ok) {
    throw new Error(`Failed to download patch (HTTP ${res.status}).`);
  }
  return new Uint8Array(await res.arrayBuffer());
}

// Export for Node.js unit tests
if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    crc32,
    hex32,
    convertMkscRegion,
    detectMkscRom,
    selectDefaultReleaseAsset,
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
    const cabinet = document.getElementById('patcher-cabinet');
    const releaseBadge = document.getElementById('release-badge');

    const romDrop = document.getElementById('rom-drop');
    const romInput = document.getElementById('rom-input');
    const romFilename = document.getElementById('rom-filename');
    const romCrcEl = document.getElementById('rom-crc');
    const romSha1El = document.getElementById('rom-sha1');
    const romVerifyEl = document.getElementById('rom-verify');

    const patchRowLabel = document.getElementById('patch-row-label');
    const releaseSingle = document.getElementById('release-single');
    const releaseSingleName = document.getElementById('release-single-name');
    const releaseSingleSize = document.getElementById('release-single-size');
    const releaseMulti = document.getElementById('release-multi');
    const releaseSelect = document.getElementById('release-select');
    const refreshBtn = document.getElementById('refresh-releases');

    const patchDrop = document.getElementById('patch-drop');
    const patchInput = document.getElementById('patch-input');
    const patchFilename = document.getElementById('patch-filename');
    const patchHint = document.getElementById('patch-hint');
    const toggleSourceBtn = document.getElementById('toggle-patch-source');
    const releaseInfo = document.getElementById('release-info');

    const patchBtn = document.getElementById('patch-btn');
    const resultStatus = document.getElementById('result-status');

    let romBytes = null;
    let romInfo = null;
    let localPatchBytes = null;
    let localPatchName = '';
    let patchMode = 'release'; // 'release' | 'local'
    let releaseAssets = [];
    let latestRelease = null;
    let selectedReleaseIdx = -1;
    let releaseHintText = 'Fetching latest patch from GitHub Releases\u2026';

    function setBanner(kind, html) {
      resultStatus.className = `status-banner visible ${kind}`;
      resultStatus.innerHTML = html;
    }

    function clearBanner() {
      resultStatus.className = 'status-banner';
      resultStatus.innerHTML = '';
    }

    function updatePatchButton() {
      const hasRom = Boolean(romBytes);
      const hasPatch =
        patchMode === 'local'
          ? Boolean(localPatchBytes)
          : selectedReleaseIdx >= 0 && Boolean(releaseAssets[selectedReleaseIdx]);
      patchBtn.disabled = !(hasRom && hasPatch);
    }

    function renderPatchControls() {
      if (patchMode === 'local') {
        releaseSingle.classList.add('hidden');
        releaseMulti.classList.add('hidden');
        patchDrop.classList.remove('hidden');
        patchRowLabel.setAttribute('for', 'patch-input');
        toggleSourceBtn.textContent = 'Use latest release';
        if (localPatchBytes) {
          const isBps =
            localPatchBytes.length >= 4 &&
            localPatchBytes[0] === 0x42 &&
            localPatchBytes[1] === 0x50 &&
            localPatchBytes[2] === 0x53 &&
            localPatchBytes[3] === 0x31;
          patchHint.textContent = `Local ${isBps ? 'BPS1' : 'IPS'} patch (${formatSize(localPatchBytes.length)}) ready.`;
        } else {
          patchHint.textContent = 'Select a .bps or .ips patch file from your computer.';
        }
      } else {
        patchDrop.classList.add('hidden');
        toggleSourceBtn.textContent = 'Use local file';
        if (releaseAssets.length === 1) {
          const asset = releaseAssets[0];
          releaseSingleName.textContent = asset.name;
          releaseSingleSize.textContent = `(${formatSize(asset.size)})`;
          releaseSingle.classList.remove('hidden');
          releaseMulti.classList.add('hidden');
          patchRowLabel.removeAttribute('for');
          patchHint.textContent = releaseHintText;
        } else {
          releaseSingle.classList.add('hidden');
          releaseMulti.classList.remove('hidden');
          patchRowLabel.setAttribute('for', 'release-select');
          patchHint.textContent = releaseHintText;
        }
      }
      updatePatchButton();
    }

    async function handleRomFile(file) {
      clearBanner();
      const buf = new Uint8Array(await file.arrayBuffer());
      romBytes = buf;
      romInfo = detectMkscRom(buf);

      romFilename.textContent = file.name;
      romFilename.classList.remove('placeholder');
      romCrcEl.textContent = hex32(romInfo.crc).toUpperCase();
      romSha1El.textContent = 'Calculating\u2026';

      const mb = (buf.length / (1024 * 1024)).toFixed(2);
      romDrop.classList.remove('valid', 'warn');
      if (romInfo.valid) {
        romDrop.classList.add('valid');
        const regionLabel = romInfo.region === 'US' ? 'USA' : 'Europe';
        romVerifyEl.innerHTML =
          `<span class="verify-ok">&#10003; Mario Kart: Super Circuit (${regionLabel} &middot; ${escapeHtml(romInfo.gameCode)}, ${mb} MiB)</span>`;
      } else {
        romDrop.classList.add('warn');
        romVerifyEl.innerHTML =
          `<span class="verify-warn">&#9888; Unrecognized ROM (${mb} MiB) &mdash; expected clean USA or Europe 4 MiB ROM.</span>`;
      }

      updatePatchButton();

      const sha1 = await computeSha1Hex(buf);
      if (romBytes === buf) {
        romSha1El.textContent = sha1 || 'Unavailable';
      }
    }

    async function handlePatchFile(file) {
      clearBanner();
      const buf = new Uint8Array(await file.arrayBuffer());
      const isBps =
        buf.length >= 4 &&
        buf[0] === 0x42 &&
        buf[1] === 0x50 &&
        buf[2] === 0x53 &&
        buf[3] === 0x31;
      const isIps =
        buf.length >= 5 &&
        buf[0] === 0x50 &&
        buf[1] === 0x41 &&
        buf[2] === 0x54 &&
        buf[3] === 0x43 &&
        buf[4] === 0x48;

      patchMode = 'local';
      patchFilename.textContent = file.name;
      patchFilename.classList.remove('placeholder');
      patchDrop.classList.remove('valid', 'warn');

      if (isBps || isIps) {
        localPatchBytes = buf;
        localPatchName = file.name;
        patchDrop.classList.add('valid');
      } else {
        localPatchBytes = null;
        localPatchName = '';
        patchDrop.classList.add('warn');
        setBanner('err', `<strong>${escapeHtml(file.name)}</strong> is not a valid BPS1 or IPS patch file.`);
      }
      renderPatchControls();
    }

    async function fetchLatestRelease() {
      releaseBadge.textContent = 'Checking release\u2026';
      releaseSelect.innerHTML = '<option value="">Loading latest release\u2026</option>';
      releaseAssets = [];
      latestRelease = null;
      selectedReleaseIdx = -1;
      releaseHintText = 'Fetching latest patch from GitHub Releases\u2026';
      if (patchMode === 'release') {
        patchHint.textContent = releaseHintText;
      }

      try {
        const res = await fetch(GITHUB_RELEASES_API, {
          headers: { Accept: 'application/vnd.github+json' },
        });
        if (!res.ok) {
          throw new Error(`HTTP ${res.status}`);
        }
        const rel = await res.json();
        latestRelease = rel;
        const assets = (rel.assets || []).filter((a) => /\.(bps|ips)$/i.test(a.name));
        releaseAssets = assets;

        const tag = rel.tag_name || 'latest';
        const title = rel.name || tag;
        const relUrl = rel.html_url || 'https://github.com/SMarioMan/mksc/releases';
        releaseBadge.textContent = `Latest: ${tag}`;

        if (assets.length === 0) {
          releaseSelect.innerHTML = '<option value="">No .bps / .ips patch in latest release</option>';
          releaseHintText = 'No patch asset found in latest release — use a local file instead.';
          releaseInfo.innerHTML = `<a href="${escapeHtml(relUrl)}" target="_blank" rel="noopener">${escapeHtml(title)}</a> (no patch assets)`;
        } else {
          selectedReleaseIdx = selectDefaultReleaseAsset(assets);
          releaseSelect.innerHTML = assets
            .map((a, idx) => {
              const sel = idx === selectedReleaseIdx ? ' selected' : '';
              return `<option value="${idx}"${sel}>${escapeHtml(a.name)} (${formatSize(a.size)})</option>`;
            })
            .join('');
          releaseHintText =
            assets.length === 1
              ? 'Latest release patch preselected automatically.'
              : `${assets.length} patches in latest release — default preselected.`;
          releaseInfo.innerHTML =
            `<a href="${escapeHtml(relUrl)}" target="_blank" rel="noopener">${escapeHtml(title)} (${escapeHtml(tag)})</a>`;
        }
      } catch (err) {
        releaseBadge.textContent = 'Offline / Local';
        releaseSelect.innerHTML = '<option value="">Unable to reach GitHub Releases</option>';
        releaseHintText = `Could not reach GitHub (${err.message}) — switch to a local .bps/.ips file.`;
        releaseInfo.innerHTML =
          `Unavailable (${escapeHtml(err.message)}) &mdash; <a href="https://github.com/SMarioMan/mksc/releases" target="_blank" rel="noopener">download from Releases</a>`;
      }

      renderPatchControls();
    }

    function wirePickerDrop(zone, input, onFile) {
      zone.addEventListener('dragover', (e) => {
        e.preventDefault();
        zone.classList.add('dragover');
      });
      zone.addEventListener('dragleave', () => zone.classList.remove('dragover'));
      zone.addEventListener('drop', (e) => {
        e.preventDefault();
        e.stopPropagation();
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

    wirePickerDrop(romDrop, romInput, handleRomFile);
    wirePickerDrop(patchDrop, patchInput, handlePatchFile);

    // Whole-cabinet drag & drop routes .gba/.bin -> ROM and .bps/.ips -> local patch
    cabinet.addEventListener('dragover', (e) => {
      e.preventDefault();
      cabinet.classList.add('dragover');
    });
    cabinet.addEventListener('dragleave', (e) => {
      if (!cabinet.contains(e.relatedTarget)) {
        cabinet.classList.remove('dragover');
      }
    });
    cabinet.addEventListener('drop', (e) => {
      e.preventDefault();
      cabinet.classList.remove('dragover');
      const files = Array.from(e.dataTransfer.files || []);
      for (const file of files) {
        if (/\.(bps|ips)$/i.test(file.name)) {
          handlePatchFile(file);
        } else {
          handleRomFile(file);
        }
      }
    });

    toggleSourceBtn.addEventListener('click', () => {
      patchMode = patchMode === 'release' ? 'local' : 'release';
      clearBanner();
      renderPatchControls();
    });

    refreshBtn.addEventListener('click', fetchLatestRelease);

    releaseSelect.addEventListener('change', () => {
      selectedReleaseIdx = releaseSelect.value === '' ? -1 : Number(releaseSelect.value);
      clearBanner();
      updatePatchButton();
    });

    patchBtn.addEventListener('click', async () => {
      if (!romBytes) return;
      patchBtn.disabled = true;
      setBanner('info', 'Applying patch in browser memory\u2026');

      try {
        let patchData = localPatchBytes;
        let outName = 'mksc-definitive.gba';

        if (patchMode === 'release') {
          const asset = releaseAssets[selectedReleaseIdx];
          if (!asset) throw new Error('No release patch selected.');
          setBanner('info', `Downloading <strong>${escapeHtml(asset.name)}</strong>\u2026`);
          patchData = await downloadReleaseAsset(asset);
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
        setBanner(
          'ok',
          `<strong>Patched!</strong> Downloaded <strong>${escapeHtml(outName)}</strong> ` +
            `(${result.format}, <span class="mono">${outMb} MiB</span>, CRC32 ` +
            `<span class="mono">${hex32(result.crc).toUpperCase()}</span>).`
        );
      } catch (err) {
        setBanner('err', `<strong>Patch failed:</strong> ${escapeHtml(err.message)}`);
      } finally {
        updatePatchButton();
      }
    });

    fetchLatestRelease();
  });
}
