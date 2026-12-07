// Feasible baseline plans used by tests and README comparisons.
//
// The sequential baseline queries every table address (as a prefix) in table
// order and proceeds to the next address regardless of the observation.  For
// a prefix-free table -- in particular fixed-length distinct addresses -- each
// full-address query has a singleton range, so the chain enumerates every
// legal set and its cost is the sum of the adjacent prefix-switch costs along
// the fixed order.  The optimiser is free to use shorter/shared prefixes and
// adaptive pruning and must never be worse on such tables.
//
// For mixed-length tables where one table address is a proper prefix of another
// entry, querying the short address may collide on the nested entries; this
// blind chain then no longer isolates the short entry and is only an
// executable cost reference, not a complete enumeration plan (the exact
// planner's identifiability guard rejects tables that are fundamentally
// ambiguous under the three-valued model).

import {
  buildPrefixContext,
  enumerateLegalMasks,
  observationForMask,
} from './prefix.js';
import { normalizeCost } from './cost.js';
import { evaluateTreeOnMasks } from './simulate.js';

const LEAF = Object.freeze({ leaf: true });

/**
 * Build the sequential full-address chain tree.
 * Returns `{ tree, ctx, costFn }`; evaluate with
 * {@link evaluateTreeOnMasks} or `walkInstance`.
 *
 * The chain is a correct complete enumeration for prefix-free (e.g.
 * fixed-length) tables.  On prefix-nested mixed-length tables it still walks
 * and charges costs but may fail to isolate a short table entry hidden behind
 * a collision; callers should only use its cost as a reference there.
 */
export function buildSequentialTree(addresses, costOptions) {
  const ctx = buildPrefixContext(addresses);
  const costFn = normalizeCost(costOptions);
  let continuation = LEAF;

  for (let i = ctx.addresses.length - 1; i >= 0; i -= 1) {
    const address = ctx.addresses[i];
    const pid = ctx.prefixId.get(address);
    if (pid === undefined) throw new Error(`internal error: prefix id missing for ${address}`);
    const previousPrefix = i === 0 ? null : ctx.addresses[i - 1];
    const edgeCost = costFn(address, previousPrefix);

    // Collect every observation class this query can produce over all masks so
    // the walker always finds a branch for concrete instances.
    const observationByKey = new Map();
    for (let mask = 0; mask < 1 << ctx.n; mask += 1) {
      const observation = observationForMask(mask, pid, ctx);
      if (!observationByKey.has(observation.key)) observationByKey.set(observation.key, observation);
    }
    const branches = [...observationByKey.values()].map((observation) => ({
      observation: { ...observation },
      edgeCost,
      child: continuation,
    }));

    continuation = {
      leaf: false,
      baseline: 'sequential-address-chain',
      queryPrefixId: pid,
      query: address,
      cost: edgeCost,
      branches,
    };
  }

  return { tree: continuation, ctx, costFn };
}

/** Convenience: build the sequential baseline and evaluate it on legal masks. */
export function evaluateSequentialBaseline({ addresses, minDevices = 0, maxDevices, cost }) {
  const { tree, ctx, costFn } = buildSequentialTree(addresses, cost);
  const bounds = { minDevices, maxDevices: maxDevices ?? ctx.n };
  const masks = enumerateLegalMasks(ctx.n, bounds.minDevices, bounds.maxDevices);
  const result = evaluateTreeOnMasks(tree, ctx, costFn, masks, bounds);
  return { ...result, bounds };
}
