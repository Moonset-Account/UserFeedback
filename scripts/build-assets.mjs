#!/usr/bin/env node
/**
 * Deterministically build the synthetic public assets for the offline proof pack.
 *
 * Outputs
 *  - public/assets/cover.bin     exactly 4096 bytes, valid PNG, shared en+fr
 *  - public/data/en.json         exactly 512 bytes
 *  - public/data/fr.json         exactly 512 bytes
 *  - fixtures/internal-staff/*   NEVER served; same cover filename, different bytes
 *
 * Zero dependencies; only node: builtins. Run: node scripts/build-assets.mjs
 */
import { mkdir, rename, writeFile } from 'node:fs/promises';
import path from 'node:path';
import zlib from 'node:zlib';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';

import {
  MANIFEST_BYTES,
  COVER_BYTES,
  COVER_PATH,
  DOWNLOAD_NAMES,
  FORBIDDEN_MARKERS,
  FORBIDDEN_NAMESPACES,
  assertMarkerFree,
  findForbidden,
} from '../lib/contract.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const COVER_WIDTH = 64;
const COVER_HEIGHT = 64;

// ---------------------------------------------------------------------------
// Minimal, spec-correct PNG writer (truecolour, filter 0, single IDAT).
// Deterministic pixels + a tEXt chunk that pads to exactly COVER_BYTES.
// ---------------------------------------------------------------------------
const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n += 1) {
    let c = n;
    for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    table[n] = c >>> 0;
  }
  return table;
})();

function crc32(buffer) {
  let c = 0xffffffff;
  for (const byte of buffer) c = CRC_TABLE[(c ^ byte) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

function pngChunk(type, data) {
  const length = Buffer.alloc(4);
  length.writeUInt32BE(data.length, 0);
  const typeBytes = Buffer.from(type, 'latin1');
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(Buffer.concat([typeBytes, data])), 0);
  return Buffer.concat([length, typeBytes, data, crc]);
}

function pixel(x, y) {
  const w = COVER_WIDTH;
  const h = COVER_HEIGHT;
  const t = x / (w - 1) * 0.6 + y / (h - 1) * 0.4;
  let r = Math.round(12 + (226 - 12) * t);
  let g = Math.round(52 + (186 - 52) * t);
  let b = Math.round(68 + (152 - 68) * t);

  const border = 2;
  if (x < border || y < border || x >= w - border || y >= h - border) {
    return [245, 240, 228];
  }
  const cx = (w - 1) / 2;
  const cy = (h - 1) / 2;
  const d = Math.abs(x - cx) + Math.abs(y - cy);
  if (d <= 6) return [245, 240, 228];
  if (d <= 13) {
    r = 16;
    g = 96;
    b = 112;
  }
  return [r, g, b];
}

function buildCoverPng() {
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(COVER_WIDTH, 0);
  ihdr.writeUInt32BE(COVER_HEIGHT, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 2; // truecolour RGB
  ihdr[10] = 0;
  ihdr[11] = 0;
  ihdr[12] = 0;

  const stride = 1 + COVER_WIDTH * 3;
  const raw = Buffer.alloc(stride * COVER_HEIGHT);
  for (let y = 0; y < COVER_HEIGHT; y += 1) {
    const row = y * stride;
    raw[row] = 0; // filter none
    for (let x = 0; x < COVER_WIDTH; x += 1) {
      const [r, g, b] = pixel(x, y);
      const offset = row + 1 + x * 3;
      raw[offset] = r;
      raw[offset + 1] = g;
      raw[offset + 2] = b;
    }
  }

  const signature = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
  const head = Buffer.concat([signature, pngChunk('IHDR', ihdr)]);
  const tail = Buffer.concat([
    pngChunk('IDAT', zlib.deflateSync(raw, { level: 9 })),
    pngChunk('IEND', Buffer.alloc(0)),
  ]);

  const keyword = Buffer.from('Comment', 'latin1');
  const prefix = 'Synthetic shared public cover (en + fr). ';
  const overhead = 4 + 4 + keyword.length + 1 + 4;
  const textBudget = COVER_BYTES - head.length - tail.length - overhead;
  if (textBudget < prefix.length) {
    throw new Error(`cover target too small: text budget ${textBudget}`);
  }
  const text = prefix + '0'.repeat(textBudget - prefix.length);
  const textChunk = pngChunk('tEXt', Buffer.concat([keyword, Buffer.from([0]), Buffer.from(text, 'latin1')]));

  const png = Buffer.concat([head, textChunk, tail]);
  if (png.length !== COVER_BYTES) {
    throw new Error(`cover size mismatch: ${png.length} !== ${COVER_BYTES}`);
  }
  return png;
}

// ---------------------------------------------------------------------------
// Manifests: deterministic key order, padded with zeros to exactly 512 bytes.
// ---------------------------------------------------------------------------
function buildManifest({ locale, title, coverHash }) {
  const manifest = {
    schema: 'proof-pack/1',
    locale,
    title,
    cover: {
      path: COVER_PATH,
      type: 'image/png',
      bytes: COVER_BYTES,
      width: COVER_WIDTH,
      height: COVER_HEIGHT,
      sha256: coverHash,
    },
    approvedPages: [
      { id: 'cover', kind: 'cover' },
      { id: 'colophon', kind: 'public' },
    ],
    download: { filename: DOWNLOAD_NAMES[locale] },
    _padding: '',
  };

  let padding = '';
  for (;;) {
    manifest._padding = padding;
    const text = JSON.stringify(manifest);
    const size = Buffer.byteLength(text, 'utf8');
    if (size === MANIFEST_BYTES) return text;
    if (size > MANIFEST_BYTES) {
      throw new Error(`manifest overflow for ${locale}: ${size} > ${MANIFEST_BYTES}`);
    }
    padding += '0'.repeat(MANIFEST_BYTES - size);
  }
}

function assertPublicClean(label, text) {
  assertMarkerFree(label, text);
  const namespaceHits = FORBIDDEN_NAMESPACES.filter((token) => text.includes(token));
  if (namespaceHits.length !== 0) {
    throw new Error(`${label} leaks internal namespace token(s): ${namespaceHits.join(', ')}`);
  }
}

export async function buildAssets({ root = ROOT } = {}) {
  const publicDir = path.join(root, 'public');
  const fixtureDir = path.join(root, 'fixtures', 'internal-staff');

  const cover = buildCoverPng();
  const coverHash = crypto.createHash('sha256').update(cover).digest('hex');

  const manifests = {
    en: buildManifest({
      locale: 'en',
      title: 'Offline Proof Pack — English',
      coverHash,
    }),
    fr: buildManifest({
      locale: 'fr',
      title: 'Pack de preuve hors ligne — Français',
      coverHash,
    }),
  };

  for (const [locale, text] of Object.entries(manifests)) {
    if (Buffer.byteLength(text, 'utf8') !== MANIFEST_BYTES) {
      throw new Error(`${locale} manifest is not ${MANIFEST_BYTES} bytes`);
    }
    assertPublicClean(`${locale} manifest`, text);
  }
  assertPublicClean('cover', cover.toString('latin1'));

  // Synthetic internal fixture: same cover *filename*, different bytes, and a
  // marker that must never appear in any public response.
  const internalCover = Buffer.alloc(256, 0xaa);
  Buffer.from('INTERNAL-STAFF-ONLY\nstaff-only cover, never publish\n', 'latin1').copy(internalCover, 0);
  const internalPage = [
    '<!doctype html>',
    '<html lang="xx-staff">',
    '<head><meta charset="utf-8"><title>INTERNAL-STAFF-ONLY</title></head>',
    '<body>',
    '<p data-staff-only="true">staff-inner-page: never published.</p>',
    '</body>',
    '</html>',
    '',
  ].join('\n');
  const internalManifest = JSON.stringify({
    schema: 'proof-pack/1',
    locale: 'staff',
    cover: { path: '/staff/cover.bin' },
    marker: 'INTERNAL-STAFF-ONLY',
  }, null, 2);

  // The fixture must actually carry the markers, otherwise the tests would be
  // vacuous. Assert that here.
  for (const [name, payload] of Object.entries({
    'internal cover': internalCover.toString('latin1'),
    'internal page': internalPage,
    'internal manifest': internalManifest,
  })) {
    if (findForbidden(payload).length === 0) {
      throw new Error(`${name} is missing all forbidden markers`);
    }
  }

  await mkdir(path.join(publicDir, 'data'), { recursive: true });
  await mkdir(path.join(publicDir, 'assets'), { recursive: true });
  await mkdir(fixtureDir, { recursive: true });

  // Write-then-rename keeps the on-disk contract atomic for concurrent test
  // workers and for a dev server that may be serving at the same time.
  const write = async (target, payload) => {
    const temp = `${target}.tmp-${process.pid}-${crypto.randomUUID()}`;
    await writeFile(temp, payload);
    await rename(temp, target);
  };

  await write(path.join(publicDir, 'assets', 'cover.bin'), cover);
  await write(path.join(publicDir, 'data', 'en.json'), Buffer.from(manifests.en, 'utf8'));
  await write(path.join(publicDir, 'data', 'fr.json'), Buffer.from(manifests.fr, 'utf8'));
  await write(path.join(fixtureDir, 'cover.bin'), internalCover);
  await write(path.join(fixtureDir, 'page.html'), Buffer.from(internalPage, 'utf8'));
  await write(path.join(fixtureDir, 'staff.json'), Buffer.from(internalManifest, 'utf8'));

  return {
    coverBytes: cover.length,
    manifestBytes: {
      en: Buffer.byteLength(manifests.en, 'utf8'),
      fr: Buffer.byteLength(manifests.fr, 'utf8'),
    },
    coverSha256: coverHash,
  };
}

const isMain = process.argv[1] &&
  path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);

if (isMain) {
  const result = await buildAssets();
  console.log('built public assets:', JSON.stringify(result, null, 2));
}
