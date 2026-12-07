// Execute a query tree against concrete online sets and exhaustively verify
// a plan over every legal instance.  This is the evidence layer: the reported
// slowest trace is produced by actually walking the chosen tree, not by the
// optimiser's own bookkeeping alone.

import {
  PlannerError,
  maskToAddresses,
  observationForMask,
  popcount32,
} from './prefix.js';
import { sharedBitCount } from './cost.js';

const WALK_GUARD = 100000;

function describeRound(costFn, prefix, previousPrefix, edgeCost) {
  const sharedBits = sharedBitCount(prefix, previousPrefix ?? '');
  if (typeof costFn?.describe === 'function') {
    const d = costFn.describe(prefix, previousPrefix);
    return {
      sharedBits: Number.isInteger(d.sharedBits) ? d.sharedBits : sharedBits,
      switchCost: d.switchCost ?? null,
      windowCost: d.windowCost ?? null,
      roundCost: d.roundCost ?? edgeCost,
    };
  }
  return { sharedBits, switchCost: null, windowCost: null, roundCost: edgeCost };
}

/**
 * Classify why the walk terminated: did the observations alone identify the
 * set, or did the device-count bounds remove the last ambiguity (the problem's
 * "upper bound may save the final query" rule)?
 *
 * `transcript` is `[{ pid, observation }]` in round order.  We re-filter ALL
 * possible masks (ignoring the count bounds) by exactly those observations and
 * then ask whether the upper/lower bound alone would have made the set unique.
 */
export function classifyTermination(transcript, leafMask, ctx, bounds) {
  let candidates = [];
  for (let mask = 0; mask < 1 << ctx.n; mask += 1) candidates.push(mask);
  for (const step of transcript) {
    candidates = candidates.filter(
      (mask) => observationForMask(mask, step.pid, ctx).key === step.observation.key,
    );
  }
  const observationOnlyCount = candidates.length;
  const { minDevices, maxDevices } = bounds;
  const withinBounds = candidates.filter(
    (m) => popcount32(m) >= minDevices && popcount32(m) <= maxDevices,
  );
  const withUpper = candidates.filter((m) => popcount32(m) <= maxDevices);
  const withLower = candidates.filter((m) => popcount32(m) >= minDevices);

  const upperBoundDecisive =
    observationOnlyCount > 1 &&
    withUpper.length === 1 &&
    withUpper[0] === leafMask &&
    popcount32(leafMask) === maxDevices;
  const lowerBoundDecisive =
    observationOnlyCount > 1 &&
    withLower.length === 1 &&
    withLower[0] === leafMask &&
    popcount32(leafMask) === minDevices;
  const boundsDecisive = upperBoundDecisive || lowerBoundDecisive;

  let reason = 'observations-unique';
  if (upperBoundDecisive && lowerBoundDecisive) reason = 'both-count-bounds';
  else if (upperBoundDecisive) reason = 'upper-count-bound';
  else if (lowerBoundDecisive) reason = 'lower-count-bound';
  else if (withinBounds.length === 1 && observationOnlyCount > 1) reason = 'count-bounds';

  return {
    reason,
    observationsAloneUnique: observationOnlyCount === 1,
    observationOnlyCandidateCount: observationOnlyCount,
    boundedCandidateCount: withinBounds.length,
    upperBoundDecisive,
    lowerBoundDecisive,
    onlineDeviceCount: popcount32(leafMask),
    minDevices,
    maxDevices,
  };
}

/**
 * Walk a tree node for one concrete online mask.  Returns the per-round
 * observations, cost breakdown, total cost and termination annotation.
 *
 * Works with planner trees (`leaf: true` nodes carry `mask`) and with plain
 * baseline trees whose leaves omit `mask` (the identified set is then
 * reconstructed from the `single` replies on the path).
 */
export function walkInstance(tree, mask, ctx, costFn, bounds = { minDevices: 0, maxDevices: ctx.n }) {
  const rounds = [];
  const transcript = [];
  let node = tree;
  let previousPrefix = null;
  let totalCost = 0;
  let foundMask = 0;
  let steps = 0;

  while (node && node.leaf !== true) {
    steps += 1;
    if (steps > WALK_GUARD) {
      throw new PlannerError('tree walk exceeded guard limit (possible cycle)');
    }
    const pid = node.queryPrefixId;
    if (!Number.isInteger(pid) || pid < 0 || pid >= ctx.prefixes.length) {
      throw new PlannerError('tree node has invalid queryPrefixId');
    }
    const observation = observationForMask(mask, pid, ctx);
    const branch = node.branches?.find((b) => b.observation?.key === observation.key);
    if (!branch) {
      throw new PlannerError(
        `tree at prefix ${JSON.stringify(ctx.prefixes[pid])} has no branch for ` +
          `observation ${observation.key}`,
      );
    }
    const prefix = ctx.prefixes[pid];
    const edgeCost = branch.edgeCost;
    const breakdown = describeRound(costFn, prefix, previousPrefix, edgeCost);
    totalCost += edgeCost;
    if (observation.type === 'single') foundMask |= 1 << observation.addressIndex;

    rounds.push({
      round: rounds.length + 1,
      prefix,
      previousPrefix,
      sharedBits: breakdown.sharedBits,
      switchCost: breakdown.switchCost,
      windowCost: breakdown.windowCost,
      roundCost: breakdown.roundCost,
      observation: { type: observation.type, address: observation.address },
      cumulativeCost: totalCost,
    });
    transcript.push({ pid, observation });
    previousPrefix = prefix;
    node = branch.child;
  }

  if (!node || node.leaf !== true) {
    throw new PlannerError('tree walk did not reach a leaf');
  }
  const identifiedMask = Number.isInteger(node.mask) ? node.mask : foundMask;
  const termination = classifyTermination(transcript, identifiedMask, ctx, bounds);

  return {
    mask,
    onlineAddresses: maskToAddresses(mask, ctx.addresses),
    identifiedMask,
    identifiedAddresses: maskToAddresses(identifiedMask, ctx.addresses),
    totalCost,
    rounds,
    termination,
  };
}

/** Evaluate any compatible tree over an explicit list of masks. */
export function evaluateTreeOnMasks(tree, ctx, costFn, masks, bounds) {
  const traces = masks.map((mask) => walkInstance(tree, mask, ctx, costFn, bounds));
  const maxCost = traces.reduce((m, t) => Math.max(m, t.totalCost), 0);
  return { traces, maxCost };
}

/**
 * Exhaustively execute a solved planner result over every legal online set.
 * Confirms identity correctness for every instance, recomputes the true
 * worst-case cost of the embedded tree and collects all slowest traces.
 */
export function verifySolved(solved) {
  const { ctx, costFn, legalMasks, tree, bounds } = solved;
  const traces = legalMasks.map((mask) => walkInstance(tree, mask, ctx, costFn, bounds));

  for (const trace of traces) {
    if (trace.identifiedMask !== trace.mask) {
      throw new PlannerError(
        `plan mis-identified instance ${trace.onlineAddresses.join(',') || '(empty)'}: ` +
          `identified ${trace.identifiedAddresses.join(',') || '(empty)'}`,
      );
    }
    // Cross-check the reported per-round cost rows against the accumulated edge costs.
    let recomputed = 0;
    for (const row of trace.rounds) {
      if (typeof row.roundCost === 'number') recomputed += row.roundCost;
    }
    if (Math.abs(recomputed - trace.totalCost) > 1e-9) {
      throw new PlannerError('per-round cost rows do not sum to the trace total');
    }
  }

  const exhaustiveMaxCost = traces.reduce((m, t) => Math.max(m, t.totalCost), 0);
  const slowestTraces = traces.filter((t) => t.totalCost === exhaustiveMaxCost);
  const matches = Math.abs(exhaustiveMaxCost - solved.optimalWorstCost) < 1e-9;
  if (!matches) {
    throw new PlannerError(
      `DP worst cost ${solved.optimalWorstCost} disagrees with exhaustive tree execution ` +
        `${exhaustiveMaxCost}`,
    );
  }
  return {
    legalInstanceCount: legalMasks.length,
    traces,
    exhaustiveMaxCost,
    optimalWorstCost: solved.optimalWorstCost,
    matches,
    slowestTraces,
    slowest: slowestTraces[0] ?? null,
  };
}

/** Strip internal-only fields from a trace for the public report/JSON. */
export function publicTrace(trace) {
  if (!trace) return null;
  return {
    instance: {
      mask: trace.mask,
      addresses: trace.onlineAddresses,
    },
    totalCost: trace.totalCost,
    rounds: trace.rounds.map((row) => ({ ...row })),
    termination: { ...trace.termination },
  };
}
