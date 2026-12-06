import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  layoutLines,
  verifyLineReceipt,
  buildManifest,
  stableStringify,
} from '../src/index.js';

// A line containing an internal kerning pair AND an internal ligature, plus a
// normal inter-word space, so every reconciliation term is exercised.
const metrics = {
  charWidths: { f: 300, i: 200, a: 100, ' ': 100 },
  kerning: [{ pair: 'fi', amount: -25 }],
  ligatures: [{ id: 'fi', pattern: 'fi', width: 430, priority: 1 }],
};

test('receipt reconciliation decomposes width exactly', () => {
  const lines = layoutLines([{ text: 'fi' }, { text: 'a' }], null, metrics, {
    lineWidth: 1000,
  });
  assert.equal(lines.length, 1);
  const r = lines[0];
  assert.equal(r.rendered, 'fi a');

  // base: f300 + i200 + space100 + a100 = 700
  // kerning fi = -25; ligature adjustment = 430 - 500 = -70
  assert.equal(r.width, 605);
  assert.equal(r.baseWidth, 700);
  assert.equal(r.kerningTotal, -25);
  assert.equal(r.ligatureAdjustmentTotal, -70);

  assert.deepEqual(r.tokenWidths, [
    {
      tokenIndex: 0,
      text: 'fi',
      baseWidth: 500,
      internalAdjustment: -95, // -25 kerning + (-70) ligature
      advance: 405,
    },
    {
      tokenIndex: 1,
      text: 'a',
      baseWidth: 100,
      internalAdjustment: 0,
      advance: 100,
    },
  ]);

  assert.equal(r.reconciliation.wordBaseWidth, 600); // fi 500 + a 100
  assert.equal(r.reconciliation.glueBaseWidth, 100); // the space
  assert.equal(r.reconciliation.internalAdjustmentTotal, -95);
  assert.equal(r.reconciliation.boundaryAdjustmentTotal, 0);
  assert.equal(r.reconciliation.recomputedWidth, 605);
  assert.equal(r.reconciliation.matches, true);

  assert.equal(r.kernings[0].boundary, false);
  assert.deepEqual(r.kernings[0].tokenSpan, [0]);
  assert.equal(r.ligatures[0].boundary, false);
  assert.equal(r.ligatures[0].crossesTokens, false);

  const check = verifyLineReceipt(r, metrics);
  assert.deepEqual(
    Object.keys(check)
      .filter((k) => k.endsWith('Ok'))
      .sort(),
    ['canonicalOk', 'digestOk', 'fingerprintOk', 'reconciliationOk', 'widthOk'],
  );
  assert.equal(check.ok, true);
});

test('manifest chains line digests and is reproducible', () => {
  const lines = layoutLines(['a', 'b'], null, { charWidths: { a: 10, b: 20, ' ': 5 } }, {
    lineWidth: 1000,
  });
  const manifest = buildManifest(lines);
  assert.equal(manifest.lines.length, 1);
  assert.equal(manifest.lines[0].digest, lines[0].credential.digest);
  assert.match(manifest.digest, /^[0-9a-f]{64}$/);

  const rebuilt = buildManifest(lines);
  assert.equal(rebuilt.digest, manifest.digest);
  assert.equal(rebuilt.canonical, manifest.canonical);

  // Canonical form is stable JSON with sorted keys.
  assert.equal(stableStringify({ a: 1, b: { c: 2 } }), '{"a":1,"b":{"c":2}}');
});

test('changing the rendered string makes width re-computation fail', () => {
  const metrics = { charWidths: { a: 10, b: 20 } };
  const lines = layoutLines(['ab'], null, metrics, { lineWidth: 1000 });
  const receipt = lines[0];
  assert.equal(receipt.width, 30);

  // 'x' is absent from the table and falls back to width 0, so re-shaping the
  // tampered rendered string yields 10 instead of the credentialed 30.
  const altered = { ...receipt, rendered: 'ax' };
  const check = verifyLineReceipt(altered, metrics);
  assert.equal(check.widthOk, false);
  assert.equal(check.ok, false);
});

test('tampering with the stored digest is detected', () => {
  const lines = layoutLines(['ab'], null, { charWidths: { a: 10, b: 20 } }, {
    lineWidth: 1000,
  });
  const receipt = lines[0];
  const tampered = {
    ...receipt,
    credential: { ...receipt.credential, digest: 'a'.repeat(64) },
  };
  const check = verifyLineReceipt(tampered, { charWidths: { a: 10, b: 20 } });
  assert.equal(check.digestOk, false);
  assert.equal(check.ok, false);
});
