/**
 * Independent brute-force oracle for the segmented recurrence.
 *
 * Deliberately simple and direct: every step is simulated one by one with the
 * segment owning that absolute step. Used by the test suite and by
 * scripts/verify.mjs to cross-check the BigInt exponentiation / backward
 * AP propagation on small synthetic instances where full enumeration is
 * feasible.
 */

export function toSegs(segments) {
  return segments.map((s) => ({
    a: BigInt(s.a),
    b: BigInt(s.b),
    m: BigInt(s.mod ?? s.modulus ?? s.m),
    n: BigInt(s.steps ?? s.n ?? s.count),
  }));
}

export function cumulativeEnds(segs) {
  const ends = [];
  let acc = 0n;
  for (const s of segs) {
    acc += s.n;
    ends.push(acc);
  }
  return ends;
}

function ownerIndex(ends, step) {
  // first index with ends[i] >= step
  let lo = 0;
  let hi = ends.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (ends[mid] < step) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

function reduce(x, m) {
  const r = x % m;
  return r < 0n ? r + m : r;
}

/** Simulate R_to from R_from = start by applying steps from+1 .. to. */
export function bruteForward(segments, from, to, start) {
  const segs = toSegs(segments);
  const ends = cumulativeEnds(segs);
  const L = BigInt(from);
  const R = BigInt(to);
  let x = BigInt(start);
  for (let t = L + 1n; t <= R; t += 1n) {
    const i = ownerIndex(ends, t);
    if (i >= segs.length) throw new Error(`oracle: step ${t} beyond layout`);
    const s = segs[i];
    x = reduce(s.a * x + s.b, s.m);
  }
  return x;
}

/** Domain bound for readings at absolute time `time` (mirrors engine semantics). */
export function bruteDomain(segments, time) {
  const segs = toSegs(segments);
  const ends = cumulativeEnds(segs);
  const t = BigInt(time);
  const total = ends.length ? ends[ends.length - 1] : 0n;
  if (segs.length === 0 || total === 0n) return 1n;
  if (t === 0n) return segs[ownerIndex(ends, 1n)].m;
  return segs[ownerIndex(ends, t)].m;
}

/**
 * Enumerate every canonical source x in [0, domain(from)) that maps to `end`
 * at `to`. Returns a sorted array of BigInt.
 */
export function bruteInverse(segments, from, to, end) {
  const L = BigInt(from);
  const R = BigInt(to);
  const y = BigInt(end);
  // Zero-length interval is the identity operator: the source is the end value.
  if (L === R) return [y];
  const D = bruteDomain(segments, L);
  const expected = [];
  for (let x = 0n; x < D; x += 1n) {
    if (bruteForward(segments, L, R, x) === y) expected.push(x);
  }
  return expected;
}

/** Enumerate the union of an AP list into a sorted unique BigInt array. */
export function enumerateAPs(aps) {
  const seen = new Set();
  for (const ap of aps) {
    for (const v of ap) seen.add(BigInt(v));
  }
  return [...seen].sort((x, y) => (x < y ? -1 : x > y ? 1 : 0));
}

/** Deterministic small PRNG so randomized cases are reproducible. */
export function mulberry32(seed) {
  let a = seed >>> 0;
  return function random() {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * Generate a random small synthetic segment list. Moduli stay tiny so brute
 * force is exact and fast; coefficients may be negative and non-invertible.
 */
export function randomSegments(rng, opts = {}) {
  const count = opts.count ?? (1 + Math.floor(rng() * 4)); // 1..4
  const maxMod = opts.maxMod ?? 10;
  const maxSteps = opts.maxSteps ?? 6;
  const segs = [];
  for (let i = 0; i < count; i += 1) {
    const mod = 1 + Math.floor(rng() * maxMod); // 1..maxMod
    const r = rng();
    let a;
    if (r < 0.35) a = Math.floor(rng() * (mod + 1)); // 0..mod (often shares factors)
    else if (r < 0.6) a = 1 + Math.floor(rng() * (mod - 1)); // 1..mod-1
    else a = -Math.floor(rng() * 4); // negative coefficients
    const b = Math.floor(rng() * (mod + 2)) - 1; // may be negative
    const steps = Math.floor(rng() * (maxSteps + 1)); // 0..maxSteps
    segs.push({ a, b, mod, steps });
  }
  return segs;
}

/** Total step count of a segment list as BigInt. */
export function totalSteps(segments) {
  return toSegs(segments).reduce((acc, s) => acc + s.n, 0n);
}
