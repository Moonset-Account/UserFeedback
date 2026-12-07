// Exact tree DP for the multicast fragmenter.
//
// State: a boundary set is a mask over the N-1 internal offsets.
//
//   D_v(M) = minimum weighted cost of all edges strictly below node v,
//            given that the boundary set arriving at v on its incoming edge
//            is M. For a leaf D_v(M) = 0.
//
// For each outgoing edge e=(v,c) the node chooses an outgoing mask M' that is
// a refinement of M (M' superset of M) and feasible for e:
//
//   D_v(M) = SUM_e  min_{M' superset M, feasible_e(M')}
//                    ( cost_e(M') + D_c(M') )
//
// Each per-edge minimum over supersets for ALL query masks M is computed with
// one superset zeta transform in O((N-1) * 2^(N-1)); argmin masks are kept for
// reconstruction. The source chooses one common B0 for all root edges:
//
//   OPT = min_{M0 feasible on every root edge}
//           SUM_{root edge e=(r,c)} ( cost_e(M0) + D_c(M0) )
//
// The algorithm is exhaustive over every possible boundary set, so for the
// stated scope (short frames, small trees) it returns the global optimum.

import {
  FragmenterError,
  buildMaskInfo,
  buildEdgePlan,
  buildUniformBaseline,
  edgeCost,
  maskFeasible,
  normalizeRequest,
  partitionCount,
} from './model.js';

/**
 * For every query mask M compute
 *   best[M]    = min_{M' superset M, feasible(M')} value(M')
 *   choice[M] = the canonical argmin M' (lower value, then smaller mask).
 *
 * `valueAt(m)` is only called for masks that are individually feasible? No:
 * it is called for every m; callers fold infeasibility via `feasibleAt`.
 * We evaluate value only when feasible to avoid meaningless numbers.
 */
function supersetMinWithChoice(P, bitCount, valueAt, feasibleAt) {
  const best = new Float64Array(P);
  const choice = new Int32Array(P);

  for (let m = 0; m < P; m += 1) {
    if (feasibleAt(m)) {
      best[m] = valueAt(m);
      choice[m] = m;
    } else {
      best[m] = Number.POSITIVE_INFINITY;
      choice[m] = -1;
    }
  }

  for (let bit = 0; bit < bitCount; bit += 1) {
    const b = 1 << bit;
    const block = b << 1;
    for (let base = 0; base < P; base += block) {
      for (let j = 0; j < b; j += 1) {
        const m = base + j; // mask with this bit clear
        const upper = m | b; // same mask with bit set (a superset candidate)
        const candidateValue = best[upper];
        const candidateMask = choice[upper];
        if (candidateMask === -1) continue;
        const currentValue = best[m];
        const currentMask = choice[m];
        if (
          candidateValue < currentValue
          || (candidateValue === currentValue && (currentMask === -1 || candidateMask < currentMask))
        ) {
          best[m] = candidateValue;
          choice[m] = candidateMask;
        }
      }
    }
  }

  return { best, choice };
}

/**
 * Solve the multicast tree fragmentation problem exactly.
 *
 * @param {object} request normalized by {@link normalizeRequest}; see README.
 * @returns {object} optimum with per-edge plans, source boundaries and baseline.
 */
export function solveMulticastTree(requestInput) {
  const req = normalizeRequest(requestInput);
  const { frame, rootId, edges, children, receiverIds, options } = req;
  const N = frame.size;

  if (N > options.maxFrameSize) {
    throw new FragmenterError(
      'FRAME_TOO_LARGE',
      `frame.size=${N} exceeds the exhaustive solver limit ${options.maxFrameSize} `
      + `(mask DP uses 2^(N-1) states). The task scope is short frames; raise `
      + `maxFrameSize at your own memory/time risk or use the brute-force reference for tiny frames.`,
    );
  }

  const P = partitionCount(N);
  const bitCount = N - 1;
  const info = buildMaskInfo(frame.size, frame.headerSize, frame.alignment, frame.alignmentBase);

  // Bottom-up DP. dp.get(node) is a Float64Array of D_node(M), or null for a
  // leaf (D_leaf(M) === 0).
  const dp = new Map();
  const choices = new Map(); // edgeId -> Int32Array argmin outgoing mask per incoming M

  // DFS preorder (parent before descendants); reverse it for postorder.
  const order = [];
  const stack = [rootId];
  const seen = new Set([rootId]);
  while (stack.length) {
    const v = stack.pop();
    order.push(v);
    for (const e of children.get(v)) {
      if (!seen.has(e.to)) {
        seen.add(e.to);
        stack.push(e.to);
      }
    }
  }

  for (let oi = order.length - 1; oi >= 0; oi -= 1) {
    const v = order[oi];
    const outgoing = children.get(v);
    if (outgoing.length === 0) {
      dp.set(v, null);
      continue;
    }

    const dV = new Float64Array(P);
    for (const e of outgoing) {
      const childDp = dp.get(e.to); // null when child is a leaf
      const feasibleAt = (m) => maskFeasible(e, m, info);
      const valueAt = (m) => {
        const edgeCostValue = edgeCost(e, m, info);
        const subtree = childDp === null ? 0 : childDp[m];
        return edgeCostValue + subtree;
      };

      const { best, choice } = supersetMinWithChoice(P, bitCount, valueAt, feasibleAt);
      choices.set(e.id, choice);

      for (let m = 0; m < P; m += 1) dV[m] += best[m];
    }
    dp.set(v, dV);
  }

  // Source choice: one common B0 for every root edge.
  const rootEdges = children.get(rootId);
  let rootMask = -1;
  let optimumCost = Number.POSITIVE_INFINITY;
  for (let m = 0; m < P; m += 1) {
    let feasible = true;
    for (const e of rootEdges) {
      if (!maskFeasible(e, m, info)) {
        feasible = false;
        break;
      }
    }
    if (!feasible) continue;

    let value = 0;
    for (const e of rootEdges) {
      const childDp = dp.get(e.to);
      value += edgeCost(e, m, info) + (childDp === null ? 0 : childDp[m]);
    }
    if (value < optimumCost || (value === optimumCost && m < rootMask)) {
      optimumCost = value;
      rootMask = m;
    }
  }

  if (rootMask === -1) {
    throw new FragmenterError('NO_FEASIBLE_PLAN', 'no source partition satisfies all root-edge caps');
  }

  // Reconstruct every edge mask by walking the tree top-down.
  const edgeMasks = new Map();
  const walk = (v, incomingMask) => {
    for (const e of children.get(v)) {
      let outMask;
      if (v === rootId) {
        // The source's single pre-fragmentation is the boundary set on all
        // root-incident edges.
        outMask = rootMask;
      } else {
        const choice = choices.get(e.id);
        outMask = choice[incomingMask];
        if (outMask < 0) {
          throw new FragmenterError('RECONSTRUCTION_FAILED', `no refinement chosen for edge ${e.id}`);
        }
      }
      edgeMasks.set(e.id, outMask);
      walk(e.to, outMask);
    }
  };
  walk(rootId, rootMask);

  // Materialize plans and independently recompute the objective from them.
  const edgePlans = edges.map((e) => buildEdgePlan(e, edgeMasks.get(e.id), info, frame));
  const planCost = edgePlans.reduce((s, p) => s + p.cost, 0);
  const planWireBytes = edgePlans.reduce((s, p) => s + p.wireBytes, 0);
  const planHeaderBytes = edgePlans.reduce((s, p) => s + p.headerBytes, 0);
  const planPaddingBytes = edgePlans.reduce((s, p) => s + p.paddingBytes, 0);

  if (Math.abs(planCost - optimumCost) > 1e-9 * Math.max(1, Math.abs(optimumCost))) {
    throw new FragmenterError(
      'INTERNAL_MISMATCH',
      `reconstructed plan cost ${planCost} disagrees with DP optimum ${optimumCost}`,
    );
  }

  const sourceBoundaries = edgePlans[0]
    ? boundariesOfMask(rootMask, N)
    : [0, N];

  const result = {
    status: 'optimal',
    algorithm: 'mask-superset-zeta-tree-dp',
    frame: { ...frame },
    rootId,
    receiverIds: [...receiverIds],
    sourceMask: rootMask,
    sourceBoundaries,
    edgePlans,
    edges: Object.fromEntries(edgePlans.map((p) => [p.edgeId, p])),
    totalCost: planCost,
    totalWireBytes: planWireBytes,
    totalHeaderBytes: planHeaderBytes,
    totalPaddingBytes: planPaddingBytes,
    totalOverheadBytes: planHeaderBytes + planPaddingBytes,
    maskCount: P,
    edgeCount: edges.length,
    nodeCount: req.nodeIds.length,
  };

  if (options.includeBaseline) {
    const baseline = buildUniformBaseline(req);
    result.baseline = {
      strategy: baseline.strategy,
      minCap: baseline.minCap,
      sourceMask: baseline.sourceMask,
      sourceBoundaries: baseline.sourceBoundaries,
      totalCost: baseline.totalCost,
      totalWireBytes: baseline.totalWireBytes,
      edgePlans: baseline.edgePlans,
      edges: baseline.edges,
      extraCostVsOptimum: baseline.totalCost - result.totalCost,
      savingsVsUniform: baseline.totalCost - result.totalCost,
      savingsRatio: baseline.totalCost > 0 ? (baseline.totalCost - result.totalCost) / baseline.totalCost : 0,
    };
  }

  return result;
}

function boundariesOfMask(mask, N) {
  const b = [0];
  for (let j = 0; j < N - 1; j += 1) {
    if (mask & (1 << j)) b.push(j + 1);
  }
  b.push(N);
  return b;
}

/** Alias matching the task wording. */
export const fragmentMulticastTree = solveMulticastTree;
export const optimizeMulticastTree = solveMulticastTree;

export default solveMulticastTree;
