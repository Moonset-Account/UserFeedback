import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { Writable } from 'node:stream';

import { RhythmRegistry, createJsonLineLogger, rhythmDigest, normalizeTemplate } from '../index.js';
import { collectKeys, containsRawInterval } from './helpers.mjs';

// Distinctive synthetic rhythm values; these exact decimal tokens must never
// appear in any receipt, audit event, snapshot or JSON-lines log.
const RHYTHM = [13721, 24893, 31777, 40123];
const RHYTHM2 = [15007, 26003, 33911];

function newService() {
  /** @type {object[]} */
  const sinkEvents = [];
  const lines = [];
  const stream = new Writable({
    write(chunk, _enc, cb) {
      lines.push(chunk.toString());
      cb();
    },
  });
  const reg = new RhythmRegistry({
    logger: (e) => {
      sinkEvents.push(e);
      createJsonLineLogger(stream)(e);
    },
  });
  return { reg, sinkEvents, lines };
}

describe('privacy: receipts and logs contain no raw rhythm', () => {
  test('successful registration receipt is free of interval/rate data', async () => {
    const { reg } = newService();
    const res = await reg.register({
      id: 'PRIV-1',
      owner: 'desk-a',
      intervals: RHYTHM,
      rateRange: ['0.83', '1.27'],
      allowRepeat: true,
    });
    assert.equal(res.ok, true);
    const receiptText = JSON.stringify(res.receipt);
    assert.equal(containsRawInterval(receiptText, RHYTHM), false, 'interval token leaked into receipt');
    const keys = collectKeys(res.receipt);
    assert.equal(keys.has('intervals'), false);
    assert.equal(keys.has('rateRange'), false);
    assert.equal(keys.has('rateMin'), false);
    assert.equal(keys.has('rateMax'), false);
    // The receipt still carries an integrity digest and non-sensitive metadata.
    assert.match(res.receipt.digest, /^[0-9a-f]{64}$/);
    assert.equal(res.receipt.intervalCount, RHYTHM.length);
  });

  test('conflict rejection payload and audit events never embed the rhythms', async () => {
    const { reg, sinkEvents, lines } = newService();
    await reg.register({ id: 'PRIV-A', intervals: RHYTHM, rateRange: [1, 1], allowRepeat: false });
    const rejected = await reg.register({
      id: 'PRIV-B',
      intervals: RHYTHM.slice(), // identical rhythm -> conflict
      rateRange: [1, 1],
      allowRepeat: false,
    });
    assert.equal(rejected.ok, false);
    const rejectionText = JSON.stringify(rejected);
    assert.equal(containsRawInterval(rejectionText, RHYTHM), false);
    assert.equal(collectKeys(rejected).has('intervals'), false);

    const logText = JSON.stringify(reg.getAuditLog());
    assert.equal(containsRawInterval(logText, RHYTHM), false, 'raw interval leaked into audit log');
    assert.equal(collectKeys(reg.getAuditLog()).has('intervals'), false);
    assert.equal(collectKeys(reg.getAuditLog()).has('rateRange'), false);

    const sinkText = JSON.stringify(sinkEvents);
    assert.equal(containsRawInterval(sinkText, RHYTHM), false);

    const lineText = lines.join('');
    assert.equal(containsRawInterval(lineText, RHYTHM), false, 'raw interval leaked to JSON-lines sink');
    for (const line of lines) {
      const parsed = JSON.parse(line); // every line must be valid JSON
      assert.equal(collectKeys(parsed).has('intervals'), false);
      assert.equal(collectKeys(parsed).has('rateRange'), false);
    }
  });

  test('batch rejection, replacement and snapshot paths are redacted', async () => {
    const { reg, sinkEvents } = newService();
    await reg.register({ id: 'BASE', intervals: RHYTHM, rateRange: [0.9, 1.1], allowRepeat: false });

    const batch = await reg.registerBatch([
      { id: 'B-PRIV-1', intervals: RHYTHM2, rateRange: ['0.5', '2'], allowRepeat: true },
      { id: 'B-PRIV-2', intervals: RHYTHM2.slice(), rateRange: ['0.5', '2'], allowRepeat: true },
      { id: 'B-PRIV-3', intervals: RHYTHM.slice(), rateRange: [1, 1], allowRepeat: false },
    ]);
    assert.equal(batch.ok, false);
    assert.equal(containsRawInterval(JSON.stringify(batch), [...RHYTHM, ...RHYTHM2]), false);

    const replaced = await reg.replaceTemplate('BASE', {
      intervals: [90901, 90902, 90903],
      rateRange: ['0.7', '1.3'],
      allowRepeat: true,
    });
    // BASE does not conflict with anything else; replacement commits.
    assert.equal(replaced.ok, true);
    assert.equal(containsRawInterval(JSON.stringify(replaced.receipt), [90901, 90902, 90903]), false);

    const snapshotText = JSON.stringify(reg.snapshot());
    assert.equal(containsRawInterval(snapshotText, [...RHYTHM, ...RHYTHM2, 90901, 90902, 90903]), false);

    const allEvents = JSON.stringify(sinkEvents);
    for (const secret of [...RHYTHM, ...RHYTHM2, 90901, 90902, 90903]) {
      assert.equal(
        new RegExp(`(?<![0-9A-Za-z])${secret}(?![0-9A-Za-z])`).test(allEvents),
        false,
        `secret ${secret} found in sink events`,
      );
    }
    // Event allowlist sanity: no event carries a spec/template blob.
    for (const e of sinkEvents) {
      for (const forbidden of ['intervals', 'rateRange', 'rateLo', 'rateHi', 'tpl', 'template']) {
        assert.equal(Object.prototype.hasOwnProperty.call(e, forbidden), false, `event ${JSON.stringify(e)} has ${forbidden}`);
      }
    }
  });

  test('digest is stable for the same logical template and differs across rhythms', () => {
    const d1 = rhythmDigest(normalizeTemplate({ intervals: [100, 200], rateRange: [0.8, 1.2], allowRepeat: true }));
    const d2 = rhythmDigest(normalizeTemplate({ intervals: [100, 200], rateRange: ['0.8', '1.2'], allowRepeat: true }));
    const d3 = rhythmDigest(normalizeTemplate({ intervals: [100, 201], rateRange: [0.8, 1.2], allowRepeat: true }));
    const d4 = rhythmDigest(normalizeTemplate({ intervals: [100, 200], rateRange: [0.8, 1.2], allowRepeat: false }));
    // Same logical rate spellings (number vs decimal string) normalise identically.
    assert.equal(d1, d2);
    assert.notEqual(d1, d3);
    // The repeat flag is part of the fingerprint.
    assert.notEqual(d1, d4);
    assert.match(d1, /^[0-9a-f]{64}$/);
  });

  test('audit log is an append-only sequence with monotonic seq', async () => {
    const { reg } = newService();
    await reg.register({ id: 'A1', intervals: [1, 2], rateRange: [1, 1], allowRepeat: false });
    await reg.register({ id: 'A2', intervals: [1, 2], rateRange: [1, 1], allowRepeat: false }); // conflict
    await reg.registerBatch([{ id: 'B1', intervals: [3, 4], rateRange: [1, 1], allowRepeat: false }]);
    const log = reg.getAuditLog();
    assert.equal(log.length, 3);
    assert.deepEqual(log.map((e) => e.seq), [1, 2, 3]);
    assert.deepEqual(log.map((e) => e.outcome), ['committed', 'rejected-conflict', 'committed']);
    // Returned copies do not mutate internal state.
    log[0].outcome = 'tampered';
    assert.equal(reg.getAuditLog()[0].outcome, 'committed');
  });
});
