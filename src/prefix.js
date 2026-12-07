// Binary-prefix trie context and the three-valued bus observation model.
//
// Addresses are binary strings (fixed or mixed length).  A queried prefix p
// matches every table address that starts with p.  The single response window
// yields exactly one of:
//   - 'empty'     : no online device matches p;
//   - 'single'    : exactly one online device matches p; its full address is
//                   decoded in the reply (the observation carries it), and
//                   every other table address under p is thereby excluded;
//   - 'collision' : at least two online devices match p (garbled reply).

export const MAX_ADDRESSES = 20;

export class PlannerError extends Error {}

/** Validate and de-duplicate the address table.  Returns a fresh array. */
export function normalizeAddresses(addresses) {
  if (!Array.isArray(addresses) || addresses.length === 0) {
    throw new PlannerError('addresses must be a non-empty array of binary strings');
  }
  if (addresses.length > MAX_ADDRESSES) {
    throw new PlannerError(
      `address space is limited to ${MAX_ADDRESSES} addresses for the exact planner (got ${addresses.length})`,
    );
  }
  const out = [];
  const seen = new Set();
  for (const address of addresses) {
    if (typeof address !== 'string' || !/^[01]+$/.test(address)) {
      throw new PlannerError(
        `each address must be a non-empty binary string of 0/1, got ${JSON.stringify(address)}`,
      );
    }
    if (seen.has(address)) {
      throw new PlannerError(`duplicate address in table: ${address}`);
    }
    seen.add(address);
    out.push(address);
  }
  return out;
}

/** Exact popcount for the 32-bit masks used here (n <= 20). */
export function popcount32(x) {
  let v = x | 0;
  v = v - ((v >>> 1) & 0x55555555);
  v = (v & 0x33333333) + ((v >>> 2) & 0x33333333);
  return (((v + (v >>> 4)) & 0x0f0f0f0f) * 0x01010101) >>> 24;
}

/**
 * Build the finite query universe: the root prefix "" plus every distinct
 * prefix of every table address.  Prefixes are ordered by (length, lexical)
 * so tie-breaking and reported query ids are deterministic.
 *
 * For each prefix we precompute `rangeMask[pid]`: bit i is set iff
 * `addresses[i]` has the prefix.
 */
export function buildPrefixContext(addresses) {
  const list = normalizeAddresses(addresses);
  const n = list.length;
  const prefixSet = new Set(['']);
  for (const address of list) {
    for (let len = 1; len <= address.length; len += 1) {
      prefixSet.add(address.slice(0, len));
    }
  }
  const prefixes = [...prefixSet].sort(
    (a, b) => a.length - b.length || (a < b ? -1 : a > b ? 1 : 0),
  );
  const prefixId = new Map(prefixes.map((p, i) => [p, i]));
  const rangeMask = prefixes.map((prefix) => {
    let mask = 0;
    for (let i = 0; i < n; i += 1) {
      if (list[i].startsWith(prefix)) mask |= 1 << i;
    }
    return mask;
  });
  return { addresses: list, n, prefixes, prefixId, rangeMask };
}

/**
 * The observation produced by online set `mask` (bit i = addresses[i] online)
 * when querying prefix id `pid`.
 *
 * The returned object is JSON-safe and carries a stable grouping `key`:
 * `E:<pid>`, `C:<pid>` or `S:<pid>:<addressIndex>`.
 */
export function observationForMask(mask, pid, ctx) {
  const hit = mask & ctx.rangeMask[pid];
  const count = popcount32(hit);
  const prefix = ctx.prefixes[pid];
  if (count === 0) {
    return { type: 'empty', key: `E:${pid}`, prefix, addressIndex: -1, address: null };
  }
  if (count === 1) {
    const addressIndex = 31 - Math.clz32(hit);
    return {
      type: 'single',
      key: `S:${pid}:${addressIndex}`,
      prefix,
      addressIndex,
      address: ctx.addresses[addressIndex],
    };
  }
  return { type: 'collision', key: `C:${pid}`, prefix, addressIndex: -1, address: null };
}

/** Keep only belief masks whose observation at `pid` equals `observation`. */
export function filterBeliefByObservation(belief, observation, pid, ctx) {
  return belief.filter((mask) => observationForMask(mask, pid, ctx).key === observation.key);
}

/** Validate and normalise the device-count bounds. */
export function normalizeBounds(minDevices, maxDevices, n) {
  const min = minDevices === undefined || minDevices === null ? 0 : minDevices;
  const max = maxDevices === undefined || maxDevices === null ? n : maxDevices;
  if (!Number.isInteger(min) || !Number.isInteger(max)) {
    throw new PlannerError('minDevices and maxDevices must be integers');
  }
  if (min < 0 || max < 0) throw new PlannerError('device count bounds must be non-negative');
  if (min > max) throw new PlannerError(`minDevices (${min}) > maxDevices (${max})`);
  if (min > n || max > n) {
    throw new PlannerError(`device count bounds must lie within [0, ${n}]`);
  }
  return { minDevices: min, maxDevices: max };
}

/** All bit masks `m` with `minDevices <= popcount(m) <= maxDevices`. */
export function enumerateLegalMasks(n, minDevices, maxDevices) {
  const { minDevices: lo, maxDevices: hi } = normalizeBounds(minDevices, maxDevices, n);
  const masks = [];
  const total = 1 << n;
  for (let mask = 0; mask < total; mask += 1) {
    const count = popcount32(mask);
    if (count >= lo && count <= hi) masks.push(mask);
  }
  return masks;
}

/** Address indices (in table order) set in a mask. */
export function maskToAddresses(mask, addresses) {
  const out = [];
  for (let i = 0; i < addresses.length; i += 1) {
    if (mask & (1 << i)) out.push(addresses[i]);
  }
  return out;
}

/**
 * Complete observation vector of an online set across the whole query
 * universe: one stable grouping key per prefix.  Two masks with equal vectors
 * can never be distinguished by any adaptive prefix tree under the
 * empty/single/collision model.
 */
export function observationVector(mask, ctx) {
  let vector = '';
  for (let pid = 0; pid < ctx.prefixes.length; pid += 1) {
    vector += observationForMask(mask, pid, ctx).key;
    if (pid < ctx.prefixes.length - 1) vector += '|';
  }
  return vector;
}

/**
 * Partition masks by their full observation vector and return every group
 * with more than one mask.  Non-empty results mean the enumeration problem
 * is ill-posed for this table (typically a shorter table address is a prefix
 * of other table addresses that can be online together and permanently mask
 * it behind collisions).  Fixed-length address tables always pass: querying a
 * full address isolates that entry.
 */
export function findAmbiguousGroups(masks, ctx) {
  const groups = new Map();
  for (const mask of masks) {
    const vector = observationVector(mask, ctx);
    let group = groups.get(vector);
    if (group === undefined) {
      group = [];
      groups.set(vector, group);
    }
    group.push(mask);
  }
  return [...groups.values()].filter((group) => group.length > 1);
}
