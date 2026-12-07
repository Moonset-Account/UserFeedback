import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import {
  alignmentPadding,
  boundariesFromMask,
  maskFromBoundaries,
  buildMaskInfo,
  buildEdgePlan,
  computeUniformBaseline,
  normalizeRequest,
  solveMulticastTree,
  FragmenterError,
} from '../src/index.js';

describe('alignment padding accounting', () => {
  test('wire base rounds payload+header up to alignment', () => {
    // H=2, A=4: last fragment wire base = len + 2.
    assert.equal(alignmentPadding(4, 2, 4, 'wire'), 2); // 6 -> pad 2 => 8
    assert.equal(alignmentPadding(8, 2, 4, 'wire'), 2); // 10 -> 12
    assert.equal(alignmentPadding(6, 2, 4, 'wire'), 0); // 8 already aligned
    assert.equal(alignmentPadding(1, 2, 4, 'wire'), 1); // 3 -> 4
    assert.equal(alignmentPadding(2, 2, 4, 'wire'), 0); // 4
  });

  test('payload base rounds payload length itself', () => {
    assert.equal(alignmentPadding(5, 2, 4, 'payload'), 3); // 5 -> 8
    assert.equal(alignmentPadding(4, 2, 4, 'payload'), 0);
  });

  test('alignment 0/1 disables padding', () => {
    assert.equal(alignmentPadding(3, 2, 0, 'wire'), 0);
    assert.equal(alignmentPadding(3, 2, 1, 'wire'), 0);
  });
});

describe('mask <-> boundaries round trip', () => {
  test('all masks of N=5 round-trip', () => {
    const N = 5;
    for (let mask = 0; mask < 1 << (N - 1); mask += 1) {
      const b = boundariesFromMask(mask, N);
      assert.equal(b[0], 0);
      assert.equal(b.at(-1), N);
      for (let i = 1; i < b.length; i += 1) assert.ok(b[i] > b[i - 1]);
      assert.equal(maskFromBoundaries(b, N), mask);
    }
  });

  test('mask bits map to offsets j+1', () => {
    assert.deepEqual(boundariesFromMask(0, 8), [0, 8]);
    // bit 2 -> offset 3; bit 5 -> offset 6
    assert.deepEqual(boundariesFromMask((1 << 2) | (1 << 5), 8), [0, 3, 6, 8]);
    // highest usable bit for N=8 is bit 6 -> offset 7
    assert.deepEqual(boundariesFromMask(1 << 6, 8), [0, 7, 8]);
  });
});

describe('buildMaskInfo recurrence matches direct scan', () => {
  test('count/tail/maxSeg/padding for every mask N=10', () => {
    const N = 10;
    const H = 2;
    const A = 4;
    const info = buildMaskInfo(N, H, A, 'wire');
    for (let mask = 0; mask < info.P; mask += 1) {
      const b = boundariesFromMask(mask, N);
      const segs = [];
      for (let i = 0; i < b.length - 1; i += 1) segs.push(b[i + 1] - b[i]);
      assert.equal(info.count[mask], segs.length, `count mask ${mask}`);
      assert.equal(info.tail[mask], segs.at(-1), `tail mask ${mask}`);
      assert.equal(info.maxSeg[mask], Math.max(...segs), `maxSeg mask ${mask}`);
      const expectedPad = alignmentPadding(segs.at(-1), H, A, 'wire');
      assert.equal(info.padding[mask], expectedPad, `padding mask ${mask}`);
      assert.equal(info.lastWire[mask], segs.at(-1) + H + expectedPad);
    }
  });

  test('maxSeg handles a boundary inside the former last segment', () => {
    // N=16, mask {8}: the single boundary splits [0,16) into 8+8; the buggy
    // recurrence kept maxSeg=16 from the mask-0 predecessor.
    const info = buildMaskInfo(16, 2, 4, 'wire');
    const mask = 1 << 7; // boundary at offset 8
    assert.equal(info.maxSeg[mask], 8);
    assert.equal(info.tail[mask], 8);
    assert.equal(info.count[mask], 2);
    assert.equal(info.padding[mask], 2); // 8+2=10 -> +2
  });
});

describe('edge plan accounting', () => {
  const edge = { id: 'e1', from: 'a', to: 'b', cap: 64, weight: 3 };

  test('single fragment: payload + one header, weighted cost', () => {
    const info = buildMaskInfo(8, 2, 1, 'wire'); // alignment 1 => no padding
    const plan = buildEdgePlan(edge, 0, info, {});
    assert.equal(plan.fragmentCount, 1);
    assert.equal(plan.payloadBytes, 8);
    assert.equal(plan.headerBytes, 2);
    assert.equal(plan.paddingBytes, 0);
    assert.equal(plan.overheadBytes, 2);
    assert.equal(plan.wireBytes, 10);
    assert.equal(plan.cost, 30); // 10 bytes * weight 3
    assert.deepEqual(plan.fragments[0], {
      index: 0, start: 0, end: 8, payloadLength: 8,
      headerBytes: 2, paddingBytes: 0, wireBytes: 10, last: true,
    });
  });

  test('two fragments with last-fragment padding', () => {
    const infoPad = buildMaskInfo(8, 2, 4, 'wire');
    const mask = maskFromBoundaries([0, 3, 8], 8); // segments 3 and 5
    const plan = buildEdgePlan(edge, mask, infoPad, {});
    assert.equal(plan.fragmentCount, 2);
    assert.equal(plan.headerBytes, 4); // 2 headers
    // last segment length 5: 5+2=7 -> pad 1
    assert.equal(plan.paddingBytes, 1);
    assert.equal(plan.wireBytes, 8 + 4 + 1); // 13
    assert.equal(plan.cost, 39); // 13 * 3
    assert.equal(plan.fragments[0].paddingBytes, 0);
    assert.equal(plan.fragments[0].wireBytes, 3 + 2);
    assert.equal(plan.fragments[1].paddingBytes, 1);
    assert.equal(plan.fragments[1].wireBytes, 5 + 2 + 1);
  });
});

describe('uniform global-min-cap baseline', () => {
  const request = {
    frame: { size: 16, headerSize: 2, alignment: 4 },
    tree: {
      root: 'src',
      nodes: ['src', 'hub', 'r'],
      edges: [
        { id: 't', from: 'src', to: 'hub', maxPayload: 8, weight: 1 },
        { id: 'n', from: 'hub', to: 'r', maxPayload: 4, weight: 2 },
      ],
    },
  };

  test('slices at the global minimum cap and applies one partition everywhere', () => {
    const b = computeUniformBaseline(request);
    assert.equal(b.minCap, 4);
    assert.deepEqual(b.sourceBoundaries, [0, 4, 8, 12, 16]);
    assert.equal(b.edgePlans.length, 2);
    for (const p of b.edgePlans) {
      assert.deepEqual(p.boundaries, [0, 4, 8, 12, 16]);
      assert.equal(p.fragmentCount, 4);
      // each fragment payload 4; last wire 4+2=6 -> pad 2; bytes = 16+8+2=26
      assert.equal(p.wireBytes, 26);
    }
    assert.equal(b.edges.t.cost, 26); // weight 1
    assert.equal(b.edges.n.cost, 52); // weight 2
    assert.equal(b.totalCost, 78);
  });

  test('remainder tail is shorter than the cap (N not divisible by cap)', () => {
    const b = computeUniformBaseline({
      frame: { size: 10, headerSize: 0, alignment: 0 },
      tree: { root: 'a', nodes: ['a', 'b'], edges: [{ from: 'a', to: 'b', maxPayload: 3, weight: 1 }] },
    });
    // chunks 3,3,3,1
    assert.deepEqual(b.sourceBoundaries, [0, 3, 6, 9, 10]);
    assert.equal(b.edgePlans[0].fragments.at(-1).payloadLength, 1);
    assert.equal(b.edgePlans[0].wireBytes, 10);
  });
});

describe('request validation', () => {
  const base = {
    frame: { size: 8 },
    tree: {
      root: 'a',
      nodes: ['a', 'b'],
      edges: [{ id: 'e', from: 'a', to: 'b', maxPayload: 4, weight: 1 }],
    },
  };

  test('accepts the canonical shape', () => {
    const r = solveMulticastTree(base);
    assert.equal(r.status, 'optimal');
    assert.equal(r.edgeCount, 1);
    assert.equal(r.maskCount, 1 << 7); // N=8 -> 128 masks
  });

  test('defaults: header 2 and alignment 4 apply when omitted', () => {
    const r = solveMulticastTree(base);
    // mask 0 (one fragment, cap 4 is INFEASIBLE for one 8-byte fragment!).
    // The solver must add boundaries; check the plan is feasible and accounted.
    const p = r.edgePlans[0];
    for (const f of p.fragments) assert.ok(f.payloadLength <= 4);
    assert.equal(r.frame.headerSize, 2);
    assert.equal(r.frame.alignment, 4);
  });

  test('bad frame size throws FragmenterError', () => {
    assert.throws(() => normalizeRequest({ ...base, frame: { size: 0 } }), FragmenterError);
    assert.throws(() => normalizeRequest({ ...base, frame: { size: 2.5 } }), FragmenterError);
  });

  test('unknown edge endpoint throws', () => {
    assert.throws(
      () => solveMulticastTree({ ...base, tree: { ...base.tree, edges: [{ from: 'a', to: 'ghost', maxPayload: 1 }] } }),
      /unknown\/invalid to node/,
    );
  });

  test('cap must be positive integer', () => {
    assert.throws(
      () => solveMulticastTree({ ...base, tree: { ...base.tree, edges: [{ from: 'a', to: 'b', maxPayload: 0 }] } }),
      /maxPayload\/cap must be a positive integer/,
    );
  });

  test('reconvergent DAG node with two parents is rejected', () => {
    const req = {
      frame: { size: 8 },
      tree: {
        root: 'a',
        nodes: ['a', 'b', 'c'],
        edges: [
          { id: 'e1', from: 'a', to: 'b', maxPayload: 4 },
          { id: 'e2', from: 'a', to: 'c', maxPayload: 4 },
          { id: 'e3', from: 'b', to: 'c', maxPayload: 4 },
        ],
      },
    };
    assert.throws(() => solveMulticastTree(req), /exactly one incoming edge|cycle or reconvergent/);
  });

  test('disconnected component is rejected as unreachable from root', () => {
    const req = {
      frame: { size: 8 },
      tree: {
        root: 'a',
        // a->b is the rooted tree; c<->d is a separate cyclic component whose
        // nodes each have indegree 1, so the indegree check passes first and
        // the root-reachability check must reject it.
        nodes: ['a', 'b', 'c', 'd'],
        edges: [
          { id: 'e1', from: 'a', to: 'b', maxPayload: 4 },
          { id: 'e2', from: 'c', to: 'd', maxPayload: 4 },
          { id: 'e3', from: 'd', to: 'c', maxPayload: 4 },
        ],
      },
    };
    assert.throws(() => solveMulticastTree(req), /unreachable from root/);
  });

  test('duplicate edge ids rejected', () => {
    const req = {
      frame: { size: 8 },
      tree: {
        root: 'a',
        nodes: ['a', 'b', 'c'],
        edges: [
          { id: 'x', from: 'a', to: 'b', maxPayload: 4 },
          { id: 'x', from: 'a', to: 'c', maxPayload: 4 },
        ],
      },
    };
    assert.throws(() => solveMulticastTree(req), /duplicate edge id/);
  });

  test('negative weight rejected; zero weight accepted and yields zero cost', () => {
    assert.throws(
      () => solveMulticastTree({ ...base, tree: { ...base.tree, edges: [{ from: 'a', to: 'b', maxPayload: 4, weight: -1 }] } }),
      /weight must be a finite non-negative number/,
    );
    const r = solveMulticastTree({
      ...base,
      frame: { size: 8, headerSize: 2, alignment: 0 },
      tree: { ...base.tree, edges: [{ from: 'a', to: 'b', maxPayload: 4, weight: 0 }] },
    });
    assert.equal(r.totalCost, 0);
  });

  test('frame above exhaustive limit throws FRAME_TOO_LARGE', () => {
    const req = { ...base, frame: { size: 21, headerSize: 0, alignment: 0 } };
    assert.throws(() => solveMulticastTree(req), /exhaustive solver limit/);
  });
});
