import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  aggregateFromValues,
  bruteForceSummary,
  compareCandidates,
  concatStates,
  stateToSummary,
  summarize,
} from '../src/index.js';

function mulberry32(seed) {
  return function random() {
    let t = seed += 0x6D2B79F5;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function randomSequence(rng, length) {
  const values = [];
  for (let i = 0; i < length; i += 1) {
    const choice = rng();
    if (choice < 0.25) values.push(-Math.floor(rng() * 20) - 1);
    else if (choice < 0.75) values.push(Math.floor(rng() * 20) - 5);
    else values.push(0);
  }
  return values;
}

function assertSameSummary(actual, expected) {
  assert.equal(actual.length, expected.length);
  assert.equal(actual.sum, expected.sum);
  if (expected.best === null) {
    assert.equal(actual.best, null);
    return;
  }
  assert.ok(actual.best, 'expected a best segment');
  assert.equal(actual.best.sum, expected.best.sum);
  assert.equal(actual.best.start, expected.best.start);
  assert.equal(actual.best.end, expected.best.end);
  assert.equal(actual.best.length, expected.best.length);
}

test('summarizes length, sum, and non-empty best segment with position', () => {
  const result = summarize([1, -2, 3, 4, -5, 6]);
  assert.equal(result.length, 6);
  assert.equal(result.sum, 7n);
  // 3 + 4 - 5 + 6 = 8 at [2, 6).
  assert.deepEqual(result.best, {
    sum: 8n,
    start: 2,
    end: 6,
    length: 4,
  });
});

test('empty sequence has zero sum and no non-empty best segment', () => {
  const result = summarize([]);
  assert.deepEqual(result, { length: 0, sum: 0n, best: null });
});

test('all-negative sequences choose the least-negative single sample', () => {
  const result = summarize([-3, -1, -2]);
  assert.deepEqual(result.best, { sum: -1n, start: 1, end: 2, length: 1 });
});

test('tie is resolved by earliest start and then shortest length', () => {
  const tiedStarts = summarize([2, -100, 2]);
  assert.deepEqual(tiedStarts.best, { sum: 2n, start: 0, end: 1, length: 1 });

  // At start 0, [1] and [1, 0] both sum to 1; shortest wins. The zero
  // extension does not increase the sum, and there is no later positive sample.
  const shortestSameStart = summarize([1, 0]);
  assert.deepEqual(shortestSameStart.best, { sum: 1n, start: 0, end: 1, length: 1 });

  const longerZeroExtension = summarize([1, 0, 0]);
  assert.deepEqual(longerZeroExtension.best, { sum: 1n, start: 0, end: 1, length: 1 });
});

test('reversal changes which tied segment wins because earliest reversed start differs', () => {
  const forward = [5, -100, -100, 5, -100];
  const forwardResult = summarize(forward);
  assert.deepEqual(forwardResult.best, { sum: 5n, start: 0, end: 1, length: 1 });

  const reversed = [...forward].reverse();
  const reversedResult = summarize(reversed);
  // Original right-hand winner is at original [3, 4); after reversal it is
  // [1, 2). Naively moving the forward winner would place it at [4, 5).
  assert.deepEqual(reversed, [-100, 5, -100, -100, 5]);
  assert.deepEqual(reversedResult.best, { sum: 5n, start: 1, end: 2, length: 1 });
});

test('cross-boundary concatenation can produce the optimal segment', () => {
  const result = summarize([-1, 5, 4, -10]);
  assert.deepEqual(result.best, { sum: 9n, start: 1, end: 3, length: 2 });
});

test('supports arbitrary-precision integer sums without Number loss', () => {
  const big = 2n ** 63n;
  const result = summarize([big, big]);
  assert.equal(result.sum, 2n ** 64n);
  assert.deepEqual(result.best, { sum: 2n ** 64n, start: 0, end: 2, length: 2 });
});

test('candidate comparator implements the specified lexicographic tie order', () => {
  const a = { sum: 10n, start: 2, length: 3 };
  const b = { sum: 10n, start: 1, length: 9 };
  assert.equal(compareCandidates(a, b), -1); // b has earlier start and is preferred
  assert.equal(compareCandidates(b, a), 1);
  const c = { sum: 10n, start: 1, length: 2 };
  assert.equal(compareCandidates(b, c), -1); // same start, shorter c preferred
  const d = { sum: 11n, start: 9, length: 1 };
  assert.equal(compareCandidates(d, a), 1); // larger sum wins despite later start
});

test('fold monoid matches brute force for many random sequences and splits', () => {
  const rng = mulberry32(20261208);
  for (let iteration = 0; iteration < 400; iteration += 1) {
    const length = Math.floor(rng() * 35);
    const values = randomSequence(rng, length);
    const expected = bruteForceSummary(values);
    const actual = summarize(values);
    assertSameSummary(actual, expected);

    if (length > 0) {
      const split = Math.floor(rng() * (length + 1));
      const left = aggregateFromValues(values.slice(0, split));
      const right = aggregateFromValues(values.slice(split));
      const combined = concatStates(left, right);
      assertSameSummary(stateToSummary(combined), expected);

      const reversedExpected = bruteForceSummary([...values].reverse());
      assertSameSummary(summarize([...values].reverse()), reversedExpected);
    }
  }
});

test('exhaustively checks all short ternary sequences and their reversals', () => {
  const alphabet = [-1, 0, 1];
  for (let length = 0; length <= 7; length += 1) {
    const count = 3 ** length;
    for (let code = 0; code < count; code += 1) {
      const values = [];
      let remaining = code;
      for (let position = 0; position < length; position += 1) {
        values.push(alphabet[remaining % 3]);
        remaining = Math.floor(remaining / 3);
      }
      assertSameSummary(summarize(values), bruteForceSummary(values));
      const reversed = [...values].reverse();
      assertSameSummary(summarize(reversed), bruteForceSummary(reversed));
    }
  }
});

test('invalid samples are rejected with clear errors', () => {
  assert.throws(() => summarize([1.5]), /integer/);
  assert.throws(() => summarize([Number.MAX_SAFE_INTEGER + 1]), /safe Number/);
  assert.throws(() => summarize('not-an-array'), /array/);
});
