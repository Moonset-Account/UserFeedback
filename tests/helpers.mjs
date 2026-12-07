// Shared test helpers (not a *.test.mjs file, so the runner ignores it).
import assert from 'node:assert/strict';
import { solveMulticastTree } from '../src/index.js';
import { solveBruteForce } from '../src/reference.js';

/** Deterministic seeded PRNG (mulberry32). */
export function mulberry32(seed) {
  let a = seed >>> 0;
  return function next() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Synthetic deterministic frame payload of N bytes. */
export function syntheticFrame(N, seed = 20261208) {
  const buf = Buffer.alloc(N);
  for (let i = 0; i < N; i += 1) {
    buf[i] = (i * 37 + seed * 13 + ((i * i) % 7) + (i % 3) * 5) & 0xff;
  }
  return buf;
}

/**
 * Simulate one edge's wire serialization and receiver reassembly.
 * Wire layout per fragment: [headerSize header bytes][payload][padding bytes].
 * The plan already records each fragment's padding; we verify the payload
 * extracted from the simulated wire stream equals the original frame.
 */
export function simulateEdgeReassembly(plan, frame, headerSize) {
  const wireChunks = [];
  for (const f of plan.fragments) {
    const header = Buffer.alloc(headerSize);
    // Encode fragment index + a marker so headers are not all zero.
    for (let j = 0; j < headerSize; j += 1) header[j] = (f.index * 7 + j * 3 + 0x40) & 0xff;
    const payload = frame.subarray(f.start, f.end);
    const padding = Buffer.alloc(f.paddingBytes);
    wireChunks.push(header, payload, padding);
  }
  const wire = Buffer.concat(wireChunks);

  // Receiver parses with the known plan layout (header size + per-fragment pad).
  const recovered = [];
  let off = 0;
  for (const f of plan.fragments) {
    off += headerSize; // skip independent header
    recovered.push(wire.subarray(off, off + f.payloadLength));
    off += f.payloadLength + f.paddingBytes;
  }
  const reassembled = Buffer.concat(recovered);
  assert.equal(reassembled.length, frame.length, 'reassembled length matches frame');
  assert.ok(reassembled.equals(frame), 'reassembled payload equals synthetic frame');
  return wire;
}

/** Concatenate a plan's payload intervals directly. */
export function reassemblePayloads(plan, frame) {
  return Buffer.concat(plan.fragments.map((f) => frame.subarray(f.start, f.end)));
}

/**
 * Assert the hard hierarchy rules on a solver result for the given request:
 *  - every edge plan is feasible for its cap;
 *  - root edges all carry the source mask;
 *  - every downstream edge mask is a refinement of the incoming edge mask
 *    at its tail node;
 *  - reported totals equal sums of per-edge accounting.
 */
export function assertHierarchyAndAccounting(result, req) {
  const frame = req.frame ?? req;
  const H = frame.headerSize ?? 2;
  const edges = req.tree?.edges ?? req.edges;
  const rootId = req.tree?.root ?? req.rootId ?? req.root;

  const byId = new Map(result.edgePlans.map((p) => [p.edgeId, p]));
  const incomingEdgeOf = new Map();
  const children = new Map();
  for (const e of edges) {
    const id = e.id ?? `${e.from}->${e.to}`;
    const edge = { ...e, id };
    if (!children.has(e.from)) children.set(e.from, []);
    children.get(e.from).push(edge);
    incomingEdgeOf.set(e.to, edge);
  }

  // Totals recompute from plans.
  const sumCost = result.edgePlans.reduce((s, p) => s + p.cost, 0);
  assert.ok(Math.abs(sumCost - result.totalCost) < 1e-9, 'totalCost is sum of edge costs');
  const sumWire = result.edgePlans.reduce((s, p) => s + p.wireBytes, 0);
  assert.equal(sumWire, result.totalWireBytes, 'totalWireBytes is sum of edge wire bytes');

  for (const p of result.edgePlans) {
    const edge = edges.find((e) => (e.id ?? `${e.from}->${e.to}`) === p.edgeId);
    assert.ok(edge, `plan for known edge ${p.edgeId}`);
    const cap = edge.maxPayload ?? edge.cap;
    const capIncludesHeader = edge.capIncludesHeader === true || req.capIncludesHeader === true;
    for (const f of p.fragments) {
      if (!capIncludesHeader) {
        assert.ok(f.payloadLength <= cap, `${p.edgeId}: fragment ${f.index} payload ${f.payloadLength} <= cap ${cap}`);
      } else {
        const wireLen = f.wireBytes;
        assert.ok(wireLen <= cap, `${p.edgeId}: fragment ${f.index} wire ${wireLen} <= cap ${cap} (cap includes header)`);
      }
      assert.equal(f.headerBytes, H, `${p.edgeId}: each fragment carries the configured header`);
      if (!f.last) assert.equal(f.paddingBytes, 0, `${p.edgeId}: only the last fragment is padded`);
    }
    // Boundaries are strictly increasing and cover the whole frame.
    for (let i = 1; i < p.boundaries.length; i += 1) {
      assert.ok(p.boundaries[i] > p.boundaries[i - 1], `${p.edgeId}: strictly increasing boundaries`);
    }
    assert.equal(p.boundaries[0], 0);
    assert.equal(p.boundaries.at(-1), frame.size ?? frame.frameSize);
  }

  // Root edges share the source partition.
  for (const e of children.get(rootId) ?? []) {
    const p = byId.get(e.id);
    assert.equal(p.mask, result.sourceMask, `root edge ${e.id} carries the common source mask`);
    assert.deepEqual(p.boundaries, result.sourceBoundaries);
  }

  // Refinement chain at every non-root node.
  for (const [node, inEdge] of incomingEdgeOf) {
    if (node === rootId) continue;
    const inPlan = byId.get(inEdge.id);
    assert.ok(inPlan, `incoming plan for ${node}`);
    for (const outEdge of children.get(node) ?? []) {
      const outPlan = byId.get(outEdge.id);
      assert.ok(outPlan, `outgoing plan ${outEdge.id}`);
      assert.equal(
        outPlan.mask & inPlan.mask,
        inPlan.mask,
        `edge ${outEdge.id} boundaries refine incoming edge ${inEdge.id} at node ${node}`,
      );
    }
  }

  return { byId, children, incomingEdgeOf };
}

/** Build a random rooted tree request with a seeded RNG. */
export function randomTreeRequest(rng, overrides = {}) {
  const N = overrides.frameSize ?? (2 + Math.floor(rng() * 5)); // 2..6
  const nodeCount = overrides.nodeCount ?? (2 + Math.floor(rng() * 4)); // 2..5
  const H = overrides.headerSize ?? [0, 1, 2, 3][Math.floor(rng() * 4)];
  const A = overrides.alignment ?? [0, 1, 2, 4, 8][Math.floor(rng() * 5)];

  const nodes = [];
  for (let i = 0; i < nodeCount; i += 1) nodes.push(`n${i}`);
  const edges = [];
  for (let i = 1; i < nodeCount; i += 1) {
    const parent = `n${Math.floor(rng() * i)}`; // parent always earlier -> rooted tree
    const capRoll = rng();
    let cap;
    if (capRoll < 0.35) cap = 1 + Math.floor(rng() * Math.min(4, N)); // tight
    else if (capRoll < 0.7) cap = 1 + Math.floor(rng() * N); // random 1..N
    else cap = N + Math.floor(rng() * 6); // loose
    const weight = rng() < 0.1 ? 0 : 1 + Math.floor(rng() * 5);
    edges.push({ id: `e${i}`, from: parent, to: `n${i}`, maxPayload: cap, weight });
  }
  const leaves = nodes.filter((id) => !edges.some((e) => e.from === id));
  const receivers = leaves.length ? leaves : [nodes.at(-1)];

  return {
    frame: { size: N, headerSize: H, alignment: A, alignmentBase: rng() < 0.5 ? 'wire' : 'payload' },
    tree: { root: 'n0', nodes, receivers, edges },
    includeBaseline: false,
  };
}

/** Run the solver and assert it matches the exhaustive brute-force oracle. */
export function assertMatchesBrute(request) {
  const result = solveMulticastTree(request);
  const brute = solveBruteForce(request);
  assert.equal(
    result.totalCost,
    brute.totalCost,
    `DP optimum ${result.totalCost} == brute-force optimum ${brute.totalCost}`,
  );
  return { result, brute };
}
