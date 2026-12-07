// Brute-force exhaustive reference for tiny frames/trees.
//
// Enumerates the full feasible solution space directly (independent of the
// zeta DP):
//   * the source mask M0, shared by every root edge;
//   * each tree edge in parent-before-child order gets a refinement of the
//     boundary set arriving at its tail node and satisfying its cap.
// Costs are accumulated incrementally and branches that cannot beat the best
// known solution are pruned. This oracle is only intended for SHORT frames
// (frame.size <= 8) and tiny trees; the production solver has no such
// enumeration-of-joint-assignments blow-up beyond its mask DP limit.

import {
  FragmenterError,
  buildMaskInfo,
  buildEdgePlan,
  edgeCost,
  normalizeRequest,
  partitionCount,
} from './model.js';

export const BRUTE_FORCE_MAX_FRAME_SIZE = 8;

/**
 * Exhaustive reference solver.
 * @returns {{totalCost:number, edgeMasks:Map<string,number>, edgePlans:Array, edges:Object, evaluated:number, pruned:number}}
 */
export function solveBruteForce(requestInput, options = {}) {
  const req = normalizeRequest(requestInput);
  const { frame, rootId, edges, children } = req;
  const N = frame.size;
  const maxN = options.maxFrameSize ?? BRUTE_FORCE_MAX_FRAME_SIZE;
  if (N > maxN) {
    throw new FragmenterError(
      'BRUTE_TOO_LARGE',
      `solveBruteForce is an exhaustive joint-assignment oracle limited to frame.size <= ${maxN} (got ${N}); `
      + 'use solveMulticastTree for larger short frames.',
    );
  }

  const P = partitionCount(N);
  const info = buildMaskInfo(frame.size, frame.headerSize, frame.alignment, frame.alignmentBase);

  // Parent-before-child edge order via node preorder.
  const nodeOrder = [];
  const stack = [rootId];
  const seen = new Set([rootId]);
  while (stack.length) {
    const v = stack.pop();
    nodeOrder.push(v);
    for (const e of children.get(v)) {
      if (!seen.has(e.to)) {
        seen.add(e.to);
        stack.push(e.to);
      }
    }
  }
  const orderedEdges = nodeOrder.flatMap((v) => children.get(v));

  // The unique edge entering each non-root node.
  const incomingEdge = new Map();
  for (const e of edges) {
    if (e.to !== rootId) incomingEdge.set(e.to, e);
  }
  // Root edges all carry the source mask M0; remember the first one so later
  // root edges reuse it.
  const firstRootEdge = orderedEdges.find((e) => e.from === rootId) ?? null;

  let bestCost = Number.POSITIVE_INFINITY;
  let bestAssignment = null;
  let evaluated = 0;
  let pruned = 0;

  const maskOk = (e, m) => (e.capIncludesHeader
    ? Math.max(info.maxNonLastWire[m], info.lastWire[m]) <= e.cap
    : info.maxSeg[m] <= e.cap);

  const assignEdge = (index, assignment, currentCost) => {
    if (currentCost > bestCost) {
      pruned += 1;
      return;
    }
    if (index === orderedEdges.length) {
      evaluated += 1;
      if (currentCost < bestCost) {
        bestCost = currentCost;
        bestAssignment = new Map(assignment);
      }
      return;
    }

    const e = orderedEdges[index];

    if (e.from === rootId) {
      if (e === firstRootEdge) {
        // First root edge: enumerate the source partition M0.
        for (let m0 = 0; m0 < P; m0 += 1) {
          if (!maskOk(e, m0)) continue;
          const c = edgeCost(e, m0, info);
          assignment.set(e.id, m0);
          assignEdge(index + 1, assignment, currentCost + c);
          assignment.delete(e.id);
        }
        return;
      }
      // Every other root edge carries the same M0.
      const m0 = assignment.get(firstRootEdge.id);
      if (m0 === undefined || !maskOk(e, m0)) return;
      const c = edgeCost(e, m0, info);
      assignment.set(e.id, m0);
      assignEdge(index + 1, assignment, currentCost + c);
      assignment.delete(e.id);
      return;
    }

    const inEdge = incomingEdge.get(e.from);
    const parentMask = assignment.get(inEdge.id);
    if (parentMask === undefined) {
      throw new Error(`brute force: missing incoming assignment for node ${e.from}`);
    }
    for (let m = 0; m < P; m += 1) {
      // Refinement only: all parent boundaries must be retained.
      if ((m & parentMask) !== parentMask) continue;
      if (!maskOk(e, m)) continue;
      const c = edgeCost(e, m, info);
      assignment.set(e.id, m);
      assignEdge(index + 1, assignment, currentCost + c);
      assignment.delete(e.id);
    }
  };

  assignEdge(0, new Map(), 0);

  if (bestAssignment === null) {
    throw new FragmenterError('NO_FEASIBLE_PLAN', 'brute force found no feasible assignment');
  }

  const edgePlans = edges.map((e) => buildEdgePlan(e, bestAssignment.get(e.id), info, frame));
  return {
    totalCost: bestCost,
    edgeMasks: bestAssignment,
    edgePlans,
    edges: Object.fromEntries(edgePlans.map((p) => [p.edgeId, p])),
    evaluated,
    pruned,
  };
}

export default solveBruteForce;
