// tests/json-check.mjs — 用已放行的 node --test 通道核验合成数据文件本身。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');

test('samples.json 是合法 JSON 且形状符合契约', () => {
  const doc = JSON.parse(readFileSync(join(root, 'data', 'samples.json'), 'utf8'));
  assert.ok(Array.isArray(doc.drafts));
  assert.equal(doc.drafts.length, 4);
  for (const d of doc.drafts) {
    assert.equal(typeof d.id, 'string');
    assert.ok(Array.isArray(d.hex) || typeof d.text === 'string');
    for (const m of d.markers || []) {
      assert.equal(typeof m.id, 'string');
      assert.ok(Number.isInteger(m.offset));
    }
  }
});

test('A-001 字节布局独立复核：9 字节，# 在偏移 8', () => {
  const doc = JSON.parse(readFileSync(join(root, 'data', 'samples.json'), 'utf8'));
  const a = doc.drafts.find((d) => d.id === 'A-001');
  assert.deepEqual(a.hex, [65, 240, 159, 153, 130, 101, 204, 129, 35]);
  assert.equal(a.hex.length, 9);
  assert.equal(a.hex[8], 35); // '#'
  const hashMarker = a.markers.find((m) => m.id === 'M-A-HASH');
  assert.equal(hashMarker.offset, 8);
});
