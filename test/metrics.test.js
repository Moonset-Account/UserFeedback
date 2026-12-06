import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  measureText,
  normalizeMetrics,
  metricsFingerprint,
  stableStringify,
} from '../src/metrics.js';

const metrics = {
  charWidths: { a: 100, v: 100, f: 300, i: 200, l: 200, ' ': 250 },
  kerning: { av: -40, 'f|i': -20 },
  ligatures: [
    { id: 'fi', pattern: 'fi', width: 420, priority: 5 },
    { id: 'ffi', pattern: 'ffi', width: 700, priority: 10 },
    { id: 'ff', pattern: 'ff', width: 620, priority: 1 },
  ],
};

test('char widths are summed as base advance', () => {
  const r = measureText('av', { charWidths: { a: 100, v: 100 } });
  assert.equal(r.baseWidth, 200);
  assert.equal(r.width, 200);
  assert.equal(r.chars.map((c) => c.width), [100, 100]);
});

test('adjacent kerning adjustments are applied to matching pairs', () => {
  const r = measureText('av', metrics);
  assert.equal(r.kerningTotal, -40);
  assert.equal(r.width, 160); // 100 + 100 - 40
  assert.equal(r.kernings.length, 1);
  assert.deepEqual(
    { at: r.kernings[0].at, pair: r.kernings[0].pair, amount: r.kernings[0].amount },
    { at: 0, pair: 'av', amount: -40 },
  );
});

test('kerning accepts array entries with pair/amount', () => {
  const r = measureText('av', {
    charWidths: { a: 100, v: 100 },
    kerning: [{ pair: 'a|v', amount: -10 }],
  });
  assert.equal(r.width, 190);
});

test('a ligature contributes its own width minus constituent base widths', () => {
  const r = measureText('fi', metrics);
  // base 300 + 200 = 500; kerning fi = -20; ligature fi: 420 - 500 = -80
  assert.equal(r.baseWidth, 500);
  assert.equal(r.kerningTotal, -20);
  assert.equal(r.ligatureAdjustmentTotal, -80);
  assert.equal(r.width, 400);
  assert.equal(r.ligatures.length, 1);
  assert.deepEqual(
    {
      ruleId: r.ligatures[0].ruleId,
      pattern: r.ligatures[0].pattern,
      at: r.ligatures[0].at,
      length: r.ligatures[0].length,
      width: r.ligatures[0].width,
      baseWidth: r.ligatures[0].baseWidth,
      adjustment: r.ligatures[0].adjustment,
    },
    {
      ruleId: 'fi',
      pattern: 'fi',
      at: 0,
      length: 2,
      width: 420,
      baseWidth: 500,
      adjustment: -80,
    },
  );
});

test('higher-priority ligature wins at the same scan position', () => {
  const r = measureText('ffi', metrics);
  // At position 0 the priority-10 rule "ffi" beats "ff" and "fi".
  assert.equal(r.ligatures.length, 1);
  assert.equal(r.ligatures[0].ruleId, 'ffi');
  assert.equal(r.ligatures[0].adjustment, -100); // 700 - (300+300+200)
  // Kerning between the second f and i still applies under the additive model.
  assert.equal(r.kerningTotal, -20);
  assert.equal(r.width, 680); // 800 - 20 - 100
});

test('lower-priority overlapping matches are still found after a consumed run', () => {
  // "fffi": "ff" matches at 0 (no "ffi" because third char is f), then "fi" at 2.
  const r = measureText('fffi', metrics);
  assert.deepEqual(r.ligatures.map((l) => [l.ruleId, l.at]), [
    ['ff', 0],
    ['fi', 2],
  ]);
  // base 1100; kerning fi at 1..2 = -20; ff adjustment +20 (620-600); fi -80
  assert.equal(r.width, 1020);
});

test('priority ties prefer the longer pattern, then declaration order', () => {
  const tied = {
    charWidths: { a: 100, b: 100, c: 100 },
    ligatures: [
      { id: 'ab-first', pattern: 'ab', width: 150, priority: 0 },
      { id: 'abc-long', pattern: 'abc', width: 250, priority: 0 },
    ],
  };
  const r = measureText('abc', tied);
  assert.equal(r.ligatures.length, 1);
  assert.equal(r.ligatures[0].ruleId, 'abc-long');

  const sameLength = {
    charWidths: { a: 100, b: 100, c: 100 },
    ligatures: [
      { id: 'ab-declared-first', pattern: 'ab', width: 150, priority: 0 },
      { id: 'ac-declared-second', pattern: 'ac', width: 150, priority: 0 },
    ],
  };
  const r2 = measureText('ab', sameLength);
  assert.equal(r2.ligatures[0].ruleId, 'ab-declared-first');
});

test('missing characters use defaultCharWidth or throw in strict mode', () => {
  const r = measureText('z', { charWidths: { a: 1 }, defaultCharWidth: 50 });
  assert.equal(r.width, 50);
  const strict = normalizeMetrics({ charWidths: { a: 1 }, missingCharPolicy: 'throw' });
  assert.throws(() => measureText('z', strict), /no width for character/);
});

test('metric fingerprint is deterministic and changes with the table', () => {
  const fp1 = metricsFingerprint(metrics);
  const fp2 = metricsFingerprint(JSON.parse(JSON.stringify(metrics)));
  assert.match(fp1, /^[0-9a-f]{64}$/);
  assert.equal(fp1, fp2);
  const changed = { ...metrics, charWidths: { ...metrics.charWidths, f: 310 } };
  assert.notEqual(metricsFingerprint(changed), fp1);
});

test('stableStringify sorts object keys', () => {
  assert.equal(stableStringify({ b: 1, a: [2, 3] }), '{"a":[2,3],"b":1}');
});
