import { test } from 'node:test';
import assert from 'node:assert/strict';
// Exercise the package root entry (not just src/index.js).
import { SequenceMiddleware as RootMiddleware, compareOpId } from '../index.js';
import { buildOpLog, shuffled, mulberry32, visibleSignature } from './helpers.mjs';

test('root package entry exports the same middleware', () => {
  const doc = new RootMiddleware({ author: 'root' });
  const op = doc.insert('ok');
  assert.equal(op.id, 'root:1');
  assert.equal(doc.getText(), 'ok');
  assert.equal(typeof compareOpId, 'function');
});

test('wide randomized sweep: every seed and permutation converges', () => {
  const seedCount = 30;
  for (let seed = 1; seed <= seedCount; seed += 1) {
    const { log } = buildOpLog(seed * 101, 70);

    const reference = new RootMiddleware({ author: `ref-${seed}` });
    for (const op of log) reference.applyOp(op);
    assert.equal(reference.getPendingCount(), 0, `seed ${seed}: reference stuck`);
    const expected = visibleSignature(reference);

    for (let trial = 0; trial < 3; trial += 1) {
      const doc = new RootMiddleware({ author: `s${seed}-t${trial}` });
      const rng = mulberry32(seed * 100003 + trial * 9973);
      for (const op of shuffled(log, rng)) doc.applyOp(op);
      assert.equal(doc.getPendingCount(), 0, `seed ${seed} trial ${trial}: buffered ops remain`);
      assert.equal(
        visibleSignature(doc),
        expected,
        `seed ${seed} trial ${trial}: divergence — got "${doc.getText()}" expected "${reference.getText()}"`,
      );
    }
  }
});

test('large single session with deep nesting and many toggles stays consistent', () => {
  const { log } = buildOpLog(999, 240);
  const reference = new RootMiddleware({ author: 'big-ref' });
  for (const op of log) reference.applyOp(op);

  const scrambled = new RootMiddleware({ author: 'big-scramble' });
  for (const op of shuffled(log, mulberry32(424242))) scrambled.applyOp(op);

  assert.equal(scrambled.getPendingCount(), 0);
  assert.equal(visibleSignature(scrambled), visibleSignature(reference));
  // The signature includes 1-based numbers; number of visible chars is stable.
  assert.equal(
    scrambled.getVisibleChars().length,
    reference.getVisibleChars().length,
  );
  for (const [i, entry] of reference.getVisibleChars().entries()) {
    const other = scrambled.getVisibleChars()[i];
    assert.equal(other.no, entry.no);
    assert.equal(other.id, entry.id);
    assert.equal(other.value, entry.value);
  }
});
