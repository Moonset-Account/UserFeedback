// Shared synthetic fixtures and an independent brute-force oracle for tests.
// Everything here is local synthetic data; no network or real accounts.

import { E, createSpec } from '../src/index.mjs';

/** Hand-computed two-variable instance: P(x,y) = xy + x + y + 3 over F_101. */
export function demoSpec() {
  return createSpec({
    prime: 101,
    variables: ['x', 'y'],
    degreeBounds: [1, 1],
    expression: E.add(
      E.mul(E.var('x'), E.var('y')),
      E.var('x'),
      E.var('y'),
      E.const(3),
    ),
  });
}

/** P(x) = x over F_5, bound 1. True Boolean sum = 1. */
export function linearXSpec() {
  return createSpec({
    prime: 5,
    variables: ['x'],
    degreeBounds: [1],
    expression: E.var('x'),
  });
}

/** P(x) = x^2 + 2x + 1 = (x+1)^2 over F_7, bound 2. True sum = 1 + 4 = 5. */
export function squareSpec() {
  return createSpec({
    prime: 7,
    variables: ['x'],
    degreeBounds: [2],
    expression: E.add(
      E.mul(E.var('x'), E.var('x')),
      E.mul(E.const(2), E.var('x')),
      E.const(1),
    ),
  });
}

/** Zero-variable constant instance (boundary: protocol has zero rounds). */
export function constantSpec(value = 7, prime = 13) {
  return createSpec({
    prime,
    variables: [],
    degreeBounds: [],
    expression: E.const(value),
  });
}

/** Same demo polynomial over F_2 (prime boundary), constants reduced. */
export function p2Spec() {
  return createSpec({
    prime: 2,
    variables: ['x', 'y'],
    degreeBounds: [1, 1],
    expression: E.add(
      E.mul(E.var('x'), E.var('y')),
      E.var('x'),
      E.var('y'),
      E.const(1),
    ),
  });
}

/** Second session with a different prime and variable order (merge tests). */
export function otherSessionSpec() {
  return createSpec({
    prime: 7,
    variables: ['a', 'b'],
    degreeBounds: [1, 1],
    expression: E.add(E.mul(E.var('a'), E.var('b')), E.const(1)),
  });
}

/** Deep JSON clone (transcripts are plain JSON-safe data). */
export function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

/**
 * Independent brute-force reference sum, written separately from the library
 * prover: enumerate the Boolean cube and evaluate the raw AST with a local
 * recursive walker. Only used as a test oracle.
 */
export function bruteForceClaim(spec) {
  const p = spec.prime;
  const evalNode = (node, env) => {
    if (node.kind === 'const') {
      const r = node.value % p;
      return r < 0 ? r + p : r;
    }
    if (node.kind === 'var') {
      return env[node.name] % p;
    }
    if (node.kind === 'add') {
      return node.args.reduce((acc, child) => (acc + evalNode(child, env)) % p, 0);
    }
    if (node.kind === 'mul') {
      return node.args.reduce((acc, child) => (acc * evalNode(child, env)) % p, 1);
    }
    throw new Error(`unknown node ${node.kind}`);
  };
  const n = spec.variables.length;
  let sum = 0;
  for (let mask = 0; mask < 1 << n; mask += 1) {
    const env = {};
    spec.variables.forEach((name, j) => {
      env[name] = (mask >> j) & 1;
    });
    sum = (sum + evalNode(spec.expression, env)) % p;
  }
  return sum;
}

/** Syntactic per-variable degree upper bound of an AST (max for add, sum for mul). */
export function syntacticDegreeBounds(node, variables) {
  const deg = Object.fromEntries(variables.map((v) => [v, 0]));
  const walk = (n) => {
    if (n.kind === 'const') return variables.map(() => 0);
    if (n.kind === 'var') {
      return variables.map((v) => (v === n.name ? 1 : 0));
    }
    if (n.kind === 'add') {
      const acc = variables.map(() => 0);
      for (const child of n.args) {
        const d = walk(child);
        d.forEach((x, i) => { acc[i] = Math.max(acc[i], x); });
      }
      return acc;
    }
    // mul
    const acc = variables.map(() => 0);
    for (const child of n.args) {
      const d = walk(child);
      d.forEach((x, i) => { acc[i] += x; });
    }
    return acc;
  };
  return walk(node);
}

/** Deterministic small PRNG (mulberry32) for reproducible property tests. */
export function rng(seed) {
  let a = seed >>> 0;
  return function next() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Build a random +/* expression tree with bounded depth and width. */
export function randomExpression(rand, variables, depth = 3) {
  const roll = rand();
  if (depth <= 0 || roll < 0.35) {
    if (rand() < 0.55 && variables.length > 0) {
      return E.var(variables[Math.floor(rand() * variables.length)]);
    }
    const choices = [-3, -1, 0, 1, 2, 3, 4, 6];
    return E.const(choices[Math.floor(rand() * choices.length)]);
  }
  const kind = rand() < 0.5 ? 'add' : 'mul';
  const width = 2 + Math.floor(rand() * 2); // 2..3 children
  const args = Array.from({ length: width }, () => randomExpression(rand, variables, depth - 1));
  return kind === 'add' ? E.add(...args) : E.mul(...args);
}
