import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { solveMulticastTree } from '../src/index.js';
import { solveBruteForce } from '../src/reference.js';
import {
  mulberry32,
  randomTreeRequest,
  assertHierarchyAndAccounting,
  simulateEdgeReassembly,
  syntheticFrame,
} from './helpers.mjs';

describe('random small trees: DP vs exhaustive oracle', () => {
  const seeds = [];
  for (let seed = 1; seed <= 120; seed += 1) seeds.push(seed * 7919 + 17);

  for (const seed of seeds) {
    test(`seed ${seed}: optimum cost and plan validity`, () => {
      const rng = mulberry32(seed);
      const request = randomTreeRequest(rng);

      const result = solveMulticastTree(request);
      const brute = solveBruteForce(request);

      assert.equal(
        result.totalCost,
        brute.totalCost,
        `seed ${seed}: DP ${result.totalCost} != brute ${brute.totalCost} `
        + `(N=${request.frame.size}, H=${request.frame.headerSize}, A=${request.frame.alignment}, `
        + `edges=${request.tree.edges.map((e) => `${e.from}->${e.to}:c${e.maxPayload}/w${e.weight}`).join(' ')})`,
      );

      // The DP plan must satisfy every structural rule and accounting identity.
      const { byId } = assertHierarchyAndAccounting(result, request);

      // Every receiver leaf reconstructs the synthetic frame via wire simulation.
      const frame = syntheticFrame(request.frame.size, seed);
      const receiverNodes = request.tree.receivers;
      const incomingOf = new Map();
      for (const e of request.tree.edges) incomingOf.set(e.to, e.id);
      for (const recv of receiverNodes) {
        const edgeId = incomingOf.get(recv);
        assert.ok(edgeId, `receiver ${recv} has an incoming edge`);
        const plan = byId.get(edgeId);
        assert.ok(plan, `receiver ${recv} edge plan exists`);
        simulateEdgeReassembly(plan, frame, request.frame.headerSize);
      }

      // The DP's chosen per-edge masks must each be an optimal-oracle assignment
      // component: recompute the DP plan's cost one more time from raw fragments.
      let recomputed = 0;
      for (const p of result.edgePlans) {
        recomputed += p.fragments.reduce((s, f) => s + f.wireBytes, 0) * p.weight;
      }
      assert.ok(Math.abs(recomputed - result.totalCost) < 1e-9);
    });
  }

  test('a fixed battery of hand-picked interleavings all match the oracle', () => {
    const batteries = [
      // Star: one source, three leaves with caps 1, 2, N.
      {
        frame: { size: 5, headerSize: 1, alignment: 2 },
        tree: {
          root: 's', nodes: ['s', 'a', 'b', 'c'], receivers: ['a', 'b', 'c'],
          edges: [
            { id: 'sa', from: 's', to: 'a', maxPayload: 1, weight: 1 },
            { id: 'sb', from: 's', to: 'b', maxPayload: 2, weight: 1 },
            { id: 'sc', from: 's', to: 'c', maxPayload: 5, weight: 1 },
          ],
        },
      },
      // Two-level branching with shared trunk and asymmetric deep caps.
      {
        frame: { size: 6, headerSize: 2, alignment: 4, alignmentBase: 'payload' },
        tree: {
          root: 'r', nodes: ['r', 'm', 'u', 'v', 'w'], receivers: ['u', 'v', 'w'],
          edges: [
            { id: 'rm', from: 'r', to: 'm', maxPayload: 6, weight: 1 },
            { id: 'mu', from: 'm', to: 'u', maxPayload: 2, weight: 4 },
            { id: 'mv', from: 'm', to: 'v', maxPayload: 3, weight: 1 },
            { id: 'mw', from: 'm', to: 'w', maxPayload: 6, weight: 1 },
          ],
        },
      },
      // Header-free, no padding: cost is just N * weight per edge; any partition
      // with feasible caps is equivalent in cost -> solver must still return a
      // valid refinement chain and match brute cost.
      {
        frame: { size: 4, headerSize: 0, alignment: 0 },
        tree: {
          root: 'r', nodes: ['r', 'a', 'b'],
          edges: [
            { id: 'ra', from: 'r', to: 'a', maxPayload: 2, weight: 3 },
            { id: 'ab', from: 'a', to: 'b', maxPayload: 1, weight: 2 },
          ],
        },
      },
      // Large alignment can make last-fragment padding influence boundaries.
      {
        frame: { size: 6, headerSize: 1, alignment: 8, alignmentBase: 'wire' },
        tree: {
          root: 'r', nodes: ['r', 'a'],
          edges: [{ id: 'ra', from: 'r', to: 'a', maxPayload: 6, weight: 1 }],
        },
      },
    ];

    for (const [i, req] of batteries.entries()) {
      const result = solveMulticastTree({ ...req, includeBaseline: false });
      const brute = solveBruteForce(req);
      assert.equal(result.totalCost, brute.totalCost, `battery #${i}`);
      assertHierarchyAndAccounting(result, req);
    }
  });
});

describe('solver scaling guard and API surface', () => {
  test('main entry is a function and result exposes documented fields', () => {
    const r = solveMulticastTree({
      frame: { size: 3, headerSize: 1, alignment: 0 },
      tree: { root: 's', nodes: ['s', 't'], edges: [{ id: 'e', from: 's', to: 't', maxPayload: 1, weight: 2 }] },
      includeBaseline: false,
    });
    for (const key of [
      'status', 'algorithm', 'sourceMask', 'sourceBoundaries', 'edgePlans', 'edges',
      'totalCost', 'totalWireBytes', 'totalHeaderBytes', 'totalPaddingBytes',
      'totalOverheadBytes', 'maskCount', 'edgeCount', 'nodeCount', 'frame', 'rootId',
    ]) {
      assert.ok(key in r, `result has ${key}`);
    }
    assert.equal(r.status, 'optimal');
    assert.deepEqual(r.edges.e.boundaries, [0, 1, 2, 3]); // cap 1 -> every byte a boundary
    // 3 fragments: payload 3 + headers 3*1 = 6 bytes; weight 2 -> 12.
    assert.equal(r.totalCost, 12);
  });

  test('brute oracle refuses frames above its guard with a clear code', () => {
    assert.throws(
      () => solveBruteForce({
        frame: { size: 9 },
        tree: { root: 's', nodes: ['s', 't'], edges: [{ from: 's', to: 't', maxPayload: 1 }] },
      }),
      /BRUTE_TOO_LARGE|frame.size <= 8/,
    );
  });
});
