/**
 * tests/model.test.mjs — dependency-free Node tests for the DOM-free spec
 * model and mask byte authoring. Run: `node --test tests/model.test.mjs`.
 */

import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  createScene,
  createSampleScene,
  backgroundColorAt,
  stampAlphaAt,
  expectedCropPixel,
  expectedPixelAt,
  expectedOriginalPixel,
  rectContains,
  dragPositions,
  SAMPLE_ALPHA_BYTE,
} from '../src/model.js';
import { buildRectMaskData } from '../src/mask.js';

test('public sample fixture is exactly 37x17 with inset-2 ends and alpha 128', () => {
  const s = createSampleScene();
  assert.equal(s.width, 37);
  assert.equal(s.height, 17);
  assert.equal(s.splitX, 18);
  assert.equal(s.endInset, 2);
  assert.deepEqual(s.stamp, { x: 2, y: 0, w: 33, h: 17, alphaByte: 128 });
  assert.equal(SAMPLE_ALPHA_BYTE, 128);
});

test('sample observable result: both ends are RGBA zero', () => {
  const s = createSampleScene();
  const endColumns = [0, 1, 35, 36];
  for (const x of endColumns) {
    for (let y = 0; y < 17; y += 1) {
      assert.deepEqual(expectedPixelAt(s, x, y), [0, 0, 0, 0], `end pixel (${x},${y})`);
    }
  }
});

test('sample observable result: interior keeps original red/blue with alpha within 1 of 128', () => {
  const s = createSampleScene();
  for (let y = 0; y < 17; y += 1) {
    for (let x = 2; x <= 34; x += 1) {
      const px = expectedPixelAt(s, x, y);
      if (x < 18) {
        assert.deepEqual([px[0], px[1], px[2]], [255, 0, 0], `red preserved at (${x},${y})`);
      } else {
        assert.deepEqual([px[0], px[1], px[2]], [0, 0, 255], `blue preserved at (${x},${y})`);
      }
      assert.ok(Math.abs(px[3] - 128) <= 1, `alpha ${px[3]} at (${x},${y})`);
      assert.equal(px[3], 128, 'spec model targets byte 128 exactly');
    }
  }
});

test('hard split colours are pure red left / pure blue right and opaque', () => {
  const s = createScene(37, 17);
  assert.deepEqual(backgroundColorAt(0, 0, s), [255, 0, 0, 255]);
  assert.deepEqual(backgroundColorAt(17, 9, s), [255, 0, 0, 255]);
  assert.deepEqual(backgroundColorAt(18, 9, s), [0, 0, 255, 255]);
  assert.deepEqual(backgroundColorAt(36, 16, s), [0, 0, 255, 255]);
});

test('fully transparent stamp clears every channel even over opaque colour', () => {
  assert.deepEqual(expectedCropPixel([255, 0, 0, 255], 0), [0, 0, 0, 0]);
  assert.deepEqual(expectedCropPixel([0, 0, 255, 255], 0), [0, 0, 0, 0]);
});

test('opaque stamp alpha 255 returns the pristine background unchanged', () => {
  assert.deepEqual(expectedCropPixel([255, 0, 0, 255], 255), [255, 0, 0, 255]);
  assert.deepEqual(expectedCropPixel([0, 0, 255, 255], 255), [0, 0, 255, 255]);
});

test('crop alpha scales background alpha and never tint RGB', () => {
  assert.deepEqual(expectedCropPixel([255, 0, 0, 255], 64), [255, 0, 0, 64]);
  assert.deepEqual(expectedCropPixel([0, 0, 255, 255], 1), [0, 0, 255, 1]);
  // Semi-transparent black stamp must NOT blend black into the base colour.
  const half = expectedCropPixel([255, 0, 0, 255], 128);
  assert.equal(half[0], 255, 'red channel stays 255 (not ~128 black blend)');
  assert.deepEqual(half, [255, 0, 0, 128]);
});

test('rect containment handles negative and off-frame positions', () => {
  const r = { x: -6, y: 0, w: 10, h: 17, alphaByte: 128 };
  assert.equal(rectContains(r, -6, 0), true);
  assert.equal(rectContains(r, 3, 16), true);
  assert.equal(rectContains(r, 4, 0), false); // exclusive right edge
  assert.equal(rectContains(r, -7, 0), false);
  assert.equal(stampAlphaAt({ stamp: r }, 0, 0), 128);
  assert.equal(stampAlphaAt({ stamp: r }, 4, 0), 0);
});

test('stampAlphaAt returns alphaByte inside rect and 0 outside', () => {
  const s = createScene(37, 17, { stampX: -6, stampW: 10, alphaByte: 64 });
  assert.equal(stampAlphaAt(s, 0, 0), 64);
  assert.equal(stampAlphaAt(s, 3, 16), 64);
  assert.equal(stampAlphaAt(s, 4, 0), 0);
  assert.equal(stampAlphaAt(s, 36, 16), 0);
});

test('expectedOriginalPixel is the recoverable untouched base', () => {
  const s = createSampleScene();
  assert.deepEqual(expectedOriginalPixel(s, 5, 5), [255, 0, 0, 255]);
  assert.deepEqual(expectedOriginalPixel(s, 30, 5), [0, 0, 255, 255]);
});

test('createScene accepts larger frames and keeps the same code-path rules', () => {
  for (const [w, h] of [[37, 17], [38, 17], [37, 18], [64, 32], [128, 64], [256, 128], [1920, 882]]) {
    const s = createScene(w, h, { endInset: 2 });
    assert.equal(s.width, w);
    assert.equal(s.height, h);
    assert.equal(s.stamp.x, 2);
    assert.equal(s.stamp.w, w - 4);
    assert.equal(s.stamp.h, h);
    assert.equal(s.stamp.alphaByte, 128);
    // Every pixel has a defined expectation and invariant.
    for (let y = 0; y < h; y += 1) {
      for (let x = 0; x < w; x += 1) {
        const px = expectedPixelAt(s, x, y);
        assert.equal(px.length, 4);
        assert.ok(px[3] >= 0 && px[3] <= 255);
        if (x < 2 || x >= w - 2) assert.deepEqual(px, [0, 0, 0, 0]);
      }
    }
  }
});

test('invalid scene dimensions throw', () => {
  assert.throws(() => createScene(0, 17), /positive/);
  assert.throws(() => createScene(37, NaN), /integer/);
});

test('buildRectMaskData authors exact black-alpha bytes', () => {
  const mask = buildRectMaskData(4, 2, 128);
  assert.equal(mask.width, 4);
  assert.equal(mask.height, 2);
  assert.equal(mask.data.length, 4 * 2 * 4);
  for (let p = 0; p < 8; p += 1) {
    const o = p * 4;
    assert.deepEqual([mask.data[o], mask.data[o + 1], mask.data[o + 2], mask.data[o + 3]], [0, 0, 0, 128]);
  }
  const zero = buildRectMaskData(2, 2, 0);
  assert.ok(zero.data.every((v) => v === 0));
});

test('dragPositions is a deterministic non-empty sequence incl. off-frame spots', () => {
  const positions = dragPositions();
  assert.ok(positions.length >= 6);
  assert.ok(positions.some((p) => p.x < 0));
  assert.ok(positions.some((p) => p.x > 100));
  for (const p of positions) assert.ok(Number.isInteger(p.x) && Number.isInteger(p.y));
});
