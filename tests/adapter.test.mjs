import { test } from 'node:test';
import assert from 'node:assert/strict';

import { PulseAdapter, AdapterError, rat } from '../src/adapter.mjs';

// Exact rational comparison that also accepts plain {n, d} snapshots.
function isRat(got, n, d = 1n) {
  const want = rat(n, d);
  assert.equal(got.n, want.n, `numerator: got ${got.n}, want ${want.n}`);
  assert.equal(got.d, want.d, `denominator: got ${got.d}, want ${want.d}`);
}

function deltas(adapter, channel) {
  return adapter
    .getEmitted()
    .filter((m) => m.channel === channel)
    .map((m) => m.delta);
}

// Scenario A: carry-over, half-to-even, negative half, reversal using the
// ratio stamped at pulse time, repeated reversal, and a range change whose
// old physical quantity stays valid.
test('scenario A: carry-over, banker rounding, reversal with old ratio, range change', () => {
  const a = new PulseAdapter();

  const r0 = a.receiveBatch([
    { type: 'range', channel: 'a', seq: 0, ratio: { n: 2, d: 3 } },
  ]);
  assert.deepEqual(r0.emitted, []);

  // seq1: +1 pulse -> exact 2/3, rounds 1 (carry -1/3)
  let res = a.receiveBatch([{ type: 'pulse', channel: 'a', seq: 1, pulses: 1 }]);
  assert.equal(res.emitted[0].delta, 1n);
  let st = a.getState('a');
  isRat(st.exact, 2n, 3n);
  isRat(st.remainingFraction, -1n, 3n);
  assert.equal(st.emitted, 1n);

  // seq2: exact 4/3, rounds 1 -> delta 0, nothing emitted, remainder +1/3
  res = a.receiveBatch([{ type: 'pulse', channel: 'a', seq: 2, pulses: 1 }]);
  assert.deepEqual(res.emitted, []);
  st = a.getState('a');
  isRat(st.exact, 4n, 3n);
  isRat(st.remainingFraction, 1n, 3n);
  assert.equal(st.emitted, 1n);

  // seq3: exact 2, rounds 2 -> delta +1, no remainder
  res = a.receiveBatch([{ type: 'pulse', channel: 'a', seq: 3, pulses: 1 }]);
  assert.equal(res.emitted[0].delta, 1n);
  st = a.getState('a');
  isRat(st.exact, 2n);
  isRat(st.remainingFraction, 0n);
  assert.equal(st.emitted, 2n);

  // seq4: negative pulse -> exact 2 - 2/3 = 4/3, rounds 1 -> delta -1
  res = a.receiveBatch([{ type: 'pulse', channel: 'a', seq: 4, pulses: -1 }]);
  assert.equal(res.emitted[0].delta, -1n);
  st = a.getState('a');
  isRat(st.exact, 4n, 3n);
  isRat(st.remainingFraction, 1n, 3n);
  assert.equal(st.emitted, 1n);

  // seq5: reverse pulse seq2 (ratio 2/3 stamped on it). exact -> 2/3, rounds 1
  res = a.receiveBatch([{ type: 'reversal', channel: 'a', seq: 5, ref: 2 }]);
  assert.deepEqual(res.emitted, []); // 4/3 - 2/3 = 2/3, still rounds to 1
  st = a.getState('a');
  isRat(st.exact, 2n, 3n);
  assert.equal(st.emitted, 1n);
  const revStep = a.getSteps().at(-1);
  isRat(revStep.ratioUsed, 2n, 3n);

  // seq6: repeated reversal of the same pulse -> idempotent no-op
  res = a.receiveBatch([{ type: 'reversal', channel: 'a', seq: 6, ref: 2 }]);
  assert.deepEqual(res.emitted, []);
  assert.equal(res.ignored[0].reason, 'duplicate reversal');
  st = a.getState('a');
  isRat(st.exact, 2n, 3n);
  assert.equal(st.emitted, 1n);

  // seq7: range change to 1/6; accumulated 2/3 stays untouched
  a.receiveBatch([{ type: 'range', channel: 'a', seq: 7, ratio: { n: 1, d: 6 } }]);
  st = a.getState('a');
  isRat(st.exact, 2n, 3n);
  isRat(st.ratio, 1n, 6n);

  // seq8: +3 pulses under NEW ratio 1/6 -> exact 2/3 + 1/2 = 7/6 -> rounds 1
  res = a.receiveBatch([{ type: 'pulse', channel: 'a', seq: 8, pulses: 3 }]);
  assert.deepEqual(res.emitted, []); // 7/6 rounds to the same cumulative 1
  st = a.getState('a');
  isRat(st.exact, 7n, 6n);
  isRat(st.remainingFraction, 1n, 6n);
  assert.equal(st.emitted, 1n);

  // seq9: reverse pulse seq3 — must use the OLD 2/3 ratio, not 1/6
  res = a.receiveBatch([{ type: 'reversal', channel: 'a', seq: 9, ref: 3 }]);
  assert.equal(res.emitted[0].delta, -1n); // 7/6 - 2/3 = 1/2 -> banker rounds 0
  const revOld = a.getSteps().at(-1);
  isRat(revOld.ratioUsed, 2n, 3n);
  st = a.getState('a');
  isRat(st.exact, 1n, 2n);
  isRat(st.remainingFraction, 1n, 2n); // 1/2 rounds to even 0
  assert.equal(st.emitted, 0n);

  // Full net-adjustment stream: seq1 +1, seq3 +1, seq4 -1, seq9 -1.
  assert.deepEqual(deltas(a, 'a'), [1n, 1n, -1n, -1n]);
  const emitted = a.getEmitted();
  assert.deepEqual(
    emitted.map((m) => m.cumulative),
    [1n, 2n, 1n, 0n],
  );
  // each emitted cumulative equals previous cumulative + its signed delta
  for (let i = 1; i < emitted.length; i++) {
    assert.equal(emitted[i].cumulative, emitted[i - 1].cumulative + emitted[i].delta);
  }
});

// Scenario B: missing predecessor suspends; on recovery only the net
// adjustment is emitted and previously sent messages are never rewritten.
test('scenario B: gap suspension, recovery emits net adjustment only', () => {
  const b = new PulseAdapter();
  b.receiveBatch([{ type: 'range', channel: 'c', seq: 0, ratio: { n: 1, d: 4 } }]);

  // seq1 arrives normally: 1/4 -> rounds 0, nothing emitted
  let res = b.receiveBatch([{ type: 'pulse', channel: 'c', seq: 1, pulses: 1 }]);
  assert.deepEqual(res.emitted, []);
  assert.deepEqual(res.suspended, []);

  // seq3 arrives while seq2 is missing -> suspended
  res = b.receiveBatch([{ type: 'pulse', channel: 'c', seq: 3, pulses: 2 }]);
  assert.deepEqual(res.suspended, [{ channel: 'c', seq: 3 }]);
  assert.deepEqual(res.emitted, []);
  let st = b.getState('c');
  assert.deepEqual(st.pendingSeqs, [3]);
  isRat(st.exact, 1n, 4n); // suspended message has not changed the source total

  // seq2 arrives -> it flushes, then seq3 drains; exact = 1/4 + 1/2 + 1/2 = 5/4
  res = b.receiveBatch([{ type: 'pulse', channel: 'c', seq: 2, pulses: 2 }]);
  assert.deepEqual(res.suspended, []);
  // One net adjustment only (5/4 rounds 1); no message was ever emitted before.
  assert.equal(res.emitted.length, 1);
  assert.equal(res.emitted[0].delta, 1n);
  assert.equal(res.emitted[0].cumulative, 1n);
  st = b.getState('c');
  isRat(st.exact, 5n, 4n);
  isRat(st.remainingFraction, 1n, 4n);
  assert.deepEqual(st.pendingSeqs, []);
  assert.equal(b.getEmitted().length, 1); // nothing rewritten, nothing backfilled

  // A late range message also respects ordering and suspends across a gap.
  res = b.receiveBatch([{ type: 'range', channel: 'c', seq: 5, ratio: { n: 2, d: 3 } }]);
  assert.deepEqual(res.suspended, [{ channel: 'c', seq: 5 }]);
  res = b.receiveBatch([{ type: 'pulse', channel: 'c', seq: 4, pulses: 1 }]);
  // seq4 (1/4) drains first: exact 3/2 -> rounds 2 (delta +1); then range applies
  assert.equal(res.emitted.length, 1);
  assert.equal(res.emitted[0].delta, 1n);
  st = b.getState('c');
  isRat(st.ratio, 2n, 3n);
  isRat(st.exact, 3n, 2n);
  assert.equal(st.emitted, 2n);

  // duplicate delivery of an old seq is ignored and never rewrites anything
  const before = b.getEmitted().length;
  res = b.receiveBatch([{ type: 'pulse', channel: 'c', seq: 1, pulses: 999 }]);
  assert.equal(res.ignored[0].reason, 'duplicate sequence number');
  assert.equal(b.getEmitted().length, before);
  st = b.getState('c');
  isRat(st.exact, 3n, 2n);
});

// Scenario C: multiple channels interleave inside one batch and across batches.
test('scenario C: interleaved channels keep independent ledgers and fractions', () => {
  const a = new PulseAdapter();
  const res = a.receiveBatch([
    { type: 'range', channel: 'x', seq: 0, ratio: { n: 1, d: 2 } },
    { type: 'range', channel: 'y', seq: 0, ratio: { n: 1, d: 3 } },
    { type: 'pulse', channel: 'x', seq: 1, pulses: 1 }, // 1/2 -> 0
    { type: 'pulse', channel: 'y', seq: 1, pulses: 1 }, // 1/3 -> 0
    { type: 'pulse', channel: 'x', seq: 2, pulses: 1 }, // 1 -> 1
    { type: 'pulse', channel: 'y', seq: 2, pulses: 1 }, // 2/3 -> 1
    { type: 'pulse', channel: 'x', seq: 3, pulses: 1 }, // 3/2 -> 2 (even)
    { type: 'pulse', channel: 'y', seq: 3, pulses: 1 }, // 1 -> 1
  ]);

  // x#2 (1 -> 1), y#2 (2/3 -> 1), x#3 (3/2 -> even 2), y#3 (1 -> 1 delta 0)
  assert.deepEqual(
    res.emitted.map((m) => `${m.channel}:${m.delta}`),
    ['x:1', 'y:1', 'x:1'],
  );

  let stx = a.getState('x');
  isRat(stx.exact, 3n, 2n);
  isRat(stx.remainingFraction, -1n, 2n);
  assert.equal(stx.emitted, 2n);

  let sty = a.getState('y');
  isRat(sty.exact, 1n);
  isRat(sty.remainingFraction, 0n);
  assert.equal(sty.emitted, 1n);

  // Interleave a suspended channel: y#5 held while x keeps moving.
  const r2 = a.receiveBatch([
    { type: 'pulse', channel: 'y', seq: 5, pulses: 3 }, // suspended
    { type: 'pulse', channel: 'x', seq: 4, pulses: 1 }, // x: 2 -> delta 0
    { type: 'pulse', channel: 'y', seq: 4, pulses: 3 }, // y: 2 -> rounds 2, then y#5 drains to 3
  ]);
  assert.deepEqual(r2.suspended, [{ channel: 'y', seq: 5 }]);
  // x#4 reaches exact 2 but rounds to the same cumulative 2 -> no x emission.
  // y#4 makes exact 2 (delta +1), then y#5 drains and makes exact 3 (delta +1):
  // two net adjustments, each immutable, rather than one backfilled message.
  const yOut = r2.emitted.filter((m) => m.channel === 'y');
  assert.deepEqual(
    yOut.map((m) => [m.delta, m.cumulative]),
    [[1n, 2n], [1n, 3n]],
  );
  assert.deepEqual(r2.emitted.filter((m) => m.channel === 'x'), []);

  sty = a.getState('y');
  isRat(sty.exact, 3n);
  stx = a.getState('x');
  isRat(stx.exact, 2n);
  assert.equal(stx.emitted, 2n);

  // Global emission order preserves interleave ordering.
  assert.deepEqual(
    a.getEmitted().map((m) => m.id),
    a.getEmitted().map((_, i) => `out-${i + 1}`),
  );
});

// Scenario D: end-to-end negative pulses crossing half values on both sides.
test('scenario D: negative pulses round half to even with carry-over', () => {
  const a = new PulseAdapter();
  a.receiveBatch([{ type: 'range', channel: 'n', seq: 0, ratio: { n: 1, d: 2 } }]);

  // +1 -> 1/2 -> even 0
  let res = a.receiveBatch([{ type: 'pulse', channel: 'n', seq: 1, pulses: 1 }]);
  assert.deepEqual(res.emitted, []);
  isRat(a.getState('n').remainingFraction, 1n, 2n);

  // -2 -> -1/2 -> even 0 (negative half side), still no emission
  res = a.receiveBatch([{ type: 'pulse', channel: 'n', seq: 2, pulses: -2 }]);
  assert.deepEqual(res.emitted, []);
  let st = a.getState('n');
  isRat(st.exact, -1n, 2n);
  isRat(st.remainingFraction, -1n, 2n);

  // -1 -> exact -1 -> delta -1
  res = a.receiveBatch([{ type: 'pulse', channel: 'n', seq: 3, pulses: -1 }]);
  assert.equal(res.emitted[0].delta, -1n);
  st = a.getState('n');
  isRat(st.exact, -1n);
  isRat(st.remainingFraction, 0n);
  assert.equal(st.emitted, -1n);

  // +1 -> -1/2 -> banker rounds to even 0 -> delta +1, negative half remainder
  res = a.receiveBatch([{ type: 'pulse', channel: 'n', seq: 4, pulses: 1 }]);
  assert.equal(res.emitted[0].delta, 1n);
  st = a.getState('n');
  isRat(st.exact, -1n, 2n);
  isRat(st.remainingFraction, -1n, 2n);
  assert.equal(st.emitted, 0n);
});

// Scenario E: validation and ordering errors.
test('scenario E: invalid input and ordering are rejected', () => {
  const a = new PulseAdapter();

  assert.throws(
    () => a.receiveBatch([{ type: 'pulse', channel: 'p', seq: 0, pulses: 1 }]),
    /before any ratio was set/,
  );

  a.receiveBatch([{ type: 'range', channel: 'p', seq: 0, ratio: { n: 1, d: 2 } }]);
  a.receiveBatch([{ type: 'pulse', channel: 'p', seq: 1, pulses: 1 }]);

  // redelivery of a consumed seq is ignored (never throws, never rewrites)
  const before = a.getEmitted().length;
  const redeliver = a.receiveBatch([{ type: 'pulse', channel: 'p', seq: 1, pulses: 2 }]);
  assert.equal(redeliver.ignored[0].reason, 'duplicate sequence number');
  assert.equal(a.getEmitted().length, before);
  isRat(a.getState('p').exact, 1n, 2n);

  // reversal pointing at a non-existent pulse
  assert.throws(
    () => a.receiveBatch([{ type: 'reversal', channel: 'p', seq: 2, ref: 99 }]),
    /unknown pulse seq 99/,
  );

  // reversal cannot target a range message
  assert.throws(
    () => a.receiveBatch([{ type: 'reversal', channel: 'p', seq: 2, ref: 0 }]),
    /unknown pulse seq 0/,
  );

  // zero denominator rejected at the rational layer
  assert.throws(
    () =>
      a.receiveBatch([{ type: 'range', channel: 'p', seq: 2, ratio: { n: 1, d: 0 } }]),
    /denominator/,
  );

  // malformed envelope
  assert.throws(() => a.receiveBatch([{ type: 'pulse', seq: 3 }]), /non-empty string channel/);
  assert.throws(
    () => a.receiveBatch([{ type: 'pulse', channel: 'p', seq: -1 }]),
    /non-negative integer seq/,
  );
  assert.throws(() => a.receiveBatch('nope'), /array of messages/);
  assert.ok(a instanceof PulseAdapter);
  assert.ok(AdapterError.prototype instanceof Error);
});

// Scenario F: a reversal whose integer effect is absorbed by the carried
// remainder emits nothing, and the repeated reversal afterwards stays a no-op.
test('scenario F: zero-net reversal then repeat stays idempotent', () => {
  const a = new PulseAdapter();
  a.receiveBatch([{ type: 'range', channel: 'z', seq: 0, ratio: { n: 1, d: 2 } }]);

  // seq1: exact 1/2 -> rounds to even 0, no downstream message, carry +1/2
  let res = a.receiveBatch([{ type: 'pulse', channel: 'z', seq: 1, pulses: 1 }]);
  assert.deepEqual(res.emitted, []);
  isRat(a.getState('z').exact, 1n, 2n);
  assert.equal(a.getState('z').emitted, 0n);

  // Reverse seq1: exact 1/2 -> 0, still rounds to 0. Net adjustment is zero, so
  // nothing is emitted; the reversal itself is recorded as effective.
  res = a.receiveBatch([{ type: 'reversal', channel: 'z', seq: 2, ref: 1 }]);
  assert.deepEqual(res.emitted, []);
  assert.equal(a.getEmitted().length, 0);
  isRat(a.getState('z').exact, 0n);
  isRat(a.getState('z').remainingFraction, 0n);
  assert.equal(a.getSteps().at(-1).status, 'reversal');

  // Repeating the reversal must not re-apply anything and must not emit.
  res = a.receiveBatch([{ type: 'reversal', channel: 'z', seq: 3, ref: 1 }]);
  assert.deepEqual(res.emitted, []);
  assert.equal(res.ignored[0].reason, 'duplicate reversal');
  assert.equal(a.getSteps().at(-1).status, 'reversal-duplicate');
  isRat(a.getState('z').exact, 0n);
  assert.equal(a.getState('z').emitted, 0n);
});

// Scenario G: a reversal interleaves with a suspended gap; on recovery both
// the reversal and the drained pulse emit their own immutable net adjustment.
test('scenario G: reversal interleaved with a suspended gap drains in order', () => {
  const a = new PulseAdapter();
  a.receiveBatch([{ type: 'range', channel: 'k', seq: 0, ratio: { n: 1, d: 3 } }]);
  a.receiveBatch([{ type: 'pulse', channel: 'k', seq: 1, pulses: 3 }]); // exact 1 -> emit 1
  assert.equal(a.getState('k').emitted, 1n);

  const r1 = a.receiveBatch([{ type: 'pulse', channel: 'k', seq: 3, pulses: 3 }]);
  assert.deepEqual(r1.suspended, [{ channel: 'k', seq: 3 }]);
  assert.deepEqual(r1.emitted, []);

  // seq2 fills the gap as a reversal of seq1; pending seq3 drains right after.
  const r2 = a.receiveBatch([{ type: 'reversal', channel: 'k', seq: 2, ref: 1 }]);
  assert.deepEqual(
    r2.emitted.map((m) => [m.sourceSeq, m.delta, m.cumulative]),
    [
      [2, -1n, 0n],
      [3, 1n, 1n],
    ],
  );
  assert.deepEqual(a.getState('k').pendingSeqs, []);
  isRat(a.getState('k').exact, 1n);

  // The first downstream message is immutable despite later negative deltas.
  const all = a.getEmitted();
  assert.equal(all[0].cumulative, 1n);
  assert.equal(all[1].cumulative, 0n);
  assert.equal(all[2].cumulative, 1n);
  for (let i = 1; i < all.length; i++) {
    assert.equal(all[i].cumulative, all[i - 1].cumulative + all[i].delta);
  }
});
