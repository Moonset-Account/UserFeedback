import { test } from 'node:test';
import assert from 'node:assert/strict';

import { layoutLines, lineEndIndices, composeLine, normalizeBody } from '../src/layout.js';
import { verifyLineReceipt } from '../src/credentials.js';

const uniform = {
  charWidths: { a: 100, b: 100, c: 100, d: 100, ' ': 100 },
};

test('greedy whole-word wrap packs while the shaped line fits', () => {
  const lines = layoutLines(['a', 'b', 'c', 'd'], null, uniform, { lineWidth: 300 });
  assert.equal(lines.length, 2);
  assert.deepEqual(
    lines.map((l) => l.tokenIndices),
    [
      [0, 1],
      [2, 3],
    ],
  );
  assert.deepEqual(lineEndIndices(lines), [1, 3]);
  assert.equal(lines[0].rendered, 'a b');
  assert.equal(lines[0].width, 300); // a + space + b
  assert.equal(lines[1].width, 300);
  assert.ok(lines.every((l) => l.fits));
});

test('width comparison is inclusive at the measure boundary', () => {
  const atLimit = layoutLines(['a', 'b'], null, uniform, { lineWidth: 300 });
  assert.equal(atLimit.length, 1);
  assert.equal(atLimit[0].slack, 0);

  const oneUnitLess = layoutLines(['a', 'b', 'c', 'd'], null, uniform, { lineWidth: 299 });
  assert.deepEqual(
    oneUnitLess.map((l) => l.tokenIndices),
    [[0], [1], [2], [3]],
  );
});

test('an over-wide single token overflows by default and is flagged', () => {
  const lines = layoutLines(['aaaa'], null, { charWidths: { a: 100 } }, { lineWidth: 200 });
  assert.equal(lines.length, 1);
  assert.equal(lines[0].width, 400);
  assert.equal(lines[0].fits, false);
  assert.ok(lines[0].slack < 0);
});

test('longWordPolicy throw rejects over-wide tokens', () => {
  assert.throws(
    () => layoutLines(['aaaa'], null, { charWidths: { a: 100 } }, {
      lineWidth: 200,
      longWordPolicy: 'throw',
    }),
    /exceeds lineWidth/,
  );
});

test('missing lineWidth is a validation error', () => {
  assert.throws(() => layoutLines(['a'], null, uniform, {}), /lineWidth/);
});

test('explicit empty glue composes adjacent tokens directly', () => {
  const tokens = normalizeBody([{ text: 'af', sep: '' }, { text: 'fc' }]);
  const composed = composeLine(tokens, [0, 1]);
  assert.equal(composed.text, 'affc');
  assert.deepEqual(
    composed.owners.map((o) => [o.tokenIndex, o.part]),
    [
      [0, 'word'],
      [0, 'word'],
      [1, 'word'],
      [1, 'word'],
    ],
  );
});

test('line receipts carry verifiable credentials', () => {
  const lines = layoutLines(['a', 'b', 'c'], null, uniform, { lineWidth: 300 });
  // Line 0 is "a b" (300); adding c would make "a b c" = 500.
  const check = verifyLineReceipt(lines[0], uniform);
  assert.equal(check.ok, true);
  assert.equal(check.widthOk, true);
  assert.equal(check.digestOk, true);
  assert.equal(check.fingerprintOk, true);

  const tampered = { ...lines[0], width: 999 };
  const bad = verifyLineReceipt(tampered, uniform);
  assert.equal(bad.ok, false);
  assert.equal(bad.widthOk, false);

  const digestTampered = {
    ...lines[0],
    credential: { ...lines[0].credential, digest: '0'.repeat(64) },
  };
  assert.equal(verifyLineReceipt(digestTampered, uniform).digestOk, false);
});

test('breakBetween predicate can force a boundary', () => {
  const lines = layoutLines(['a', 'b', 'c'], null, uniform, {
    lineWidth: 1000,
    breakBetween: (prev, next) => !(prev.text === 'a' && next.text === 'b'),
  });
  assert.deepEqual(
    lines.map((l) => l.tokenIndices),
    [
      [0],
      [1, 2],
    ],
  );
});
