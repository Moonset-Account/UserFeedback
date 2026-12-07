// Cost models for switching the queried binary prefix between rounds.
//
// The problem statement fixes only the shape of the cost: the cost of a
// round depends on how many bits the new prefix shares with the previous
// one.  The planner itself is agnostic to the exact formula: it optimises the
// minimax tree for any additive per-edge cost `(prefix, previousPrefix) =>
// number`.  This module supplies the documented default interpretation and a
// couple of ready-made presets.

/**
 * Length of the longest common prefix of two binary prefix strings.
 * `null`/`undefined` previous prefix (first round) is treated as the root
 * prefix `""`, so the shared count is 0.
 */
export function sharedBitCount(prefix, previousPrefix) {
  const q = previousPrefix ?? '';
  const n = Math.min(prefix.length, q.length);
  let i = 0;
  while (i < n && prefix.charCodeAt(i) === q.charCodeAt(i)) i += 1;
  return i;
}

/**
 * Distance between two prefix nodes in the binary trie:
 * `|p| + |q| - 2 * lcp(p, q)`.  It is exactly the number of trie edges on
 * the path between the two prefix nodes, hence a metric (triangle inequality
 * holds).  This makes a zero-information "repositioning" query never useful:
 * deleting it cannot increase the total cost.
 */
export function trieDistance(prefix, previousPrefix) {
  const q = previousPrefix ?? '';
  return prefix.length + q.length - 2 * sharedBitCount(prefix, q);
}

function describeFrom(fn, prefix, previousPrefix) {
  const prev = previousPrefix ?? '';
  const sharedBits = sharedBitCount(prefix, prev);
  return {
    sharedBits,
    switchCost: fn.switchCost(prefix, prev),
    windowCost: fn.windowCost,
    roundCost: fn(prefix, previousPrefix),
  };
}

/**
 * Default round cost.
 *
 *   roundCost(p, prev) = windowCost + bitCost * trieDistance(p, prev)
 *
 * Every round occupies the single response window (`windowCost`, default 1)
 * and switching to prefix `p` re-traverses the non-shared part of the trie
 * from the previous prefix `prev`; that part has `trieDistance` edges.  On
 * the first round `prev` is the root `""`, so the full length of `p` is
 * charged.  With the defaults the golden case in the test suite has integer
 * costs and an exactly hand-computed optimum.
 */
export function createTrieDistanceCost(options = {}) {
  const windowCost = options.windowCost ?? 1;
  const bitCost = options.bitCost ?? 1;
  const fn = (prefix, previousPrefix) =>
    windowCost + bitCost * trieDistance(prefix, previousPrefix);
  fn.model = 'trie-distance';
  fn.windowCost = windowCost;
  fn.bitCost = bitCost;
  fn.switchCost = (prefix, previousPrefix) =>
    bitCost * trieDistance(prefix, previousPrefix);
  fn.describe = (prefix, previousPrefix) => describeFrom(fn, prefix, previousPrefix);
  return fn;
}

/**
 * Alternative directional switching cost: only the suffix of the
 * destination prefix beyond the shared part is charged
 * (`|p| - lcp(p, prev)`).  Also depends only on the shared-bit count; the
 * planner optimises against it identically.
 */
export function createSuffixResendCost(options = {}) {
  const windowCost = options.windowCost ?? 1;
  const bitCost = options.bitCost ?? 1;
  const suffixEdges = (prefix, previousPrefix) =>
    prefix.length - sharedBitCount(prefix, previousPrefix);
  const fn = (prefix, previousPrefix) =>
    windowCost + bitCost * suffixEdges(prefix, previousPrefix);
  fn.model = 'suffix-resend';
  fn.windowCost = windowCost;
  fn.bitCost = bitCost;
  fn.switchCost = suffixEdges;
  fn.describe = (prefix, previousPrefix) => describeFrom(fn, prefix, previousPrefix);
  return fn;
}

/**
 * Flat per-round cost: switching is free (or its weight is zero), so the
 * objective is the minimax number of rounds.  Useful as a baseline and for
 * differential tests.
 */
export function createFlatRoundCost(options = {}) {
  const windowCost = options.windowCost ?? 1;
  const fn = () => windowCost;
  fn.model = 'flat';
  fn.windowCost = windowCost;
  fn.bitCost = 0;
  fn.switchCost = () => 0;
  fn.describe = (prefix, previousPrefix) => ({
    sharedBits: sharedBitCount(prefix, previousPrefix ?? ''),
    switchCost: 0,
    windowCost,
    roundCost: windowCost,
  });
  return fn;
}

/**
 * Normalise the `cost` option of {@link planEnumeration} into a callable with
 * an optional `describe` helper.
 *
 * Accepted forms:
 *  - `undefined` -> {@link createTrieDistanceCost} with defaults;
 *  - a function `(prefix, previousPrefix | null) => number` (it may carry a
 *    `.describe(prefix, previousPrefix)` method for rich trace rows);
 *  - an options object `{ model?: 'trie-distance' | 'suffix-resend' |
 *    'flat', windowCost?, bitCost? }`.
 */
export function normalizeCost(cost) {
  if (cost === undefined || cost === null) return createTrieDistanceCost();
  if (typeof cost === 'function') return cost;
  if (typeof cost === 'object') {
    const model = cost.model ?? 'trie-distance';
    if (model === 'trie-distance') return createTrieDistanceCost(cost);
    if (model === 'suffix-resend') return createSuffixResendCost(cost);
    if (model === 'flat') return createFlatRoundCost(cost);
    throw new Error(`unknown cost model: ${String(model)}`);
  }
  throw new Error('cost must be a function or a cost-options object');
}

/** Human-readable description of a normalised cost for reports. */
export function describeCostModel(costFn) {
  return {
    model: costFn.model ?? 'custom-function',
    windowCost: costFn.windowCost ?? null,
    bitCost: costFn.bitCost ?? null,
  };
}
