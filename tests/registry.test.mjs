import { test, describe, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

import {
  RhythmRegistry,
  TemplateValidationError,
  createJsonLineLogger,
  judgeConflict,
} from '../index.js';
import { collectKeys, containsRawInterval } from './helpers.mjs';

const SECRET_A = [13721, 24893, 31777];
const SECRET_B = [15007, 26003];

function freshRegistry() {
  const events = [];
  const reg = new RhythmRegistry({ logger: (e) => events.push(e) });
  return { reg, events };
}

const rhythm = (over = {}) => ({
  intervals: [100, 200],
  rateRange: [0.9, 1.1],
  allowRepeat: false,
  ...over,
});

// ---------------------------------------------------------------------------
// Single registration + judgement interface
// ---------------------------------------------------------------------------

describe('RhythmRegistry.register', () => {
  let reg;
  let events;
  beforeEach(() => {
    ({ reg, events } = freshRegistry());
  });

  test('accepts a clean template and returns a redacted receipt with assigned id', async () => {
    const res = await reg.register(rhythm({ intervals: SECRET_A }));
    assert.equal(res.ok, true);
    assert.match(res.receipt.templateId, /^TPL-\d{6}$/);
    assert.equal(res.receipt.version, 1);
    assert.equal(res.receipt.status, 'committed');
    assert.equal(res.receipt.intervalCount, 3);
    assert.equal(res.receipt.allowRepeat, false);
    assert.match(res.receipt.digest, /^[0-9a-f]{64}$/);
    assert.equal(reg.size, 1);
    assert.deepEqual(reg.listIds(), [res.receipt.templateId]);
  });

  test('client-supplied id is honoured and duplicate id is rejected without state change', async () => {
    const r1 = await reg.register(rhythm({ id: 'DUTY-001' }));
    assert.equal(r1.ok, true);
    assert.equal(r1.receipt.templateId, 'DUTY-001');
    const r2 = await reg.register(rhythm({ id: 'DUTY-001', intervals: [1, 2] }));
    assert.equal(r2.ok, false);
    assert.equal(r2.code, 'DUPLICATE_ID');
    assert.equal(reg.size, 1);
    assert.equal(reg.has('DUTY-001'), true);
    // The duplicate attempt is logged but carries no rhythm.
    assert.ok(events.some((e) => e.outcome === 'rejected-duplicate-id'));
  });

  test('conflicting registration is rejected with only the conflicting ids', async () => {
    const first = await reg.register(rhythm({ id: 'TPL-A', intervals: [100, 200], rateRange: [1, 1] }));
    assert.equal(first.ok, true);
    const res = await reg.register(rhythm({ id: 'TPL-B', intervals: [100, 200], rateRange: [1, 1] }));
    assert.equal(res.ok, false);
    assert.equal(res.code, 'CONFLICT');
    assert.deepEqual(Object.keys(res.judgment).sort(), ['conflict', 'templateIds']);
    assert.deepEqual(res.judgment, { conflict: true, templateIds: ['TPL-A'] });
    // Rejected registration leaves no template.
    assert.equal(reg.size, 1);
    assert.deepEqual(reg.listIds(), ['TPL-A']);
    assert.ok(events.some((e) => e.op === 'register' && e.outcome === 'rejected-conflict' && e.conflictIds.includes('TPL-A')));
  });

  test('registry.judge is the same two-field judgement against committed state', async () => {
    await reg.register(rhythm({ id: 'J1', intervals: [37, 63, 200], rateRange: [0.8, 1.2], allowRepeat: false }));
    // Candidate merges its first pair to match [100,200] exactly.
    const j = reg.judge(rhythm({ intervals: [100, 200], rateRange: [1, 1], allowRepeat: true }));
    assert.deepEqual(j, { conflict: true, templateIds: ['J1'] });
    const j2 = reg.judge(rhythm({ intervals: [900, 901], rateRange: [0.1, 0.2], allowRepeat: false }));
    assert.deepEqual(j2, { conflict: false, templateIds: [] });
  });

  test('invalid input throws TemplateValidationError and leaves state untouched', async () => {
    await reg.register(rhythm({ id: 'GOOD' }));
    await assert.rejects(
      () => reg.register({ intervals: [100, -5], rateRange: [1, 1], allowRepeat: false }),
      TemplateValidationError,
    );
    await assert.rejects(
      () => reg.register({ intervals: [100], rateRange: [2, 1], allowRepeat: false }),
      TemplateValidationError,
    );
    await assert.rejects(
      () => reg.register({ intervals: [100], rateRange: [1, 1], allowRepeat: 'yes' }),
      TemplateValidationError,
    );
    assert.equal(reg.size, 1);
    assert.deepEqual(reg.listIds(), ['GOOD']);
  });

  test('standalone judgeConflict accepts a plain corpus array', () => {
    const j = judgeConflict(
      rhythm({ intervals: [100, 200] }),
      [{ ...rhythm(), id: 'C1' }],
    );
    assert.equal(j.conflict, true);
    assert.deepEqual(j.templateIds, ['C1']);
  });
});

// ---------------------------------------------------------------------------
// Batch atomicity
// ---------------------------------------------------------------------------

describe('RhythmRegistry.registerBatch', () => {
  let reg;
  let events;
  beforeEach(() => {
    ({ reg, events } = freshRegistry());
  });

  test('commits a diverse valid batch and returns one receipt per template', async () => {
    const specs = [
      { id: 'B-1', intervals: [301, 402, 503], rateRange: [0.95, 1.05], allowRepeat: true },
      { intervals: [700, 800], rateRange: ['1/2', '2'], allowRepeat: false },
      { id: 'B-3', intervals: [11, 22, 33], rateRange: [1, 1], allowRepeat: true },
    ];
    const res = await reg.registerBatch(specs);
    assert.equal(res.ok, true, JSON.stringify(res));
    assert.equal(res.receipts.length, 3);
    assert.equal(res.receipts[0].templateId, 'B-1');
    assert.match(res.receipts[1].templateId, /^TPL-\d{6}$/);
    assert.equal(res.receipts[2].templateId, 'B-3');
    assert.equal(reg.size, 3);
    for (const r of res.receipts) assert.match(r.digest, /^[0-9a-f]{64}$/);
    assert.ok(events.some((e) => e.op === 'batch' && e.outcome === 'committed' && e.batchSize === 3));
  });

  test('batch with an intra-batch conflict is fully rejected (no partial templates)', async () => {
    await reg.register(rhythm({ id: 'STORED', intervals: [900, 901], rateRange: [1, 1], allowRepeat: false }));
    const before = reg.size;
    const idsBefore = reg.listIds();
    const specs = [
      { id: 'NB-1', intervals: [11, 22], rateRange: [1, 1], allowRepeat: false },
      { id: 'NB-2', intervals: [11, 22], rateRange: [1, 1], allowRepeat: false }, // clashes NB-1
      { id: 'NB-3', intervals: [900, 901], rateRange: [1, 1], allowRepeat: false }, // clashes STORED
    ];
    const res = await reg.registerBatch(specs);
    assert.equal(res.ok, false);
    assert.equal(res.code, 'CONFLICT');
    assert.equal(res.judgment.conflict, true);
    // All involved numbers are reported, both sides of each pair.
    for (const id of ['NB-1', 'NB-2', 'NB-3', 'STORED']) {
      assert.ok(res.judgment.templateIds.includes(id), `expected ${id} in ${res.judgment.templateIds}`);
    }
    assert.equal(res.findings.length, 3);
    assert.ok(res.findings[1].judgment.templateIds.includes('NB-1'));
    assert.ok(res.findings[2].judgment.templateIds.includes('STORED'));
    // Atomic commit invariant.
    assert.equal(reg.size, before);
    assert.deepEqual(reg.listIds(), idsBefore);
    for (const id of ['NB-1', 'NB-2', 'NB-3']) assert.equal(reg.has(id), false);
    assert.ok(events.some((e) => e.op === 'batch' && e.outcome === 'rejected-conflict'));
  });

  test('batch conflicting only with committed state rejects every member atomically', async () => {
    await reg.register(rhythm({ id: 'EXIST', intervals: [50, 100], rateRange: [1, 1], allowRepeat: false }));
    const res = await reg.registerBatch([
      { id: 'P1', intervals: [50, 100], rateRange: [1, 1], allowRepeat: false },
      { id: 'P2', intervals: [51, 102], rateRange: [1, 1], allowRepeat: false },
    ]);
    assert.equal(res.ok, false);
    assert.deepEqual([...res.judgment.templateIds].sort(), ['EXIST', 'P1']);
    assert.equal(reg.size, 1);
    assert.equal(reg.has('P1'), false);
    assert.equal(reg.has('P2'), false);
  });

  test('duplicate id inside a batch rejects the whole batch', async () => {
    const res = await reg.registerBatch([
      { id: 'DUP', intervals: [1, 2], rateRange: [1, 1], allowRepeat: false },
      { id: 'DUP', intervals: [3, 4], rateRange: [1, 1], allowRepeat: false },
      { id: 'UNIQUE', intervals: [5, 6], rateRange: [1, 1], allowRepeat: false },
    ]);
    assert.equal(res.ok, false);
    assert.equal(res.code, 'DUPLICATE_ID');
    assert.equal(reg.size, 0);
    assert.equal(reg.has('UNIQUE'), false);
  });

  test('one invalid member rejects the batch with a validation error and no writes', async () => {
    await reg.register(rhythm({ id: 'KEEP' }));
    const before = reg.size;
    await assert.rejects(
      () =>
        reg.registerBatch([
          { id: 'OK-1', intervals: [10, 20], rateRange: [1, 1], allowRepeat: false },
          { id: 'BAD', intervals: [10, 0], rateRange: [1, 1], allowRepeat: false },
        ]),
      TemplateValidationError,
    );
    assert.equal(reg.size, before);
    assert.deepEqual(reg.listIds(), ['KEEP']);
    assert.equal(reg.has('OK-1'), false);
    assert.equal(reg.has('BAD'), false);
  });

  test('empty batch is a validation error', async () => {
    await assert.rejects(() => reg.registerBatch([]), TemplateValidationError);
  });
});

// ---------------------------------------------------------------------------
// Replace own old version
// ---------------------------------------------------------------------------

describe('RhythmRegistry.replaceTemplate', () => {
  let reg;
  let events;
  beforeEach(() => {
    ({ reg, events } = freshRegistry());
  });

  test('replaces own version, bumps version, and does not self-conflict', async () => {
    const first = await reg.register(
      rhythm({ id: 'ME', owner: 'operator-7', intervals: [100, 200], rateRange: [0.9, 1.1] }),
    );
    assert.equal(first.receipt.version, 1);
    // New rhythm is wildly different from the old one but shares the same id;
    // self-exclusion must allow the supersession.
    const res = await reg.replaceTemplate(
      'ME',
      { intervals: [400, 500, 600], rateRange: [0.8, 1.2], allowRepeat: true },
      { owner: 'operator-7', expectedVersion: 1 },
    );
    assert.equal(res.ok, true, JSON.stringify(res));
    assert.equal(res.receipt.templateId, 'ME');
    assert.equal(res.receipt.version, 2);
    assert.equal(res.receipt.intervalCount, 3);
    const meta = reg.describe('ME');
    assert.equal(meta.version, 2);
    assert.equal(meta.intervalCount, 3);
    assert.ok(events.some((e) => e.op === 'replace' && e.outcome === 'committed' && e.fromVersion === 1 && e.toVersion === 2));
  });

  test('replace is rejected by owner mismatch and leaves the old version', async () => {
    await reg.register(rhythm({ id: 'ME', owner: 'operator-7' }));
    const res = await reg.replaceTemplate('ME', rhythm({ intervals: [1, 2] }), { owner: 'intruder' });
    assert.equal(res.ok, false);
    assert.equal(res.code, 'FORBIDDEN');
    assert.equal(reg.describe('ME').version, 1);
  });

  test('optimistic version CAS mismatch is reported', async () => {
    await reg.register(rhythm({ id: 'ME', owner: 'op' }));
    await reg.replaceTemplate('ME', rhythm({ intervals: [101, 202] }), { owner: 'op' });
    const res = await reg.replaceTemplate('ME', rhythm({ intervals: [102, 204] }), {
      owner: 'op',
      expectedVersion: 1,
    });
    assert.equal(res.ok, false);
    assert.equal(res.code, 'VERSION_MISMATCH');
    assert.equal(res.currentVersion, 2);
    assert.equal(reg.describe('ME').version, 2);
  });

  test('replace conflicts with OTHER templates but not its own old version', async () => {
    // ME starts with a rhythm that does not resemble RIVAL.
    await reg.register(
      rhythm({ id: 'ME', intervals: [700, 701], rateRange: [0.5, 2], allowRepeat: false }),
    );
    const rival = await reg.register(
      rhythm({ id: 'RIVAL', intervals: [100, 200], rateRange: [1, 1], allowRepeat: false }),
    );
    assert.equal(rival.ok, true, JSON.stringify(rival));
    // Replacing ME with RIVAL's exact rhythm must be rejected against RIVAL;
    // ME's own old version is excluded from the corpus.
    const bad = await reg.replaceTemplate('ME', rhythm({ intervals: [100, 200], rateRange: [1, 1] }));
    assert.equal(bad.ok, false);
    assert.equal(bad.code, 'CONFLICT');
    assert.deepEqual(bad.judgment.templateIds, ['RIVAL']);
    assert.equal(reg.describe('ME').version, 1);
    // A non-conflicting replacement still succeeds and bumps the version.
    const ok = await reg.replaceTemplate(
      'ME',
      rhythm({ intervals: [800, 801, 802], rateRange: [0.9, 1.1], allowRepeat: true }),
    );
    assert.equal(ok.ok, true, JSON.stringify(ok));
    assert.equal(ok.receipt.version, 2);
  });

  test('replace of unknown id returns NOT_FOUND', async () => {
    const res = await reg.replaceTemplate('GHOST', rhythm());
    assert.equal(res.ok, false);
    assert.equal(res.code, 'NOT_FOUND');
  });
});

// ---------------------------------------------------------------------------
// Concurrency / interleaving
// ---------------------------------------------------------------------------

describe('concurrent registration requests', () => {
  test('two concurrent non-conflicting registrations both commit', async () => {
    const { reg } = freshRegistry();
    const [r1, r2] = await Promise.all([
      reg.register({ id: 'C1', intervals: [111, 222], rateRange: [1, 1], allowRepeat: false }),
      reg.register({ id: 'C2', intervals: [333, 444, 555], rateRange: [0.9, 1.1], allowRepeat: true }),
    ]);
    assert.equal(r1.ok, true);
    assert.equal(r2.ok, true);
    assert.equal(reg.size, 2);
    assert.deepEqual(reg.listIds(), ['C1', 'C2']);
  });

  test('two concurrent conflicting registrations: exactly one wins, loser cites winner id', async () => {
    const { reg, events } = freshRegistry();
    const spec = (id) => ({ id, intervals: [100, 200], rateRange: [1, 1], allowRepeat: false });
    const results = await Promise.all([reg.register(spec('RACE-A')), reg.register(spec('RACE-B'))]);
    const accepted = results.filter((r) => r.ok);
    const rejected = results.filter((r) => !r.ok);
    assert.equal(accepted.length, 1);
    assert.equal(rejected.length, 1);
    const winnerId = accepted[0].receipt.templateId;
    assert.deepEqual(rejected[0].judgment.templateIds, [winnerId]);
    assert.equal(reg.size, 1);
    assert.deepEqual(reg.listIds(), [winnerId]);
    const committed = events.filter((e) => e.outcome === 'committed' && e.op === 'register');
    const conflicts = events.filter((e) => e.outcome === 'rejected-conflict');
    assert.equal(committed.length, 1);
    assert.equal(conflicts.length, 1);
    // Call order is linearised deterministically: the first queued request wins.
    assert.equal(winnerId, 'RACE-A');
  });

  test('concurrent identical-id requests: one commits, one gets DUPLICATE_ID', async () => {
    const { reg } = freshRegistry();
    const results = await Promise.all([
      reg.register({ id: 'SAME', intervals: [1, 2], rateRange: [1, 1], allowRepeat: false }),
      reg.register({ id: 'SAME', intervals: [3, 4], rateRange: [1, 1], allowRepeat: false }),
    ]);
    const oks = results.filter((r) => r.ok);
    const dupes = results.filter((r) => !r.ok && r.code === 'DUPLICATE_ID');
    assert.equal(oks.length, 1);
    assert.equal(dupes.length, 1);
    assert.equal(reg.size, 1);
  });

  test('batch queued before a conflicting single: batch wins atomically', async () => {
    const { reg } = freshRegistry();
    const batchSpecs = [
      { id: 'BA1', intervals: [100, 200], rateRange: [1, 1], allowRepeat: false },
      { id: 'BA2', intervals: [300, 400], rateRange: [1, 1], allowRepeat: false },
    ];
    const single = { id: 'S1', intervals: [100, 200], rateRange: [1, 1], allowRepeat: false };
    // Enqueue batch first, then single, without awaiting between calls.
    const batchP = reg.registerBatch(batchSpecs);
    const singleP = reg.register(single);
    const [batchRes, singleRes] = await Promise.all([batchP, singleP]);
    assert.equal(batchRes.ok, true);
    assert.equal(singleRes.ok, false);
    assert.equal(singleRes.code, 'CONFLICT');
    assert.ok(singleRes.judgment.templateIds.includes('BA1'));
    assert.equal(reg.size, 2);
    assert.deepEqual(reg.listIds().sort(), ['BA1', 'BA2']);
  });

  test('single queued before a conflicting batch: whole batch is rejected atomically', async () => {
    const { reg } = freshRegistry();
    const single = { id: 'S1', intervals: [100, 200], rateRange: [1, 1], allowRepeat: false };
    const batchSpecs = [
      { id: 'BA1', intervals: [100, 200], rateRange: [1, 1], allowRepeat: false },
      { id: 'BA2', intervals: [300, 400], rateRange: [1, 1], allowRepeat: false },
    ];
    const singleP = reg.register(single);
    const batchP = reg.registerBatch(batchSpecs);
    const [singleRes, batchRes] = await Promise.all([singleP, batchP]);
    assert.equal(singleRes.ok, true);
    assert.equal(batchRes.ok, false);
    assert.equal(batchRes.code, 'CONFLICT');
    // No batch member survived.
    assert.equal(reg.size, 1);
    assert.deepEqual(reg.listIds(), ['S1']);
    assert.equal(reg.has('BA1'), false);
    assert.equal(reg.has('BA2'), false);
  });

  test('fan-out of many concurrent batches preserves atomicity invariants', async () => {
    const { reg } = freshRegistry();
    // Five disjoint rhythm families; each batch is internally consistent and
    // families do not overlap, so all should commit under serialization.
    const families = [
      [1000, 1001],
      [2000, 2002],
      [3000, 3003],
      [4000, 4004],
      [5000, 5005],
    ];
    const tasks = families.map((f, fi) =>
      reg.registerBatch([
        { id: `F${fi}-A`, intervals: f, rateRange: [1, 1], allowRepeat: false },
        { id: `F${fi}-B`, intervals: [f[0] + 7, f[1] + 9], rateRange: [1, 1], allowRepeat: false },
      ]),
    );
    const results = await Promise.all(tasks);
    for (const r of results) assert.equal(r.ok, true, JSON.stringify(r));
    assert.equal(reg.size, 10);
    // Every receipt id is present exactly once.
    const ids = reg.listIds();
    assert.equal(new Set(ids).size, 10);
  });

  test('concurrent mixed workload never loses or duplicates committed templates', async () => {
    const { reg } = freshRegistry();
    const tasks = [];
    // Eight solo templates with DISTINCT interval counts and no repeat
    // allowance: their observation lengths can never align, so all commit.
    for (let i = 0; i < 8; i += 1) {
      const intervals = Array.from({ length: i + 1 }, (_, k) => 100 + i * 13 + k * 17);
      tasks.push(reg.register({ id: `SOLO-${i}`, intervals, rateRange: [0.8, 1.25], allowRepeat: false }));
    }
    // Batch members use lengths 9 and 10 (outside the solo length set).
    tasks.push(
      reg.registerBatch([
        { id: 'BATCH-X1', intervals: [4100, 4117, 4134, 4151, 4168, 4185, 4202, 4219, 4236], rateRange: [1, 1], allowRepeat: false },
        { id: 'BATCH-X2', intervals: [4300, 4319, 4338, 4357, 4376, 4395, 4414, 4433, 4452, 4471], rateRange: [1, 1], allowRepeat: false },
      ]),
    );
    const results = await Promise.all(tasks);
    const committed = results.filter((r) => r.ok);
    assert.equal(committed.length, 9, JSON.stringify(results.map((r) => r.code ?? 'ok')));
    assert.equal(reg.size, 10); // 8 solo + 2 batch members (one batch result)
    const allIds = reg.listIds();
    assert.equal(new Set(allIds).size, allIds.length);
    // Audit sequence is contiguous: 8 register events + 1 batch event.
    const log = reg.getAuditLog();
    assert.equal(log.length, 9);
    log.forEach((e, i) => assert.equal(e.seq, i + 1));
    assert.ok(log.every((e) => e.outcome === 'committed'));
  });
});

// ---------------------------------------------------------------------------
// Redaction helpers shape (deep checks live in privacy.test.mjs)
// ---------------------------------------------------------------------------

test('snapshot metadata never exposes interval arrays', async () => {
  const { reg } = freshRegistry();
  await reg.register(rhythm({ id: 'META', intervals: SECRET_A }));
  const snap = reg.snapshot();
  assert.equal(snap.length, 1);
  assert.deepEqual(Object.keys(snap[0]).sort(), [
    'allowRepeat',
    'createdAt',
    'digest',
    'intervalCount',
    'owner',
    'status',
    'templateId',
    'updatedAt',
    'version',
  ].sort());
  const text = JSON.stringify(snap);
  assert.equal(containsRawInterval(text, SECRET_A), false);
  assert.deepEqual(collectKeys(snap).has('intervals'), false);
  assert.deepEqual(collectKeys(snap).has('rateRange'), false);
});

test('createJsonLineLogger emits one redacted JSON line per event', () => {
  const chunks = [];
  const stream = { write: (s) => chunks.push(s) };
  const sink = createJsonLineLogger(stream);
  sink({ seq: 1, op: 'register', outcome: 'committed', templateId: 'X', intervalCount: 2 });
  assert.equal(chunks.length, 1);
  assert.equal(chunks[0].endsWith('\n'), true);
  const parsed = JSON.parse(chunks[0].trim());
  assert.equal(parsed.templateId, 'X');
});
