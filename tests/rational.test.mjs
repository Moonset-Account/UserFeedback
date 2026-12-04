import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  rat,
  add,
  sub,
  mul,
  scaleInt,
  negate,
  roundHalfEven,
  remainder,
  eq,
  ratToString,
} from '../src/rational.mjs';

test('rat normalizes signs, gcd and zero', () => {
  assert.deepEqual(rat(4, -6), { n: -2n, d: 3n });
  assert.deepEqual(rat(-3, -9), { n: 1n, d: 3n });
  assert.deepEqual(rat(0, 7), { n: 0n, d: 1n });
  assert.deepEqual(rat(10), { n: 10n, d: 1n });
  assert.throws(() => rat(1, 0), /denominator/);
});

test('exact arithmetic keeps fractions', () => {
  assert.deepEqual(add(rat(1, 3), rat(1, 6)), rat(1, 2));
  assert.deepEqual(sub(rat(5, 2), rat(1, 2)), rat(2));
  assert.deepEqual(mul(rat(3, 4), rat(2, 5)), rat(3, 10));
  assert.deepEqual(scaleInt(rat(2, 3), 7), rat(14, 3));
  assert.deepEqual(negate(rat(3, 4)), rat(-3, 4));
  assert.ok(eq(remainder(rat(7, 2)), rat(-1, 2))); // 7/2 rounds to 4
});

test('roundHalfEven: integer and ordinary fractions', () => {
  const cases = [
    [0, 1, 0n],
    [4, 1, 4n],
    [1, 4, 0n],
    [3, 4, 1n],
    [5, 3, 2n], // 1.666 -> 2
    [4, 3, 1n], // 1.333 -> 1
  ];
  for (const [n, d, want] of cases) {
    assert.equal(roundHalfEven(rat(n, d)), want, `${n}/${d}`);
  }
});

test('roundHalfEven: positive half goes to even', () => {
  assert.equal(roundHalfEven(rat(1, 2)), 0n); // 0 even
  assert.equal(roundHalfEven(rat(3, 2)), 2n); // 2 even, not 1
  assert.equal(roundHalfEven(rat(5, 2)), 2n); // 2 even
  assert.equal(roundHalfEven(rat(7, 2)), 4n); // 4 even
  assert.equal(roundHalfEven(rat(9, 2)), 4n);
  assert.equal(roundHalfEven(rat(11, 2)), 6n);
});

test('roundHalfEven: negative half goes to even (both sides of half)', () => {
  // -0.5 sits between -1 and 0 -> even neighbor 0
  assert.equal(roundHalfEven(rat(-1, 2)), 0n);
  // -1.5 between -2 and -1 -> even neighbor -2
  assert.equal(roundHalfEven(rat(-3, 2)), -2n);
  // -2.5 between -3 and -2 -> even neighbor -2
  assert.equal(roundHalfEven(rat(-5, 2)), -2n);
  // -3.5 between -4 and -3 -> even neighbor -4
  assert.equal(roundHalfEven(rat(-7, 2)), -4n);
  // ordinary negative fractions, not on a half
  assert.equal(roundHalfEven(rat(-1, 4)), 0n);
  assert.equal(roundHalfEven(rat(-3, 4)), -1n);
  assert.equal(roundHalfEven(rat(-4, 3)), -1n);
  assert.equal(roundHalfEven(rat(-5, 3)), -2n);
});

test('remainder sign follows the exact value and feeds carry-over', () => {
  // 1/2 rounds to 0 -> remainder +1/2; adding another 1/2 reaches exactly 1
  let acc = rat(1, 2);
  assert.deepEqual(remainder(acc), rat(1, 2));
  acc = add(acc, rat(1, 2));
  assert.equal(roundHalfEven(acc), 1n);
  assert.deepEqual(remainder(acc), rat(0));

  // negative side: -1/2 rounds to 0 -> remainder -1/2
  acc = rat(-1, 2);
  assert.deepEqual(remainder(acc), rat(-1, 2));
  assert.equal(roundHalfEven(acc), 0n);
  acc = add(acc, rat(-1, 2));
  assert.equal(roundHalfEven(acc), -1n);
});

test('ratToString renders integers without denominator', () => {
  assert.equal(ratToString(rat(3, 2)), '3/2');
  assert.equal(ratToString(rat(-4)), '-4');
  assert.equal(ratToString(rat(0)), '0');
});
