/**
 * tests/static-audit.test.mjs — node:test form of tools/static-audit.mjs so the
 * source-level zero-readback guarantee is part of `node --test`.
 */

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');

const FORBIDDEN = [
  { name: 'getImageData', pattern: /\.getImageData\s*\(/g },
  { name: 'readPixels', pattern: /\.readPixels\s*\(/g },
  { name: 'toDataURL', pattern: /\.toDataURL\s*\(/g },
  { name: 'toBlob', pattern: /\.toBlob\s*\(/g },
];

test('synthesis modules contain no canvas->CPU pixel readback calls', async () => {
  for (const rel of ['src/compositor.js', 'src/app.js']) {
    const source = await readFile(join(root, rel), 'utf8');
    for (const rule of FORBIDDEN) {
      const hits = source.match(rule.pattern);
      assert.equal(hits, null, `${rel} must not call ${rule.name} (found ${hits?.length ?? 0})`);
    }
  }
});

test('downstream sampler is the isolated read party and does call getImageData', async () => {
  const source = await readFile(join(root, 'src/downstream-sampler.js'), 'utf8');
  assert.match(source, /\.getImageData\s*\(/);
  assert.match(source, /verifyCrop/);
});

test('compositor uses destination-in alpha masking and immutable base canvas', async () => {
  const source = await readFile(join(root, 'src/compositor.js'), 'utf8');
  assert.match(source, /destination-in/);
  assert.match(source, /backgroundCanvas/);
  assert.match(source, /putImageData/);
});
