// Independent reference minimax oracle for the planner tests.
//
// This module deliberately does NOT import the implementation under test.
// It re-derives the prefix universe, observation keys, cost formulas and the
// belief-state minimax recurrence in its own straightforward style, so that
// cross-checking `planEnumeration` against it catches representation or
// recurrence bugs in src/planner.js.
//
// Scope: tiny synthetic fixed-length tables (and a few benign mixed-length
// ones).  The oracle is intentionally simple (string keys, array beliefs).

export function lcpLength(a, b) {
  const n = Math.min(a.length, b.length);
  let i = 0;
  while (i < n && a[i] === b[i]) i += 1;
  return i;
}

export function trieDistance(p, q) {
  return p.length + (q ?? '').length - 2 * lcpLength(p, q ?? '');
}

/** Build a standalone cost function from a model spec (mirrors src/cost.js). */
export function oracleCost(spec = {}) {
  const model = spec.model ?? 'trie-distance';
  const windowCost = spec.windowCost ?? 1;
  const bitCost = spec.bitCost ?? 1;
  if (model === 'flat') {
    return () => windowCost;
  }
  if (model === 'suffix-resend') {
    return (p, prev) => windowCost + bitCost * (p.length - lcpLength(p, prev ?? ''));
  }
  // trie-distance (default)
  return (p, prev) => windowCost + bitCost * trieDistance(p, prev);
}

function popcount(x) {
  let c = 0;
  while (x) {
    x &= x - 1;
    c += 1;
  }
  return c;
}

function buildWorld(addresses) {
  const n = addresses.length;
  const prefixSet = new Set(['']);
  for (const a of addresses) {
    for (let i = 1; i <= a.length; i += 1) prefixSet.add(a.slice(0, i));
  }
  const prefixes = [...prefixSet].sort(
    (a, b) => a.length - b.length || (a < b ? -1 : a > b ? 1 : 0),
  );
  const rangeMask = prefixes.map((p) => {
    let m = 0;
    addresses.forEach((a, i) => {
      if (a.startsWith(p)) m |= 1 << i;
    });
    return m;
  });
  return { n, prefixes, rangeMask };
}

function obsKey(mask, pid, world) {
  const hit = mask & world.rangeMask[pid];
  const c = popcount(hit);
  if (c === 0) return `E:${pid}`;
  if (c === 1) {
    let idx = 0;
    while (((hit >> idx) & 1) === 0) idx += 1;
    return `S:${pid}:${idx}`;
  }
  return `C:${pid}`;
}

/**
 * Exact optimal worst-case cost via memoised minimax over explicit belief
 * arrays.  Returns just the scalar optimum (the src implementation is checked
 * against this number).
 */
export function oracleOptimalWorst({ addresses, minDevices = 0, maxDevices = addresses.length, cost }) {
  const world = buildWorld(addresses);
  const costFn = typeof cost === 'function' ? cost : oracleCost(cost ?? {});
  const legal = [];
  for (let m = 0; m < 1 << world.n; m += 1) {
    const k = popcount(m);
    if (k >= minDevices && k <= maxDevices) legal.push(m);
  }
  legal.sort((a, b) => a - b);

  const memo = new Map();

  function value(belief, prevPid) {
    if (belief.length === 1) return 0;
    const key = `${belief.join(',')}@${prevPid}`;
    const hit = memo.get(key);
    if (hit !== undefined) return hit;

    let best = Infinity;
    for (let pid = 0; pid < world.prefixes.length; pid += 1) {
      const groups = new Map();
      for (const m of belief) {
        const k = obsKey(m, pid, world);
        if (!groups.has(k)) groups.set(k, []);
        groups.get(k).push(m);
      }
      if (groups.size < 2) continue; // uninformative query, dominated under the metric cost
      const prev = prevPid < 0 ? null : world.prefixes[prevPid];
      const edge = costFn(world.prefixes[pid], prev);
      let worst = 0;
      for (const group of groups.values()) {
        const child = value(group, pid);
        worst = Math.max(worst, edge + child);
      }
      if (worst < best) best = worst;
    }
    memo.set(key, best);
    return best;
  }

  return value(legal, -1);
}

/** Deterministic seeded RNG (mulberry32) for reproducible synthetic tables. */
export function seededRandom(seed) {
  let a = seed >>> 0;
  return function random() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Generate a random fixed-length binary address table with unique entries. */
export function randomFixedTable(n, length, seed) {
  const rand = seededRandom(seed);
  const used = new Set();
  const out = [];
  let guard = 0;
  while (out.length < n) {
    guard += 1;
    if (guard > 10000) throw new Error('failed to generate unique table');
    let s = '';
    for (let i = 0; i < length; i += 1) s += rand() < 0.5 ? '0' : '1';
    if (!used.has(s)) {
      used.add(s);
      out.push(s);
    }
  }
  return out;
}

export const GOLDEN_A4 = ['00', '01', '10', '11'];
export const CAP_TABLE = ['000', '001', '010', '100'];
