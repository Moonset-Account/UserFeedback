import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  alternativeMatching,
  matchingDecomposition,
  maximumMatching,
  stronglyConnectedComponents,
} from '../src/matching.mjs';

// Deterministic PRNG so the randomized cross-check is reproducible.
function mulberry32(seed) {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function makeView(leftIds, rightIds, edges) {
  const adj = new Map(leftIds.map((id) => [id, []]));
  for (const [l, r] of edges) adj.get(l).push(r);
  return { batch: 'B', left: leftIds, right: rightIds, adj };
}

// Enumerate every injective left-perfect matching by backtracking.
// Returns array of Maps(account -> subject).
function bruteForceMatchings(view) {
  const results = [];
  const used = new Set();
  const current = new Map();

  function visit(i) {
    if (i === view.left.length) {
      results.push(new Map(current));
      return;
    }
    const account = view.left[i];
    for (const subject of view.adj.get(account) ?? []) {
      if (used.has(subject)) continue;
      used.add(subject);
      current.set(account, subject);
      visit(i + 1);
      current.delete(account);
      used.delete(subject);
    }
  }

  visit(0);
  return results;
}

// Independent brute-force forced-set computation for cross-checking.
function bruteForceForcedEdges(view) {
  const all = bruteForceMatchings(view);
  if (all.length === 0) return { all, forced: new Set() };
  const counts = new Map();
  for (const m of all) {
    for (const [account, subject] of m) {
      const key = `${account}->${subject}`;
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
  }
  const forced = new Set(
    [...counts].filter(([, n]) => n === all.length).map(([key]) => key),
  );
  return { all, forced };
}

function edgeSetOf(matching) {
  return new Set([...matching].map(([a, s]) => `${a}->${s}`));
}

test('stronglyConnectedComponents: known graph', () => {
  // 0 <-> 1 <-> 2 form one SCC; 2 -> 3 makes 3 a sink SCC.
  const nodes = [0, 1, 2, 3];
  const adj = new Map([
    [0, [1]],
    [1, [0, 2]],
    [2, [1, 3]],
    [3, []],
  ]);
  const componentOf = stronglyConnectedComponents(nodes, adj);
  assert.equal(componentOf.get(0), componentOf.get(1));
  assert.equal(componentOf.get(1), componentOf.get(2));
  assert.notEqual(componentOf.get(2), componentOf.get(3));
});

test('SCC forced-edge analysis matches brute force on random graphs', () => {
  const rand = mulberry32(20261208);
  const ITERATIONS = 300;

  for (let iter = 0; iter < ITERATIONS; iter += 1) {
    const nL = 1 + Math.floor(rand() * 5);
    const nR = nL + Math.floor(rand() * 3);
    const left = Array.from({ length: nL }, (_, i) => `a${i}`);
    const right = Array.from({ length: nR }, (_, i) => `s${i}`);

    const edges = [];
    for (const l of left) {
      for (const r of right) {
        if (rand() < 0.55) edges.push([l, r]);
      }
      // Guarantee at least one candidate per left vertex.
      if (!edges.some(([l2]) => l2 === l)) {
        edges.push([l, right[Math.floor(rand() * nR)]]);
      }
    }

    const view = makeView(left, right, edges);
    const all = bruteForceMatchings(view);
    const matching = maximumMatching(view);

    if (all.length === 0) {
      assert.ok(matching.size < nL, `iter ${iter}: infeasible graph reported as covered`);
      continue;
    }

    assert.equal(matching.size, nL, `iter ${iter}: maximum matching is not left-perfect`);
    assert.ok(edgeSetOf(all[0]).size === nL);

    // Forced edges: appear in every brute-force matching.
    const forcedCount = new Map();
    for (const m of all) {
      for (const key of edgeSetOf(m)) {
        forcedCount.set(key, (forcedCount.get(key) ?? 0) + 1);
      }
    }
    const bruteForced = new Set(
      [...forcedCount].filter(([, count]) => count === all.length).map(([key]) => key),
    );

    const decomposition = matchingDecomposition(view, matching);
    const libForced = new Set();
    for (const [account, subject] of matching) {
      if (decomposition.isForced(account, subject)) {
        libForced.add(`${account}->${subject}`);
      }
    }
    assert.deepEqual(libForced, bruteForced, `iter ${iter}: forced sets differ`);

    // The reported maximum matching itself must be one of the legal ones.
    assert.ok(
      all.some((m) => edgeSetOf(m).size === edgeSetOf(matching).size
        && [...edgeSetOf(m)].every((k) => edgeSetOf(matching).has(k))),
      `iter ${iter}: library matching is not a legal perfect matching`,
    );

    if (all.length > 1) {
      const second = alternativeMatching(view, matching, decomposition);
      assert.equal(second.size, nL, `iter ${iter}: alternative is not perfect`);
      const subjects = [...second.values()];
      assert.equal(new Set(subjects).size, subjects.length, `iter ${iter}: alternative reuses a subject`);
      for (const [account, subject] of second) {
        assert.ok(
          (view.adj.get(account) ?? []).includes(subject),
          `iter ${iter}: alternative uses a non-existent edge`,
        );
      }
      assert.notDeepEqual(
        edgeSetOf(second),
        edgeSetOf(matching),
        `iter ${iter}: ambiguous batch produced identical alternatives`,
      );
    }
  }
});

test('alternating-cycle ambiguity with an extra free subject', () => {
  // 2x2 cycle on s0/s1 plus isolated free subject s2. Two left-perfect
  // matchings exist; the free subject cannot absorb an account on its own,
  // ambiguity comes entirely from the alternating cycle.
  const view = makeView(
    ['a0', 'a1'],
    ['s0', 's1', 's2'],
    [['a0', 's0'], ['a0', 's1'], ['a1', 's0'], ['a1', 's1']],
  );
  const all = bruteForceMatchings(view);
  assert.equal(all.length, 2);
  const matching = maximumMatching(view);
  const decomposition = matchingDecomposition(view, matching);
  assert.equal(decomposition.isForced('a0', matching.get('a0')), false);
  assert.equal(decomposition.isForced('a1', matching.get('a1')), false);
  const second = alternativeMatching(view, matching, decomposition);
  assert.notDeepEqual(edgeSetOf(second), edgeSetOf(matching));
  assert.equal(second.size, 2);
});

test('isolated free subject does not manufacture ambiguity', () => {
  // s2 has no incident edges; the remaining graph has one matching only.
  const view = makeView(
    ['a0', 'a1'],
    ['s0', 's1', 's2'],
    [['a0', 's0'], ['a0', 's1'], ['a1', 's0']],
  );
  const all = bruteForceMatchings(view);
  assert.equal(all.length, 1);
  const matching = maximumMatching(view);
  const decomposition = matchingDecomposition(view, matching);
  assert.equal(decomposition.isForced('a1', 's0'), true);
  assert.equal(decomposition.isForced('a0', 's1'), true);
});

test('deterministic matching order across repeated runs', () => {
  const view = makeView(
    ['a0', 'a1'],
    ['s0', 's1'],
    [['a0', 's0'], ['a0', 's1'], ['a1', 's0'], ['a1', 's1']],
  );
  const m1 = maximumMatching(view);
  const m2 = maximumMatching(view);
  assert.deepEqual([...m1], [...m2]);
});
