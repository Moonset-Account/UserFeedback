/**
 * Ensures the generated fixtures exist and match the byte contract before a
 * test runs. Importing the builder keeps tests self-contained without requiring
 * a separate `npm run assets` step, and the write-then-rename inside the
 * builder makes it safe for concurrent test workers.
 */
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { buildAssets } from '../scripts/build-assets.mjs';
import { MANIFEST_BYTES, COVER_BYTES, FIXED_BYTES } from '../lib/contract.mjs';

export const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

function sizesMatch(buffers) {
  return Object.entries(FIXED_BYTES).every(([pathname, expected]) => {
    const relative = pathname.replace(/^\//, '');
    return buffers[relative]?.length === expected;
  });
}

let ready;

export function ensureAssets() {
  ready ??= (async () => {
    const targets = {
      '/data/en.json': path.join(ROOT, 'public/data/en.json'),
      '/data/fr.json': path.join(ROOT, 'public/data/fr.json'),
      '/assets/cover.bin': path.join(ROOT, 'public/assets/cover.bin'),
    };
    const read = async (file) => {
      try {
        return await readFile(file);
      } catch {
        return null;
      }
    };
    const current = {};
    for (const [key, file] of Object.entries(targets)) current[key.replace(/^\//, '')] = await read(file);
    if (!sizesMatch(current)) await buildAssets({ root: ROOT });

    const after = {};
    for (const [key, file] of Object.entries(targets)) after[key.replace(/^\//, '')] = await read(file);
    if (!sizesMatch(after)) {
      throw new Error('generated assets do not satisfy the byte contract');
    }
    const en = after['data/en.json']?.length;
    const fr = after['data/fr.json']?.length;
    const cover = after['assets/cover.bin']?.length;
    if (en !== MANIFEST_BYTES || fr !== MANIFEST_BYTES || cover !== COVER_BYTES) {
      throw new Error(`asset sizes are wrong: en=${en} fr=${fr} cover=${cover}`);
    }
  })();
  return ready;
}
