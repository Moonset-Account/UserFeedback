// tests/node/cards-data.test.mjs
// Zero-dependency Node tests (node --test) for the shared synthetic data
// model, count normalization, allowlist projection and the safety scanner.
// These import the exact modules the browser entry uses.

import test from 'node:test';
import assert from 'node:assert/strict';

import {
  MIN_SLOTS,
  MAX_SLOTS,
  DEFAULT_SLOTS,
  KINDS,
  kindAtPosition,
  codeFor,
  versionFor,
  buildCardRecords,
  normalizeCount,
  pickApprovedView,
  summarizeKinds,
} from '../../assets/cards-data.js';
import { RESTRICTED_MARKERS, scanHtml, auditSerialized, versionTokens } from '../../assets/safety.js';

test('range constants match the task window 24..37', () => {
  assert.equal(MIN_SLOTS, 24);
  assert.equal(MAX_SLOTS, 37);
  assert.equal(DEFAULT_SLOTS, 30);
  assert.deepEqual(Object.keys(KINDS), ['jia', 'yi']);
});

test('interleaving is strict 甲/乙 starting with 甲 at position 1', () => {
  assert.equal(kindAtPosition(1), 'jia');
  assert.equal(kindAtPosition(2), 'yi');
  assert.equal(kindAtPosition(3), 'jia');
  assert.equal(kindAtPosition(24), 'yi');
  assert.equal(kindAtPosition(36), 'yi');
  assert.equal(kindAtPosition(37), 'jia');
});

test('codes and versions are deterministic and globally unique for 24..37', () => {
  for (const n of [MIN_SLOTS, 25, 30, 36, MAX_SLOTS]) {
    const records = buildCardRecords(n);
    assert.equal(records.length, n);
    const codes = new Set();
    const versions = new Set();
    const ids = new Set();
    records.forEach((record, index) => {
      const p = index + 1;
      assert.equal(record.position, p);
      assert.equal(record.kind, kindAtPosition(p));
      assert.equal(record.code, codeFor(p, record.kind));
      assert.equal(record.version, versionFor(p, record.kind));
      assert.equal(record.code, `${record.kind === 'jia' ? 'J' : 'Y'}-${String(p).padStart(2, '0')}`);
      assert.equal(record.version, `v${record.kind === 'jia' ? 1 : 2}.${p}.0`);
      assert.ok(record.title.includes(record.code));
      assert.ok(record.title.includes(record.version));
      for (const paragraph of record.paragraphs) {
        assert.ok(paragraph.includes(record.version), `paragraph missing version at ${record.id}`);
      }
      codes.add(record.code);
      versions.add(record.version);
      ids.add(record.id);
    });
    assert.equal(codes.size, n, 'codes must be unique');
    assert.equal(versions.size, n, 'versions must be unique per slot');
    assert.equal(ids.size, n, 'ids must be unique');
  }
});

test('boundary run of 24 has 12 甲 and 12 乙; boundary run of 37 has 19/18', () => {
  const at24 = summarizeKinds(buildCardRecords(24));
  assert.deepEqual(at24, { jia: 12, yi: 12, total: 24 });
  assert.equal(buildCardRecords(24).at(-1).kind, 'yi');

  const at37 = summarizeKinds(buildCardRecords(37));
  assert.deepEqual(at37, { jia: 19, yi: 18, total: 37 });
  assert.equal(buildCardRecords(37).at(-1).kind, 'jia');
  assert.equal(buildCardRecords(37).at(-1).version, 'v1.37.0');
  assert.equal(buildCardRecords(24).at(-1).version, 'v2.24.0');
});

test('normalizeCount parses strings, defaults invalid input and clamps to boundaries', () => {
  assert.equal(normalizeCount(24), 24);
  assert.equal(normalizeCount(37), 37);
  assert.equal(normalizeCount(30), 30);
  assert.equal(normalizeCount('24'), 24);
  assert.equal(normalizeCount('37'), 37);
  assert.equal(normalizeCount(' 29 '), 29);
  assert.equal(normalizeCount(23), 24);
  assert.equal(normalizeCount(0), 24);
  assert.equal(normalizeCount(38), 37);
  assert.equal(normalizeCount(999), 37);
  assert.equal(normalizeCount('abc'), DEFAULT_SLOTS);
  assert.equal(normalizeCount(undefined), DEFAULT_SLOTS);
  assert.equal(normalizeCount(null), DEFAULT_SLOTS);
});

test('pickApprovedView strips non-allowlisted fields (data minimization)', () => {
  const record = buildCardRecords(7)[6];
  const dirty = {
    ...record,
    unapprovedNote: 'synthetic forbidden note',
    unapprovedOwner: 'synthetic-owner',
    nested: { leak: true },
  };
  const view = pickApprovedView(dirty);
  for (const banned of ['unapprovedNote', 'unapprovedOwner', 'nested']) {
    assert.equal(Object.prototype.hasOwnProperty.call(view, banned), false, `${banned} must be projected out`);
  }
  assert.equal(view.id, record.id);
  assert.equal(view.version, record.version);
  assert.deepEqual(view.paragraphs, record.paragraphs);
  // The projected, serializable view carries no restricted probe.
  assert.equal(auditSerialized(JSON.stringify(view)).ok, true);
});

test('safety probes are real code-point markers and the scanner detects them', () => {
  // The first probe is exactly the two-character Chinese term from the problem.
  assert.equal(RESTRICTED_MARKERS[0], String.fromCodePoint(0x5ba1, 0x7a3f));
  const marker = RESTRICTED_MARKERS[0];
  const bad = `before ${marker} after`;
  const hits = scanHtml(bad);
  assert.ok(hits.length >= 1, 'scanner must find the injected synthetic probe');
  assert.equal(auditSerialized(bad).ok, false);
  assert.equal(auditSerialized('clean approved text v1.1.0 J-01').ok, true);
  assert.deepEqual(versionTokens('title v1.24.0 and body v2.37.0'), ['v1.24.0', 'v2.37.0']);
});

test('the shipped synthetic dataset itself never contains a restricted probe', () => {
  const allText = JSON.stringify(buildCardRecords(37));
  for (const marker of RESTRICTED_MARKERS) {
    assert.equal(allText.includes(marker), false, `dataset contains probe marker length ${marker.length}`);
  }
});
