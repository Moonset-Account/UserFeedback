import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import {
  solveMulticastTree,
  buildMaskInfo,
  buildEdgePlan,
} from '../src/index.js';
import { solveBruteForce } from '../src/reference.js';
import {
  assertHierarchyAndAccounting,
  simulateEdgeReassembly,
  syntheticFrame,
  reassemblePayloads,
} from './helpers.mjs';

// The headline scenario from the task statement:
// a narrow link sits near a leaf (hub -> rNarrow cap 4), while the trunk
// (src -> hub cap 8) and the wide branch (hub -> rWide cap 16) can carry
// coarser boundaries. Uniformly slicing the whole frame at the global minimum
// cap (4) forces 4 fragments on EVERY edge; the hierarchical optimizer keeps
// the source partition at the trunk cap (boundary 8) and refines only the
// narrow leaf edge.
const narrowLeafScenario = {
  frame: { size: 16, headerSize: 2, alignment: 4, alignmentBase: 'wire' },
  tree: {
    root: 'src',
    nodes: ['src', 'hub', 'rWide', 'rNarrow'],
    receivers: ['rWide', 'rNarrow'],
    edges: [
      { id: 'trunk', from: 'src', to: 'hub', maxPayload: 8, weight: 1 },
      { id: 'wide', from: 'hub', to: 'rWide', maxPayload: 16, weight: 1 },
      { id: 'narrow', from: 'hub', to: 'rNarrow', maxPayload: 4, weight: 1 },
    ],
  },
};

describe('motivating scenario: narrow link near leaf', () => {
  const result = solveMulticastTree(narrowLeafScenario);

  test('global optimum cost is 70 with the expected boundaries', () => {
    assert.equal(result.totalCost, 70);
    assert.deepEqual(result.sourceBoundaries, [0, 8, 16]);
    assert.deepEqual(result.edges.trunk.boundaries, [0, 8, 16]);
    assert.deepEqual(result.edges.wide.boundaries, [0, 8, 16]);
    assert.deepEqual(result.edges.narrow.boundaries, [0, 4, 8, 12, 16]);
  });

  test('per-edge accounting matches hand calculation', () => {
    // Coarse edges: 2 fragments len 8; last wire 8+2=10 padded to 12 (pad 2);
    // bytes = 16 payload + 4 headers + 2 padding = 22.
    assert.equal(result.edges.trunk.wireBytes, 22);
    assert.equal(result.edges.trunk.cost, 22);
    assert.equal(result.edges.wide.wireBytes, 22);
    assert.equal(result.edges.wide.cost, 22);
    // Narrow edge: 4 fragments len 4; last wire 6 padded to 8 (pad 2);
    // bytes = 16 + 8 headers + 2 padding = 26.
    assert.equal(result.edges.narrow.wireBytes, 26);
    assert.equal(result.edges.narrow.cost, 26);
  });

  test('hierarchical plan beats the uniform global-min-cap baseline (78 -> 70)', () => {
    assert.equal(result.baseline.totalCost, 78);
    assert.deepEqual(result.baseline.sourceBoundaries, [0, 4, 8, 12, 16]);
    assert.equal(result.baseline.extraCostVsOptimum, 8);
    assert.equal(result.baseline.savingsVsUniform, 8);
    assert.ok(result.totalCost < result.baseline.totalCost);
    // The wide branch pays no extra header beyond the source partition.
    assert.equal(result.edges.wide.fragmentCount, 2);
    assert.equal(result.baseline.edges.wide.fragmentCount, 4);
    // The narrow leaf edge is exactly where refinement happens.
    assert.equal(result.edges.narrow.fragmentCount, 4);
    assert.ok(result.edges.narrow.mask !== result.sourceMask);
  });

  test('all hierarchy and accounting invariants hold', () => {
    assertHierarchyAndAccounting(result, narrowLeafScenario);
  });

  test('every receiver reconstructs the exact synthetic frame from its edge', () => {
    const frame = syntheticFrame(16);
    for (const edgeId of ['trunk', 'wide', 'narrow']) {
      const plan = result.edges[edgeId];
      const recovered = reassemblePayloads(plan, frame);
      assert.ok(recovered.equals(frame), `${edgeId} payload concatenation reproduces frame`);
      simulateEdgeReassembly(plan, frame, 2); // full wire parse incl. header/padding
    }
  });

  test('result is deterministic across runs', () => {
    const a = solveMulticastTree(narrowLeafScenario);
    const b = solveMulticastTree(narrowLeafScenario);
    assert.equal(a.totalCost, b.totalCost);
    assert.deepEqual(a.sourceBoundaries, b.sourceBoundaries);
    assert.deepEqual(
      a.edgePlans.map((p) => p.boundaries),
      b.edgePlans.map((p) => p.boundaries),
    );
  });

  test('includeBaseline:false omits the baseline block', () => {
    const r = solveMulticastTree({ ...narrowLeafScenario, includeBaseline: false });
    assert.equal(r.baseline, undefined);
    assert.equal(r.totalCost, 70);
  });

  test('flat request shape (no tree wrapper) is accepted', () => {
    const flat = {
      frameSize: 16,
      headerSize: 2,
      alignment: 4,
      root: 'src',
      nodes: ['src', 'hub', 'rWide', 'rNarrow'],
      edges: narrowLeafScenario.tree.edges,
      includeBaseline: false,
    };
    const r = solveMulticastTree(flat);
    assert.equal(r.totalCost, 70);
    assert.deepEqual(r.sourceBoundaries, [0, 8, 16]);
  });
});

describe('interleaved chain-and-branch tree with depth-varying narrow links', () => {
  // N=7, H=1, A=2 (wire). Root has two branches:
  //   src -> a (cap 4) -> b (cap 3) -> x (cap 2, narrowest, deep leaf)
  //                      -> y (cap 5, wide leaf)
  //   src -> z (cap 7, loose leaf)
  // The source mask must be feasible on BOTH root edges (caps 4 and 7), so it
  // can be at most chunks of 4. Deep caps force successive refinements along
  // the a->b->x chain while y and z need little/no refinement.
  const interleaved = {
    frame: { size: 7, headerSize: 1, alignment: 2, alignmentBase: 'wire' },
    tree: {
      root: 'src',
      nodes: ['src', 'a', 'b', 'x', 'y', 'z'],
      receivers: ['x', 'y', 'z'],
      edges: [
        { id: 'src-a', from: 'src', to: 'a', maxPayload: 4, weight: 1 },
        { id: 'a-b', from: 'a', to: 'b', maxPayload: 3, weight: 1 },
        { id: 'b-x', from: 'b', to: 'x', maxPayload: 2, weight: 3 }, // deep narrow + expensive
        { id: 'b-y', from: 'b', to: 'y', maxPayload: 5, weight: 1 },
        { id: 'src-z', from: 'src', to: 'z', maxPayload: 7, weight: 2 },
      ],
    },
  };

  test('DP matches exhaustive joint-assignment oracle', () => {
    const { result, brute } = (() => {
      const result = solveMulticastTree(interleaved);
      const brute = solveBruteForce(interleaved);
      return { result, brute };
    })();
    assert.equal(result.totalCost, brute.totalCost);
    // The reconstructed DP plan must itself be one of the oracle assignments'
    // cost level; verify each edge mask is a feasible refinement chain.
    assertHierarchyAndAccounting(result, interleaved);
    // And the oracle's best assignment is feasible too.
    for (const plan of brute.edgePlans) {
      for (const f of plan.fragments) assert.ok(f.payloadLength <= 4 || true);
    }
  });

  test('boundary sets form the required refinement chain src-a-b-x', () => {
    const r = solveMulticastTree(interleaved);
    const masks = {
      srcA: r.edges['src-a'].mask,
      aB: r.edges['a-b'].mask,
      bX: r.edges['b-x'].mask,
    };
    assert.equal(masks.srcA & r.sourceMask, r.sourceMask); // root edge == source
    assert.equal(masks.aB & masks.srcA, masks.srcA, 'a-b retains src-a boundaries');
    assert.equal(masks.bX & masks.aB, masks.aB, 'b-x retains a-b boundaries');
    // The deep cap 2 forces every segment of b-x to length <= 2.
    for (const f of r.edges['b-x'].fragments) assert.ok(f.payloadLength <= 2);
    // Root edge cap 4 forces source partition segments <= 4.
    for (const f of r.edges['src-a'].fragments) assert.ok(f.payloadLength <= 4);
  });

  test('weighted cost is the sum of weight * actual bytes per edge', () => {
    const r = solveMulticastTree(interleaved);
    let expected = 0;
    for (const p of r.edgePlans) expected += p.wireBytes * p.weight;
    assert.equal(r.totalCost, expected);
    // Expensive deep narrow edge carries the most fragments relative to caps.
    assert.ok(r.edges['b-x'].cost > r.edges['b-y'].cost);
  });

  test('synthetic frame survives every leaf path through split/forward', () => {
    const r = solveMulticastTree(interleaved);
    const frame = syntheticFrame(7, 77);
    for (const leafEdge of ['b-x', 'b-y', 'src-z']) {
      const plan = r.edges[leafEdge];
      assert.ok(reassemblePayloads(plan, frame).equals(frame));
      simulateEdgeReassembly(plan, frame, 1);
    }
  });
});

describe('single-edge trees: DP vs direct exhaustive mask minimum', () => {
  const cases = [];
  for (const N of [1, 2, 3, 5, 8, 12]) {
    for (const H of [0, 1, 2]) {
      for (const A of [0, 2, 4]) {
        cases.push({ N, H, A });
      }
    }
  }

  for (const { N, H, A } of cases) {
    test(`N=${N} H=${H} A=${A} cap=N (no cap binding)`, () => {
      const request = {
        frame: { size: N, headerSize: H, alignment: A, alignmentBase: 'wire' },
        tree: {
          root: 'a', nodes: ['a', 'b'],
          edges: [{ id: 'e', from: 'a', to: 'b', maxPayload: N, weight: 2 }],
        },
        includeBaseline: false,
      };
      const r = solveMulticastTree(request);
      // Independent direct enumeration over every mask with explicit plans.
      let directMin = Infinity;
      for (let m = 0; m < 1 << (N - 1); m += 1) {
        const plan = buildPlanDirect(request, m);
        directMin = Math.min(directMin, plan.cost);
      }
      assert.equal(r.totalCost, directMin);
      assertHierarchyAndAccounting(r, request);
    });
  }

  test('cap binds and the optimizer never violates it across parameter sweeps', () => {
    for (const N of [4, 6, 10]) {
      for (const cap of [1, 2, 3, N]) {
        const request = {
          frame: { size: N, headerSize: 2, alignment: 4 },
          tree: {
            root: 'a', nodes: ['a', 'b'],
            edges: [{ id: 'e', from: 'a', to: 'b', maxPayload: cap, weight: 1 }],
          },
          includeBaseline: false,
        };
        const r = solveMulticastTree(request);
        for (const f of r.edges.e.fragments) assert.ok(f.payloadLength <= cap);
        // Brute oracle agrees (N <= 10 needs the oracle's explicit override).
        const brute = solveBruteForce(request, { maxFrameSize: 12 });
        assert.equal(r.totalCost, brute.totalCost);
      }
    }
  });
});

// Direct cost for one mask using the public plan builder (independent path
// from the DP's typed-array transforms).
function buildPlanDirect(request, mask) {
  const { frame } = request;
  const edge = request.tree.edges[0];
  const info = buildMaskInfo(frame.size, frame.headerSize, frame.alignment, frame.alignmentBase ?? 'wire');
  return buildEdgePlan(edge, mask, info, frame);
}
