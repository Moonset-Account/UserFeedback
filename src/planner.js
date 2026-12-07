// Exact adaptive enumeration planner.
//
// Model
// -----
// A *belief* is the sorted list of online-set masks still consistent with the
// transcript so far (each mask is an n-bit subset of the known address
// table; n is small).  A policy node chooses a binary prefix p; the bus returns
// one of the three observations; each observation refines the belief to the
// corresponding observation class.  The controller may stop as soon as the
// belief contains a single legal set -- this is exactly where the
// device-count bounds (and the single-address exclusion rule) remove the last
// query.
//
// For a belief B reached after previous prefix `prev`, the optimal
// worst-case additional cost satisfies
//
//   V(B, prev) = min over informative p of
//                  max over observation classes O of
//                    c(p, prev) + V(B_O, p)
//
// with V({M}, prev) = 0.  Every informative query splits B into at least two
// non-empty classes, so child beliefs are strict subsets and the recursion is
// a DAG; memoisation keys on the canonical sorted belief plus the previous
// prefix id (the only history that affects future switching costs).
//
// Queries with a single observation class are uninformative and omitted.
// For the documented default cost (a trie metric plus a positive per-round
// window cost) removing such a round never increases cost by the triangle
// inequality; the same recurrence is also optimised for arbitrary additive
// cost functions supplied by the caller.

import {
  PlannerError,
  buildPrefixContext,
  enumerateLegalMasks,
  normalizeBounds,
  observationForMask,
  findAmbiguousGroups,
  maskToAddresses,
} from './prefix.js';
import { normalizeCost, describeCostModel } from './cost.js';
import { verifySolved, publicTrace } from './simulate.js';

export const PLANNER_API_VERSION = 1;
const DEFAULT_MEMO_BUDGET = 1_200_000;

/**
 * Run the exact solver and return the internal solved structure (includes the
 * cost function and context used by the simulator).  Most callers want
 * {@link planEnumeration}, which returns the JSON-safe public report.
 */
export function solveEnumeration(options = {}) {
  const ctx = buildPrefixContext(options.addresses);
  const bounds = normalizeBounds(options.minDevices, options.maxDevices, ctx.n);
  const costFn = normalizeCost(options.cost);
  const memoBudget = Number.isInteger(options.memoBudget) ? options.memoBudget : DEFAULT_MEMO_BUDGET;

  const legalMasks = enumerateLegalMasks(ctx.n, bounds.minDevices, bounds.maxDevices)
    .sort((a, b) => a - b);

  // Soundness guard: every legal online set must be distinguishable from every
  // other by the allowed prefix observations.  Fixed-length address tables
  // always pass: querying a full address isolates that entry.  Mixed-length
  // tables where one table address is a proper prefix of others can contain
  // permanently ambiguous sets (the shorter device is hidden behind a
  // collision), in which case no tree can enumerate all legal sets and we fail
  // explicitly instead of returning a wrong plan.
  const ambiguous = findAmbiguousGroups(legalMasks, ctx);
  if (ambiguous.length > 0) {
    const examples = ambiguous
      .slice(0, 3)
      .map((group) =>
        group
          .map((mask) => `{${maskToAddresses(mask, ctx.addresses).join(',')}}`)
          .join(' == '),
      )
      .join('; ');
    throw new PlannerError(
      'address table is not identifiable under the empty/single/collision prefix model: ' +
        `some legal online sets produce identical observations for every prefix query ` +
        `(e.g. ${examples}). Use fixed-length addresses or remove table entries that are ` +
        'proper prefixes of other entries which may be online together.',
    );
  }

  const memo = new Map();
  const stats = { memoStates: 0, memoEntries: 0, queryEvaluations: 0, informativeQueryChoices: 0 };

  /**
   * @param {number[]} belief sorted unique address-masks
   * @param {number} prevPrefixId -1 on the first round (no previous prefix)
   */
  function solveBelief(belief, prevPrefixId) {
    if (belief.length === 1) {
      return { leaf: true, cost: 0, mask: belief[0] };
    }

    const key = `${belief.join(',')}#${prevPrefixId}`;
    const cached = memo.get(key);
    if (cached !== undefined) return cached;
    stats.memoStates += 1;
    if (stats.memoStates > memoBudget) {
      throw new PlannerError(
        `planner state budget (${memoBudget}) exceeded for ${ctx.n} addresses; the exact ` +
          'minimax search is too large for this configuration. Reduce the address table or ' +
          'tighten the device-count bounds (or pass a larger memoBudget).',
      );
    }

    let best = null;

    for (let pid = 0; pid < ctx.prefixes.length; pid += 1) {
      stats.queryEvaluations += 1;
      const groups = new Map(); // observation key -> { observation, masks }
      for (const mask of belief) {
        const observation = observationForMask(mask, pid, ctx);
        let group = groups.get(observation.key);
        if (group === undefined) {
          group = { observation, masks: [] };
          groups.set(observation.key, group);
        }
        group.masks.push(mask);
      }

      // A query whose observation is identical for every belief instance
      // carries no information; see module header for why it is dominated.
      if (groups.size < 2) continue;
      stats.informativeQueryChoices += 1;

      const previousPrefix = prevPrefixId < 0 ? null : ctx.prefixes[prevPrefixId];
      const edgeCost = costFn(ctx.prefixes[pid], previousPrefix);
      if (typeof edgeCost !== 'number' || !Number.isFinite(edgeCost) || edgeCost < 0) {
        throw new PlannerError('cost function must return a finite non-negative number');
      }

      const branches = [];
      let worstBranchCost = 0;
      for (const group of groups.values()) {
        const child = solveBelief(group.masks, pid);
        const branchCost = edgeCost + child.cost;
        if (branchCost > worstBranchCost) worstBranchCost = branchCost;
        branches.push({
          observation: {
            type: group.observation.type,
            key: group.observation.key,
            prefix: group.observation.prefix,
            addressIndex: group.observation.addressIndex,
            address: group.observation.address,
          },
          edgeCost,
          child,
        });
      }

      // Prefix ids are iterated in deterministic (length, lexical) order and
      // we only replace on a strictly smaller worst cost, so ties resolve
      // deterministically to the earliest prefix id.
      const node = {
        leaf: false,
        queryPrefixId: pid,
        query: ctx.prefixes[pid],
        cost: worstBranchCost,
        branches,
      };
      if (best === null || worstBranchCost < best.cost) best = node;
    }

    if (best === null) {
      throw new PlannerError(
        'no informative prefix query could split a belief with more than one legal set; ' +
          'the identifiability guard should have rejected this table earlier',
      );
    }
    memo.set(key, best);
    stats.memoEntries += 1;
    return best;
  }

  const tree = solveBelief(legalMasks, -1);

  return {
    ctx,
    costFn,
    bounds,
    legalMasks,
    tree,
    optimalWorstCost: tree.cost,
    stats: { ...stats },
  };
}

/**
 * Build the public adaptive enumeration plan for an address table and device
 * count bounds.
 *
 * @param {object} options
 * @param {string[]} options.addresses - known binary address table (>=1 unique)
 * @param {number} [options.minDevices=0] - lower bound on online devices
 * @param {number} [options.maxDevices=addresses.length] - upper bound
 * @param {Function|object} [options.cost] - cost function or cost-model options
 *        (`{ model:'trie-distance'|'suffix-resend'|'flat', windowCost?, bitCost? }`)
 * @param {number} [options.memoBudget] - safety cap on DP states
 * @returns {object} JSON-safe report with the optimal tree, the verified
 *   exhaustive result and the slowest instance's round-by-round observations.
 */
export function planEnumeration(options = {}) {
  const solved = solveEnumeration(options);
  const verification = verifySolved(solved);

  return {
    apiVersion: PLANNER_API_VERSION,
    addresses: solved.ctx.addresses,
    prefixes: solved.ctx.prefixes,
    minDevices: solved.bounds.minDevices,
    maxDevices: solved.bounds.maxDevices,
    costModel: describeCostModel(solved.costFn),
    optimalWorstCost: solved.optimalWorstCost,
    tree: solved.tree,
    stats: solved.stats,
    verification: {
      legalInstanceCount: verification.legalInstanceCount,
      exhaustiveMaxCost: verification.exhaustiveMaxCost,
      optimalMatchesExhaustive: verification.matches,
      slowestInstanceCount: verification.slowestTraces.length,
    },
    slowest: publicTrace(verification.slowest),
    slowestTraces: verification.slowestTraces.map(publicTrace),
  };
}
