// Minimum-cost edge-direction hiding selector.
//
// Model
// -----
// A directed graph is published with some edges turned into undirected edges.
// A *completion* chooses one direction for every undirected edge. A completion
// is feasible when:
//   1. every node's in-degree lies inside its declared [min, max] range;
//   2. the directed sub-graph formed by `acyclicEdgeIds` is acyclic.
// A protected edge is safe under a hiding set S when a feasible completion
// exists with the edge in its original direction AND another feasible
// completion exists with the edge reversed (the two completions may differ
// across protected edges). The selector returns the minimum total cost of a
// hiding set that makes every protected edge safe, together with verifiable
// forward/reverse full orientations for each protected edge.
//
// With at most 14 hideable edges, all 2^H orientations are enumerated
// explicitly. Subset (SOS) DP then answers, for every candidate hiding set,
// whether each protected edge admits feasible completions on both sides.

/**
 * Validate and normalize the problem description. Throws Error on malformed
 * input (structural problems). Constraint violations of the original graph are
 * NOT thrown: they are reported through selectHiding's result status.
 */
function normalizeInput(input) {
  if (input === null || typeof input !== 'object') {
    throw new Error('input must be an object');
  }
  const { nodes, edges, indegreeBounds = {}, acyclicEdgeIds = [] } = input;
  if (!Array.isArray(nodes) || nodes.length === 0) {
    throw new Error('nodes must be a non-empty array');
  }
  if (new Set(nodes).size !== nodes.length) {
    throw new Error('node ids must be unique');
  }
  if (!Array.isArray(edges)) {
    throw new Error('edges must be an array');
  }
  if (!Array.isArray(acyclicEdgeIds)) {
    throw new Error('acyclicEdgeIds must be an array');
  }
  const nodeSet = new Set(nodes);
  const bounds = new Map();
  for (const node of nodes) {
    bounds.set(node, { min: 0, max: Number.POSITIVE_INFINITY });
  }
  for (const [key, value] of Object.entries(indegreeBounds)) {
    if (!nodeSet.has(key)) {
      throw new Error(`indegree bound references unknown node '${key}'`);
    }
    if (value === null || typeof value !== 'object') {
      throw new Error(`indegree bound for '${key}' must be an object`);
    }
    const { min = 0, max = Number.POSITIVE_INFINITY } = value;
    if (!Number.isInteger(min) || min < 0) {
      throw new Error(`indegree min for '${key}' must be a non-negative integer`);
    }
    if (!(Number.isInteger(max) || max === Number.POSITIVE_INFINITY) || max < min) {
      throw new Error(`indegree max for '${key}' must be an integer >= min (or Infinity)`);
    }
    bounds.set(key, { min, max });
  }

  const normalizedEdges = [];
  const edgeIds = new Set();
  for (const e of edges) {
    if (e === null || typeof e !== 'object') {
      throw new Error('each edge must be an object');
    }
    const { id, source, target } = e;
    if (typeof id !== 'string' || id.length === 0) {
      throw new Error('edge id must be a non-empty string');
    }
    if (edgeIds.has(id)) {
      throw new Error(`duplicate edge id '${id}'`);
    }
    if (!nodeSet.has(source) || !nodeSet.has(target)) {
      throw new Error(`edge '${id}' references an unknown endpoint node`);
    }
    const hideable = e.hideable === true;
    const isProtected = e.protected === true;
    let cost = 0;
    if (hideable) {
      cost = e.cost ?? 0;
      if (!Number.isFinite(cost) || cost < 0) {
        throw new Error(`hideable edge '${id}' must have a finite non-negative cost`);
      }
    } else if (e.cost !== undefined && e.cost !== 0) {
      throw new Error(`non-hideable edge '${id}' cannot carry a hiding cost`);
    }
    edgeIds.add(id);
    normalizedEdges.push({ id, source, target, hideable, cost, isProtected });
  }
  const acyclicSet = new Set();
  for (const id of acyclicEdgeIds) {
    if (!edgeIds.has(id)) {
      throw new Error(`acyclicEdgeIds references unknown edge '${id}'`);
    }
    if (acyclicSet.has(id)) {
      throw new Error(`acyclicEdgeIds lists edge '${id}' more than once`);
    }
    acyclicSet.add(id);
  }
  return { nodes, edges: normalizedEdges, bounds, acyclicSet };
}

/**
 * Resolve the direction of every edge for the given orientation mask.
 * Bit i = 0: hideable edge i keeps its original direction (source -> target).
 * Bit i = 1: hideable edge i is reversed (target -> source).
 * Returns Map(edgeId -> { from, to, reversed }).
 */
function resolveOrientation(edges, hideableIndex, mask) {
  const orientation = new Map();
  for (const edge of edges) {
    if (!edge.hideable) {
      orientation.set(edge.id, { from: edge.source, to: edge.target, reversed: false });
      continue;
    }
    const bit = hideableIndex.get(edge.id);
    const reversed = (mask & (1 << bit)) !== 0;
    orientation.set(edge.id, reversed
      ? { from: edge.target, to: edge.source, reversed: true }
      : { from: edge.source, to: edge.target, reversed: false });
  }
  return orientation;
}

/**
 * DFS over the sub-graph restricted to the acyclic-constrained edges.
 * Returns { edgeIds, nodes } describing the first directed cycle found,
 * or null when the sub-graph is acyclic. A self-loop is a cycle of length 1.
 */
function findDirectedCycle(nodes, edges, orientation, acyclicSet) {
  if (acyclicSet.size === 0) {
    return null;
  }
  const adjacency = new Map(nodes.map((n) => [n, []]));
  for (const edge of edges) {
    if (!acyclicSet.has(edge.id)) {
      continue;
    }
    const { from, to } = orientation.get(edge.id);
    adjacency.get(from).push({ to, edgeId: edge.id });
  }
  const color = new Map(nodes.map((n) => [n, 0])); // 0 white, 1 gray, 2 black

  // Explicit iterative DFS so very deep synthetic graphs cannot blow the
  // recursion limit. stackEdges[i] is the arc from stackNodes[i] to
  // stackNodes[i + 1], hence stackEdges.length === stackNodes.length - 1.
  for (const start of nodes) {
    if (color.get(start) !== 0) {
      continue;
    }
    const stackNodes = [start];
    const stackEdges = [];
    const position = new Map([[start, 0]]);
    color.set(start, 1);
    const frames = [{ node: start, arcs: adjacency.get(start)[Symbol.iterator]() }];

    while (frames.length > 0) {
      const frame = frames[frames.length - 1];
      const step = frame.arcs.next();
      if (step.done) {
        color.set(frame.node, 2);
        position.delete(frame.node);
        stackNodes.pop();
        frames.pop();
        if (frames.length > 0) {
          stackEdges.pop(); // arc connecting the parent frame to this one
        }
        continue;
      }
      const { to, edgeId } = step.value;
      const targetColor = color.get(to);
      if (targetColor === 1) {
        // Back edge (a self-loop included): close the cycle.
        const idx = position.get(to);
        return {
          edgeIds: [...stackEdges.slice(idx), edgeId],
          nodes: [...stackNodes.slice(idx), to],
        };
      }
      if (targetColor === 0) {
        color.set(to, 1);
        position.set(to, stackNodes.length);
        stackNodes.push(to);
        stackEdges.push(edgeId);
        frames.push({ node: to, arcs: adjacency.get(to)[Symbol.iterator]() });
      }
      // targetColor === 2: cross/forward edge, nothing to do.
    }
  }
  return null;
}

/**
 * Evaluate one orientation mask against the in-degree ranges and the acyclic
 * requirement. Returns { feasible, violations }.
 */
function evaluateMask(problem, mask, hideableIndex) {
  const { nodes, edges, bounds, acyclicSet } = problem;
  const orientation = resolveOrientation(edges, hideableIndex, mask);
  const indegree = new Map(nodes.map((n) => [n, 0]));
  for (const edge of edges) {
    const { to } = orientation.get(edge.id);
    indegree.set(to, indegree.get(to) + 1);
  }
  const violations = [];
  for (const node of nodes) {
    const degree = indegree.get(node);
    const { min, max } = bounds.get(node);
    if (degree < min || degree > max) {
      violations.push({ kind: 'indegree', node, indegree: degree, min, max });
    }
  }
  const cycle = findDirectedCycle(nodes, edges, orientation, acyclicSet);
  if (cycle) {
    violations.push({ kind: 'cycle', edgeIds: cycle.edgeIds, nodes: cycle.nodes });
  }
  return { feasible: violations.length === 0, violations, orientation, indegree };
}

/**
 * Enumerate every feasible completion. Returns an array of
 * { mask, orientation, indegree } sorted by mask.
 */
export function enumerateFeasibleCompletions(input) {
  const problem = normalizeInput(input);
  const hideable = problem.edges.filter((e) => e.hideable);
  if (hideable.length > 14) {
    throw new Error(`at most 14 hideable edges are supported, got ${hideable.length}`);
  }
  const hideableIndex = new Map(hideable.map((e, i) => [e.id, i]));
  const totalMasks = 2 ** hideable.length;
  const feasible = [];
  for (let mask = 0; mask < totalMasks; mask++) {
    const result = evaluateMask(problem, mask, hideableIndex);
    if (result.feasible) {
      feasible.push({ mask, orientation: result.orientation, indegree: result.indegree });
    }
  }
  return feasible;
}

function serializeOrientation(orientation) {
  const completion = {};
  for (const [edgeId, dir] of orientation) {
    completion[edgeId] = { from: dir.from, to: dir.to, reversed: dir.reversed };
  }
  return completion;
}

/**
 * Independently verify a completion object (edgeId -> { from, to }) against the
 * in-degree ranges and the acyclic requirement. This is the public audit hook:
 * the witnesses returned by selectHiding can be re-checked with it.
 */
export function validateCompletion(input, completion) {
  const problem = normalizeInput(input);
  if (completion === null || typeof completion !== 'object') {
    throw new Error('completion must be an object mapping edge id to { from, to }');
  }
  const violations = [];
  const orientation = new Map();
  for (const edge of problem.edges) {
    const dir = completion[edge.id];
    if (dir === undefined) {
      violations.push({ kind: 'incomplete', edgeId: edge.id });
      continue;
    }
    if (typeof dir.from !== 'string' || typeof dir.to !== 'string'
      || !problem.nodes.includes(dir.from) || !problem.nodes.includes(dir.to)) {
      violations.push({ kind: 'invalid-endpoint', edgeId: edge.id, direction: dir });
      continue;
    }
    const endpoints = new Set([edge.source, edge.target]);
    if (!endpoints.has(dir.from) || !endpoints.has(dir.to) || dir.from === dir.to) {
      // A self-loop is only legal when the original edge is a self-loop.
      if (!(edge.source === edge.target && dir.from === edge.source && dir.to === edge.target)) {
        violations.push({ kind: 'invalid-direction', edgeId: edge.id, direction: dir });
        continue;
      }
    }
    orientation.set(edge.id, {
      from: dir.from,
      to: dir.to,
      reversed: dir.from === edge.target && dir.to === edge.source && edge.source !== edge.target,
    });
  }
  for (const key of Object.keys(completion)) {
    if (!orientation.has(key) && !problem.edges.some((e) => e.id === key)) {
      violations.push({ kind: 'unknown-edge', edgeId: key });
    }
  }
  if (violations.length > 0) {
    return { ok: false, violations };
  }
  const indegree = new Map(problem.nodes.map((n) => [n, 0]));
  for (const edge of problem.edges) {
    indegree.set(orientation.get(edge.id).to, indegree.get(orientation.get(edge.id).to) + 1);
  }
  for (const node of problem.nodes) {
    const degree = indegree.get(node);
    const { min, max } = problem.bounds.get(node);
    if (degree < min || degree > max) {
      violations.push({ kind: 'indegree', node, indegree: degree, min, max });
    }
  }
  const cycle = findDirectedCycle(problem.nodes, problem.edges, orientation, problem.acyclicSet);
  if (cycle) {
    violations.push({ kind: 'cycle', edgeIds: cycle.edgeIds, nodes: cycle.nodes });
  }
  return {
    ok: violations.length === 0,
    violations,
    indegree: Object.fromEntries(indegree),
  };
}

/**
 * Main entry point. Returns one of:
 *
 * Original graph violates the publication constraints:
 *   { status: 'original-infeasible', violations, originalCompletion, indegree }
 *
 * A protected edge cannot be hidden, so ambiguity is impossible:
 *   { status: 'infeasible', reason: 'protected-edge-not-hideable', edgeId }
 *
 * No hiding set makes every protected edge ambiguous:
 *   { status: 'infeasible', reason: 'no-feasible-hiding-set', diagnostics }
 *
 * Success:
 *   { status: 'optimal', cost, hiddenEdgeIds, protectedAmbiguity, ... }
 */
export function selectHiding(input) {
  const problem = normalizeInput(input);
  const hideable = problem.edges.filter((e) => e.hideable);
  if (hideable.length > 14) {
    throw new Error(`at most 14 hideable edges are supported, got ${hideable.length}`);
  }
  const H = hideable.length;
  const hideableIndex = new Map(hideable.map((e, i) => [e.id, i]));
  const totalMasks = 2 ** H;

  // 1. The unmodified graph (mask 0: every hideable edge keeps its direction)
  //    must itself satisfy the publication constraints.
  const original = evaluateMask(problem, 0, hideableIndex);
  if (!original.feasible) {
    return {
      status: 'original-infeasible',
      violations: original.violations,
      indegree: Object.fromEntries(original.indegree),
      originalCompletion: serializeOrientation(original.orientation),
    };
  }

  const protectedEdges = problem.edges.filter((e) => e.isProtected);
  const notHideable = protectedEdges.find((e) => !e.hideable);
  if (notHideable) {
    return {
      status: 'infeasible',
      reason: 'protected-edge-not-hideable',
      edgeId: notHideable.id,
    };
  }

  // 2. Enumerate all 2^H orientations and keep the feasible masks.
  const feasibleMasks = [];
  for (let mask = 0; mask < totalMasks; mask++) {
    if (evaluateMask(problem, mask, hideableIndex).feasible) {
      feasibleMasks.push(mask);
    }
  }

  // 3. Per protected edge: indicator arrays over masks for bit = 0 / bit = 1.
  //    SOS subset transform turns them into "some sub-mask of S is feasible"
  //    lookups for every candidate hiding set S.
  const protectedInfo = protectedEdges.map((edge) => {
    const bit = hideableIndex.get(edge.id);
    const anyForward = new Uint8Array(totalMasks);
    const anyReverse = new Uint8Array(totalMasks);
    for (const mask of feasibleMasks) {
      if ((mask & (1 << bit)) === 0) {
        anyForward[mask] = 1;
      } else {
        anyReverse[mask] = 1;
      }
    }
    for (let b = 0; b < H; b++) {
      const step = 1 << b;
      for (let block = 0; block < totalMasks; block += step * 2) {
        for (let s = block + step; s < block + step * 2; s++) {
          anyForward[s] |= anyForward[s ^ step];
          anyReverse[s] |= anyReverse[s ^ step];
        }
      }
    }
    return { edge, bit, anyForward, anyReverse };
  });

  // 4. Choose the minimum-cost eligible hiding set. Ties break on fewer hidden
  //    edges, then on the smaller numeric mask for determinism.
  const mandatoryMask = protectedEdges.reduce(
    (acc, e) => acc | (1 << hideableIndex.get(e.id)), 0,
  );
  let best = null;
  for (let setMask = 0; setMask < totalMasks; setMask++) {
    if ((setMask & mandatoryMask) !== mandatoryMask) {
      continue;
    }
    let eligible = true;
    for (const info of protectedInfo) {
      if (!info.anyForward[setMask] || !info.anyReverse[setMask]) {
        eligible = false;
        break;
      }
    }
    if (!eligible) {
      continue;
    }
    let cost = 0;
    for (const edge of hideable) {
      if (setMask & (1 << hideableIndex.get(edge.id))) {
        cost += edge.cost;
      }
    }
    const count = countBits(setMask);
    if (best === null
      || cost < best.cost
      || (cost === best.cost && count < best.count)
      || (cost === best.cost && count === best.count && setMask < best.setMask)) {
      best = { setMask, cost, count };
    }
  }

  if (best === null) {
    return {
      status: 'infeasible',
      reason: 'no-feasible-hiding-set',
      diagnostics: protectedInfo.map((info) => ({
        edgeId: info.edge.id,
        forwardCompletionExists: feasibleMasks.some((m) => (m & (1 << info.bit)) === 0),
        reverseCompletionExists: feasibleMasks.some((m) => (m & (1 << info.bit)) !== 0),
      })),
      feasibleCompletionCount: feasibleMasks.length,
    };
  }

  // 5. Collect concrete forward/reverse full orientations as witnesses. Each
  //    witness is restricted to orientations that only use edges in the chosen
  //    hiding set (mask must be a sub-mask of best.setMask).
  const protectedAmbiguity = protectedInfo.map((info) => {
    const forwardMask = feasibleMasks.find(
      (m) => (m & best.setMask) === m && (m & (1 << info.bit)) === 0,
    );
    const reverseMask = feasibleMasks.find(
      (m) => (m & best.setMask) === m && (m & (1 << info.bit)) !== 0,
    );
    const forward = evaluateMask(problem, forwardMask, hideableIndex);
    const reverse = evaluateMask(problem, reverseMask, hideableIndex);
    return {
      edgeId: info.edge.id,
      forward: {
        mask: forwardMask,
        completion: serializeOrientation(forward.orientation),
        indegree: Object.fromEntries(forward.indegree),
      },
      reverse: {
        mask: reverseMask,
        completion: serializeOrientation(reverse.orientation),
        indegree: Object.fromEntries(reverse.indegree),
      },
    };
  });

  const hiddenEdgeIds = hideable
    .filter((e) => best.setMask & (1 << hideableIndex.get(e.id)))
    .map((e) => e.id);

  return {
    status: 'optimal',
    cost: best.cost,
    hiddenEdgeIds,
    hiddenMask: best.setMask,
    protectedAmbiguity,
    feasibleCompletionCount: feasibleMasks.length,
    enumeration: {
      hideableEdgeCount: H,
      masksEvaluated: totalMasks,
    },
  };
}

function countBits(value) {
  let count = 0;
  while (value > 0) {
    value &= value - 1;
    count++;
  }
  return count;
}
