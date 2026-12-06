import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  mod,
  isPrime,
  mulMod,
  evalPoly,
  normalizePoly,
  polyDegree,
  polyAdd,
  polyMul,
} from '../src/field.mjs';
import {
  E,
  createSpec,
  hashCanonical,
  deriveChallenge,
  createSeededChallengeSource,
  symbolicUnivariate,
  evalExpression,
} from '../src/index.mjs';

test('field helpers: modular reduction and primality', () => {
  assert.equal(mod(17, 5), 2);
  assert.equal(mod(-1, 5), 4);
  assert.equal(mod(-101, 101), 0);
  assert.equal(mod(101, 101), 0);
  assert.equal(mod(0, 2), 0);

  for (const p of [2, 3, 5, 7, 11, 13, 17, 23, 29, 101, 257]) {
    assert.equal(isPrime(p), true, `${p} should be prime`);
  }
  for (const c of [0, 1, 4, 9, 100, 102, 256]) {
    assert.equal(isPrime(c), false, `${c} should not be prime`);
  }
});

test('field helpers: modular multiplication matches BigInt reference', () => {
  assert.equal(mulMod(100, 100, 101), 1);
  assert.equal(mulMod(3, 99, 101), 95); // 297 mod 101
  const cases = [
    [123456, 654321, 99991],
    [2147483647, 2147483647, 2147483647],
    [987654321, 123456789, 1000003],
  ];
  for (const [a, b, p] of cases) {
    const expected = Number((BigInt(a) * BigInt(b)) % BigInt(p));
    assert.equal(mulMod(a, b, p), expected);
  }
});

test('polynomial helpers: canonicalization, degree and Horner evaluation', () => {
  assert.deepEqual(normalizePoly([1, 2, 0], 101), [1, 2]);
  assert.deepEqual(normalizePoly([0, 0, 0], 101), [0]);
  assert.deepEqual(normalizePoly([-1, 102], 101), [100, 1]); // -1 -> 100, 102 -> 1
  assert.equal(polyDegree([1, 2, 3]), 2);
  assert.equal(polyDegree([0]), -1); // [0] is the zero polynomial
  assert.equal(polyDegree([0, 0, 0]), -1);

  // 1 + 2X + 3X^2 at X=2 -> 17 over F_101; reduced over F_7 -> 3.
  assert.equal(evalPoly([1, 2, 3], 2, 101), 17);
  assert.equal(evalPoly([1, 2, 3], 2, 7), 3);
  assert.equal(evalPoly([7, 3], 0, 101), 7);
  assert.equal(evalPoly([7, 3], 1, 101), 10);
  assert.equal(evalPoly([2], 999, 13), 2);

  assert.deepEqual(polyAdd([1, 2], [3, 4], 101), [4, 6]);
  assert.deepEqual(polyAdd([100], [2], 101), [1]);
  assert.deepEqual(polyMul([0, 1], [0, 1], 101), [0, 0, 1]); // X * X
  assert.deepEqual(polyMul([1, 2], [3, 4], 101), [3, 10, 8]); // (1+2X)(3+4X)
});

test('expression AST: construction and direct evaluation', () => {
  const ast = E.add(E.mul(E.var('x'), E.var('y')), E.const(2));
  const spec = createSpec({ prime: 101, variables: ['x', 'y'], degreeBounds: [1, 1], expression: ast });
  assert.equal(evalExpression(spec.expression, { x: 3, y: 4 }, 101), 14); // 12 + 2
  assert.equal(evalExpression(E.const(-1), {}, 5), 4);
  assert.equal(evalExpression(E.mul(E.const(2), E.const(3)), {}, 7), 6);
});

test('symbolic univariate: partial evaluation yields exact round polynomial', () => {
  // P(x,y) = x*y + x + 3; fixing y=2 gives 2X + X + 3 = 3X + 3.
  const ast = E.add(E.mul(E.var('x'), E.var('y')), E.var('x'), E.const(3));
  const g = symbolicUnivariate(ast, 'x', { y: 2 }, 101);
  assert.deepEqual(g, [3, 3]);

  // Nested multiplication: (x + 1) * (x + 2) = x^2 + 3x + 2 over F_7.
  const quad = E.mul(E.add(E.var('x'), E.const(1)), E.add(E.var('x'), E.const(2)));
  const g2 = symbolicUnivariate(quad, 'x', {}, 7);
  assert.deepEqual(g2, [2, 3, 1]);

  // Target-independent variable bound to a field constant collapses.
  const g3 = symbolicUnivariate(E.var('y'), 'x', { y: 99 }, 101);
  assert.deepEqual(g3, [99]);

  assert.throws(
    () => symbolicUnivariate(E.var('z'), 'x', {}, 101),
    /unbound while symbolizing/,
  );
});

test('createSpec validates the agreement and canonicalizes it', () => {
  const ok = createSpec({
    prime: 2,
    variables: [],
    degreeBounds: [],
    expression: E.const(-5),
  });
  assert.equal(ok.prime, 2);
  assert.deepEqual(ok.variables, []);
  assert.deepEqual(ok.degreeBounds, []);
  assert.equal(ok.expression.value, 1); // -5 mod 2

  assert.throws(() => createSpec({ prime: 100, variables: ['x'], degreeBounds: [1], expression: E.var('x') }), /not a prime/);
  assert.throws(() => createSpec({ prime: 2.5, variables: ['x'], degreeBounds: [1], expression: E.var('x') }), /integer/);
  assert.throws(() => createSpec({ prime: 5, variables: ['x', 'x'], degreeBounds: [1, 1], expression: E.var('x') }), /unique/);
  assert.throws(() => createSpec({ prime: 5, variables: ['x-y'], degreeBounds: [1], expression: E.var('x-y') }), /must match/);
  assert.throws(() => createSpec({ prime: 5, variables: ['x'], degreeBounds: [1, 1], expression: E.var('x') }), /length/);
  assert.throws(() => createSpec({ prime: 5, variables: ['x'], degreeBounds: -1, expression: E.var('x') }), /integer >= 0/);
  assert.throws(() => createSpec({ prime: 5, variables: ['x'], degreeBounds: [0.5], expression: E.var('x') }), /integer >= 0/);
  assert.throws(
    () => createSpec({ prime: 5, variables: ['x'], degreeBounds: [1], expression: E.var('y') }),
    /unknown variable/,
  );
  assert.throws(
    () => createSpec({ prime: 5, variables: ['x'], degreeBounds: [1], expression: E.const(1.5) }),
    /safe integer/,
  );
  assert.throws(
    () => createSpec({ prime: 5, variables: ['x'], degreeBounds: [1], expression: { kind: 'sub', args: [] } }),
    /unknown expression kind/,
  );
  assert.throws(() => createSpec({ prime: 5, variables: ['x'], degreeBounds: [1], expression: null }), /object/);

  // A scalar degree bound expands to one bound per variable.
  const s = createSpec({ prime: 11, variables: ['a', 'b', 'c'], degreeBounds: 2, expression: E.const(0) });
  assert.deepEqual(s.degreeBounds, [2, 2, 2]);

  // Normalization is idempotent and the fingerprint is stable / key-order independent.
  const raw = { prime: 101, variables: ['x', 'y'], degreeBounds: [1, 1], expression: E.const(3) };
  const once = createSpec(raw);
  const twice = createSpec(once);
  assert.equal(twice.specHash, once.specHash);
  assert.equal(hashCanonical({ a: 1, b: [1, 2] }), hashCanonical({ b: [1, 2], a: 1 }));
  assert.match(once.specHash, /^[0-9a-f]{64}$/);
});

test('challenge stream: deterministic, in-field, round-separated', () => {
  const specHash = 'abc';
  const r1 = deriveChallenge({ prime: 101, seed: 's', specHash, round: 1 });
  const r1Again = deriveChallenge({ prime: 101, seed: 's', specHash, round: 1 });
  const r2 = deriveChallenge({ prime: 101, seed: 's', specHash, round: 2 });
  assert.equal(r1, r1Again);
  assert.ok(Number.isInteger(r1) && r1 >= 0 && r1 < 101);
  assert.ok(Number.isInteger(r2) && r2 >= 0 && r2 < 101);

  const source = createSeededChallengeSource({ prime: 5, seed: 'seed-x', specHash });
  const vec = [0, 1, 2, 3, 4].map(source);
  for (const r of vec) assert.ok(r >= 0 && r < 5);
  // Same parameters reproduce the same ordered vector.
  const source2 = createSeededChallengeSource({ prime: 5, seed: 'seed-x', specHash });
  assert.deepEqual([0, 1, 2, 3, 4].map(source2), vec);
});
