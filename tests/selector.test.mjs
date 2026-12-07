import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import {
  selectHiding,
  validateCompletion,
  enumerateFeasibleCompletions,
} from '../src/index.js';

const edge = (id, source, target, extra = {}) => ({ id, source, target, ...extra });

// ---------------------------------------------------------------------------
// 1. Single protected edge: reversing it alone violates the in-degree ranges;
//    a helper edge must be hidden together with it. Cheapest solution hides
//    exactly those two edges.
//    Graph: e1 a->b (protected), e2 b->c (hideable helper), e3 b->c (fixed).
//    Original indegrees (a,b,c) = (0,1,2); reversing e1 alone drops b to 0;
//    reversing e1 and e2 together yields (1,1,1), feasible.
// ---------------------------------------------------------------------------
describe('single protected edge with helper', () => {
  const input = {
    nodes: ['a', 'b', 'c'],
    edges: [
      edge('e1', 'a', 'b', { hideable: true, protected: true, cost: 1 }),
      edge('e2', 'b', 'c', { hideable: true, cost: 10 }),
      edge('e3', 'b', 'c'),
    ],
    indegreeBounds: {
      a: { min: 0, max: 1 },
      b: { min: 1, max: 1 },
      c: { min: 1, max: 2 },
    },
    acyclicEdgeIds: [],
  };

  test('returns the minimum cost hiding set and both orientations', () => {
    const result = selectHiding(input);
    assert.equal(result.status, 'optimal');
    // Reversing e1 alone drops b's in-degree to 0, so the expensive helper
    // e2 (cost 10) has to be hidden and reversed as well: total cost 11.
    assert.equal(result.cost, 11);
    assert.deepEqual(result.hiddenEdgeIds.sort(), ['e1', 'e2']);
    assert.equal(result.enumeration.masksEvaluated, 4);

    const [amb] = result.protectedAmbiguity;
    assert.equal(amb.edgeId, 'e1');
    assert.equal(amb.forward.completion.e1.from, 'a');
    assert.equal(amb.forward.completion.e1.to, 'b');
    assert.equal(amb.forward.completion.e1.reversed, false);
    assert.equal(amb.reverse.completion.e1.from, 'b');
    assert.equal(amb.reverse.completion.e1.to, 'a');
    assert.equal(amb.reverse.completion.e1.reversed, true);

    for (const witness of [amb.forward, amb.reverse]) {
      const verdict = validateCompletion(input, witness.completion);
      assert.equal(verdict.ok, true, JSON.stringify(verdict.violations));
    }
  });

  test('the raw orientation mask of every witness only flips hidden edges', () => {
    const result = selectHiding(input);
    for (const amb of result.protectedAmbiguity) {
      for (const side of ['forward', 'reverse']) {
        assert.equal(amb[side].mask & ~result.hiddenMask, 0);
      }
    }
  });
});

// ---------------------------------------------------------------------------
// 2. Two parallel protected edges: each side of each protected edge is
//    realizable, but there is no single completion satisfying both reversed
//    at once. The selector must still accept the case (different completions).
// ---------------------------------------------------------------------------
describe('multiple protected edges with different completions', () => {
  const input = {
    nodes: ['a', 'b'],
    edges: [
      edge('e1', 'a', 'b', { hideable: true, protected: true, cost: 5 }),
      edge('e2', 'a', 'b', { hideable: true, protected: true, cost: 7 }),
    ],
    indegreeBounds: {
      a: { min: 0, max: 1 },
      b: { min: 1, max: 2 },
    },
    acyclicEdgeIds: [],
  };

  test('both protected edges get forward and reverse witnesses', () => {
    const result = selectHiding(input);
    assert.equal(result.status, 'optimal');
    assert.equal(result.cost, 12);
    assert.deepEqual(result.hiddenEdgeIds.sort(), ['e1', 'e2']);
    assert.equal(result.feasibleCompletionCount, 3); // masks 00, 01 and 11

    for (const amb of result.protectedAmbiguity) {
      const f = validateCompletion(input, amb.forward.completion);
      const r = validateCompletion(input, amb.reverse.completion);
      assert.equal(f.ok, true);
      assert.equal(r.ok, true);
      assert.notEqual(
        amb.forward.completion[amb.edgeId].from,
        amb.reverse.completion[amb.edgeId].from,
      );
    }

    // No completion reverses both edges at the same time: assert explicitly
    // that the two reverse witnesses come from distinct masks.
    const masks = result.protectedAmbiguity.map((a) => a.reverse.mask);
    assert.equal(new Set(masks).size, 2);
  });
});

// ---------------------------------------------------------------------------
// 3. A non-protected helper edge must be paid for. Reversing the protected
//    edge alone violates the tight ranges; hiding one extra parallel edge
//    and reversing it restores feasibility.
//    Graph: e1 a->b (protected, hideable), e2 b->a (helper, hideable),
//           e3 b->a (fixed). Original indegrees a=2, b=1 within [1,2].
// ---------------------------------------------------------------------------
describe('helper edge cost trade-off', () => {
  const input = {
    nodes: ['a', 'b'],
    edges: [
      edge('e1', 'a', 'b', { hideable: true, protected: true, cost: 1 }),
      edge('e2', 'b', 'a', { hideable: true, cost: 2 }),
      edge('e3', 'b', 'a'),
    ],
    indegreeBounds: {
      a: { min: 1, max: 2 },
      b: { min: 1, max: 2 },
    },
    acyclicEdgeIds: [],
  };

  test('hiding the protected edge alone is rejected; helper is included', () => {
    const result = selectHiding(input);
    assert.equal(result.status, 'optimal');
    assert.deepEqual(result.hiddenEdgeIds.sort(), ['e1', 'e2']);
    assert.equal(result.cost, 3);
    for (const amb of result.protectedAmbiguity) {
      assert.equal(validateCompletion(input, amb.forward.completion).ok, true);
      assert.equal(validateCompletion(input, amb.reverse.completion).ok, true);
    }
  });
});

// ---------------------------------------------------------------------------
// 4. Acyclic requirement pins the protected edge: no reverse completion
//    exists under any hiding set.
// ---------------------------------------------------------------------------
describe('acyclic constraint forbids reversal', () => {
  const input = {
    nodes: ['a', 'b', 'c'],
    edges: [
      edge('e1', 'a', 'b', { hideable: true, protected: true, cost: 1 }),
      edge('e2', 'a', 'c'),
      edge('e3', 'c', 'b'),
    ],
    indegreeBounds: {
      a: { min: 0, max: 3 },
      b: { min: 0, max: 3 },
      c: { min: 0, max: 3 },
    },
    acyclicEdgeIds: ['e1', 'e2', 'e3'],
  };

  test('reports infeasible with per-edge diagnostics', () => {
    const result = selectHiding(input);
    assert.equal(result.status, 'infeasible');
    assert.equal(result.reason, 'no-feasible-hiding-set');
    assert.equal(result.diagnostics[0].edgeId, 'e1');
    assert.equal(result.diagnostics[0].forwardCompletionExists, true);
    assert.equal(result.diagnostics[0].reverseCompletionExists, false);
  });
});

// ---------------------------------------------------------------------------
// 5./6. The unmodified graph violates the publication constraints.
// ---------------------------------------------------------------------------
describe('original graph violations are reported separately', () => {
  test('in-degree bound violation', () => {
    const result = selectHiding({
      nodes: ['a', 'b'],
      edges: [edge('e1', 'a', 'b')],
      indegreeBounds: { a: { min: 0, max: 0 }, b: { min: 0, max: 0 } },
      acyclicEdgeIds: [],
    });
    assert.equal(result.status, 'original-infeasible');
    assert.equal(result.violations[0].kind, 'indegree');
    assert.equal(result.violations[0].node, 'b');
    assert.equal(result.violations[0].indegree, 1);
  });

  test('cycle among the acyclic-required edges', () => {
    const result = selectHiding({
      nodes: ['a', 'b'],
      edges: [edge('e1', 'a', 'b'), edge('e2', 'b', 'a')],
      indegreeBounds: {},
      acyclicEdgeIds: ['e1', 'e2'],
    });
    assert.equal(result.status, 'original-infeasible');
    const cycle = result.violations.find((v) => v.kind === 'cycle');
    assert.ok(cycle);
    assert.deepEqual(cycle.edgeIds.sort(), ['e1', 'e2']);
  });

  test('self-loop on a required-acyclic edge is a cycle', () => {
    const result = selectHiding({
      nodes: ['a'],
      edges: [edge('e1', 'a', 'a')],
      indegreeBounds: { a: { min: 0, max: 2 } },
      acyclicEdgeIds: ['e1'],
    });
    assert.equal(result.status, 'original-infeasible');
    assert.equal(result.violations[0].kind, 'cycle');
  });
});

// ---------------------------------------------------------------------------
// 7. A protected edge that cannot be hidden can never be ambiguous.
// ---------------------------------------------------------------------------
test('protected edge outside the hideable set is rejected', () => {
  const result = selectHiding({
    nodes: ['a', 'b'],
    edges: [
      edge('e1', 'a', 'b', { protected: true }),
      edge('e2', 'b', 'a', { hideable: true, cost: 1 }),
    ],
    indegreeBounds: {
      a: { min: 0, max: 1 },
      b: { min: 0, max: 1 },
    },
    acyclicEdgeIds: [],
  });
  assert.equal(result.status, 'infeasible');
  assert.equal(result.reason, 'protected-edge-not-hideable');
  assert.equal(result.edgeId, 'e1');
});

// ---------------------------------------------------------------------------
// 8. Nothing to protect: the empty, zero-cost hiding set is optimal.
// ---------------------------------------------------------------------------
test('no protected edges yields the empty hiding set', () => {
  const result = selectHiding({
    nodes: ['a', 'b'],
    edges: [edge('e1', 'a', 'b', { hideable: true, cost: 9 })],
    indegreeBounds: { a: { min: 0, max: 1 }, b: { min: 1, max: 1 } },
    acyclicEdgeIds: [],
  });
  assert.equal(result.status, 'optimal');
  assert.equal(result.cost, 0);
  assert.deepEqual(result.hiddenEdgeIds, []);
  assert.deepEqual(result.protectedAmbiguity, []);
});

// ---------------------------------------------------------------------------
// 9. Upper limit: 14 hideable edges, full enumeration of 2^14 masks.
// ---------------------------------------------------------------------------
test('fourteen hideable edges enumerate all 16384 masks', () => {
  const edges = Array.from({ length: 14 }, (_, i) =>
    edge(`e${i}`, 'a', 'b', { hideable: true, protected: true, cost: i + 1 }));
  const input = {
    nodes: ['a', 'b'],
    edges,
    indegreeBounds: { a: { min: 0, max: 1 }, b: { min: 13, max: 14 } },
    acyclicEdgeIds: [],
  };
  const result = selectHiding(input);
  assert.equal(result.status, 'optimal');
  assert.equal(result.enumeration.masksEvaluated, 16384);
  assert.equal(result.enumeration.hideableEdgeCount, 14);
  assert.equal(result.feasibleCompletionCount, 15); // mask 0 plus 14 single reversals
  assert.equal(result.hiddenEdgeIds.length, 14);
  assert.equal(result.cost, (14 * 15) / 2);
  for (const amb of result.protectedAmbiguity) {
    assert.equal(validateCompletion(input, amb.forward.completion).ok, true);
    assert.equal(validateCompletion(input, amb.reverse.completion).ok, true);
  }
  assert.equal(enumerateFeasibleCompletions(input).length, 15);
});

// ---------------------------------------------------------------------------
// 10. The verifier independently rejects a tampered witness.
// ---------------------------------------------------------------------------
test('validateCompletion detects a tampered completion', () => {
  const input = {
    nodes: ['a', 'b', 'c'],
    edges: [
      edge('e1', 'a', 'b', { hideable: true, protected: true, cost: 1 }),
      edge('e2', 'b', 'c', { hideable: true, cost: 10 }),
      edge('e3', 'b', 'c'),
    ],
    indegreeBounds: {
      a: { min: 0, max: 1 },
      b: { min: 1, max: 1 },
      c: { min: 1, max: 2 },
    },
    acyclicEdgeIds: [],
  };
  const result = selectHiding(input);
  assert.equal(result.status, 'optimal');
  assert.equal(result.status, 'optimal');
  const tampered = structuredClone(result.protectedAmbiguity[0].forward.completion);
  tampered.e2 = { from: 'c', to: 'b', reversed: true }; // c loses an in-edge
  const verdict = validateCompletion(input, tampered);
  assert.equal(verdict.ok, false);
  assert.ok(verdict.violations.some((v) => v.kind === 'indegree'));

  const badEndpoint = structuredClone(tampered);
  badEndpoint.e1 = { from: 'c', to: 'c' };
  assert.equal(validateCompletion(input, badEndpoint).ok, false);

  const incomplete = structuredClone(tampered);
  delete incomplete.e1;
  assert.equal(validateCompletion(input, incomplete).ok, false);
});

// ---------------------------------------------------------------------------
// 11. Randomized cross-check: an independent brute force recomputes the
//     optimum and re-audits every witness. Deterministic LCG, no randomness
//     source outside the test itself.
// ---------------------------------------------------------------------------
test('randomized instances match an independent brute force', () => {
  let seed = 0x1234abcd;
  const rand = () => {
    seed = (seed * 1103515245 + 12345) & 0x7fffffff;
    return seed / 0x7fffffff;
  };
  const pick = (arr) => arr[Math.floor(rand() * arr.length)];

  for (let iteration = 0; iteration < 60; iteration++) {
    const nodes = ['a', 'b', 'c', 'd'].slice(0, 2 + Math.floor(rand() * 3));
    const edgeCount = 2 + Math.floor(rand() * 4);
    const edges = [];
    const ids = new Set();
    for (let i = 0; i < edgeCount; i++) {
      let id = `r${i}`;
      while (ids.has(id)) id = `${id}x`;
      ids.add(id);
      const source = pick(nodes);
      let target = pick(nodes);
      if (source === target && rand() < 0.7) {
        target = pick(nodes.filter((n) => n !== source));
      }
      const hideable = rand() < 0.7;
      edges.push(edge(id, source, target, hideable
        ? { hideable: true, cost: Math.floor(rand() * 5), protected: rand() < 0.5 }
        : {}));
    }
    const bounds = {};
    for (const n of nodes) {
      const min = Math.floor(rand() * 2);
      const max = min + Math.floor(rand() * 3);
      bounds[n] = { min, max };
    }
    const acyclicEdgeIds = edges.filter(() => rand() < 0.4).map((e) => e.id);
    const input = { nodes, edges, indegreeBounds: bounds, acyclicEdgeIds };
    const result = selectHiding(input);

    const hideable = edges.filter((e) => e.hideable);
    const H = hideable.length;
    const index = new Map(hideable.map((e, i) => [e.id, i]));
    const allMasks = Array.from({ length: 2 ** H }, (_, m) => m);
    const completionFor = (mask) => {
      const completion = {};
      for (const e of edges) {
        if (!e.hideable) {
          completion[e.id] = { from: e.source, to: e.target };
        } else if (mask & (1 << index.get(e.id))) {
          completion[e.id] = { from: e.target, to: e.source };
        } else {
          completion[e.id] = { from: e.source, to: e.target };
        }
      }
      return completion;
    };
    const feasible = allMasks.filter((m) => validateCompletion(input, completionFor(m)).ok);
    const originalOk = validateCompletion(input, completionFor(0)).ok;

    if (!originalOk) {
      assert.equal(result.status, 'original-infeasible');
      continue;
    }
    if (edges.some((e) => e.protected && !e.hideable)) {
      assert.equal(result.status, 'infeasible');
      assert.equal(result.reason, 'protected-edge-not-hideable');
      continue;
    }
    const protectedEdges = edges.filter((e) => e.protected);
    const mandatory = protectedEdges.reduce((acc, e) => acc | (1 << index.get(e.id)), 0);

    // Independent exhaustive search over every candidate hiding set.
    let expected = null;
    for (let s = 0; s < 2 ** H; s++) {
      if ((s & mandatory) !== mandatory) continue;
      const sub = feasible.filter((m) => (m & s) === m);
      const good = protectedEdges.every((e) => {
        const bit = 1 << index.get(e.id);
        return sub.some((m) => (m & bit) === 0) && sub.some((m) => (m & bit) !== 0);
      });
      if (!good) continue;
      const cost = hideable.reduce(
        (sum, e) => sum + ((s & (1 << index.get(e.id))) ? e.cost : 0), 0);
      const count = [...s.toString(2)].filter((c) => c === '1').length;
      if (expected === null || cost < expected.cost
        || (cost === expected.cost && count < expected.count)
        || (cost === expected.cost && count === expected.count && s < expected.s)) {
        expected = { s, cost, count };
      }
    }
    if (expected === null) {
      assert.equal(result.status, 'infeasible');
      assert.equal(result.reason, 'no-feasible-hiding-set');
    } else {
      assert.equal(result.status, 'optimal', JSON.stringify(input));
      assert.equal(result.cost, expected.cost);
      assert.equal(result.hiddenMask, expected.s);
      assert.equal(result.feasibleCompletionCount, feasible.length);
      for (const amb of result.protectedAmbiguity) {
        for (const side of ['forward', 'reverse']) {
          const verdict = validateCompletion(input, amb[side].completion);
          assert.equal(verdict.ok, true, JSON.stringify(verdict.violations));
          assert.equal(amb[side].mask & ~expected.s, 0);
        }
      }
    }
  }
});

// ---------------------------------------------------------------------------
// 12. Structural input validation.
// ---------------------------------------------------------------------------
describe('malformed input is rejected with a thrown error', () => {
  const base = { nodes: ['a'], edges: [], indegreeBounds: {}, acyclicEdgeIds: [] };
  test('unknown node reference', () => {
    assert.throws(() => selectHiding({ ...base, edges: [edge('e1', 'a', 'z')] }), /unknown endpoint/);
  });
  test('duplicate edge id', () => {
    assert.throws(() => selectHiding({
      ...base,
      nodes: ['a', 'b'],
      edges: [edge('e1', 'a', 'b'), edge('e1', 'b', 'a')],
    }), /duplicate edge id/);
  });
  test('acyclic reference to missing edge', () => {
    assert.throws(() => selectHiding({ ...base, acyclicEdgeIds: ['ghost'] }), /unknown edge/);
  });
  test('more than fourteen hideable edges', () => {
    const edges = Array.from({ length: 15 }, (_, i) =>
      edge(`e${i}`, 'a', 'a', { hideable: true, cost: 1 }));
    assert.throws(() => selectHiding({
      ...base,
      nodes: ['a', 'b'],
      edges: edges.map((e) => ({ ...e, source: 'a', target: 'b' })),
      indegreeBounds: { a: { min: 0, max: 15 }, b: { min: 0, max: 15 } },
    }), /at most 14/);
  });
});

// ---------------------------------------------------------------------------
// 13. In-degree ranges are inclusive on both ends.
// ---------------------------------------------------------------------------
test('in-degree exactly at min and max is accepted', () => {
  const result = selectHiding({
    nodes: ['a', 'b'],
    edges: [edge('e1', 'a', 'b')],
    indegreeBounds: { a: { min: 0, max: 0 }, b: { min: 1, max: 1 } },
    acyclicEdgeIds: [],
  });
  assert.equal(result.status, 'optimal');
  assert.equal(result.cost, 0);
});

// ---------------------------------------------------------------------------
// 14. Deterministic tie-break. Hiding e1 alone never admits a reverse
//     completion (a would exceed its maximum in-degree); pairing e1 with
//     either of two identical-cost helpers works. The two winning sets have
//     equal cost and equal cardinality, so the smaller numeric mask wins.
//     Initial degrees (a,b) = (1,2); ranges a:[1,2], b:[1,2].
// ---------------------------------------------------------------------------
test('two equal-cost eligible helper sets resolve to the smaller mask', () => {
  const input = {
    nodes: ['a', 'b'],
    edges: [
      edge('e1', 'a', 'b', { hideable: true, protected: true, cost: 1 }),
      edge('h2', 'b', 'a', { hideable: true, cost: 4 }),
      edge('h3', 'b', 'a', { hideable: true, cost: 4 }),
      edge('f4', 'a', 'b'),
    ],
    indegreeBounds: {
      a: { min: 1, max: 2 },
      b: { min: 1, max: 2 },
    },
    acyclicEdgeIds: [],
  };
  const result = selectHiding(input);
  assert.equal(result.status, 'optimal');
  assert.equal(result.cost, 5);
  assert.equal(result.hiddenEdgeIds.length, 2);
  assert.ok(result.hiddenEdgeIds.includes('e1'));
  // {e1,h2} = mask 0b011 = 3 vs {e1,h3} = mask 0b101 = 5; smaller mask wins.
  assert.equal(result.hiddenMask, 3);
  assert.deepEqual(result.hiddenEdgeIds, ['e1', 'h2']);
  for (const amb of result.protectedAmbiguity) {
    assert.equal(validateCompletion(input, amb.forward.completion).ok, true);
    assert.equal(validateCompletion(input, amb.reverse.completion).ok, true);
  }
});
