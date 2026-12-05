/**
 * Telemetry segmented recurrence execution engine.
 *
 * Model
 * -----
 * The timeline is split into ordered segments. Segment i has integer
 * coefficients (a_i, b_i), a positive modulus m_i (may be composite) and a
 * step count n_i (may be as large as trillions or far bigger, represented as
 * BigInt). On every step the counter evolves as
 *
 *     x <- (a_i * x + b_i) mod m_i
 *
 * and the residue is taken with that segment's own modulus. Consecutive
 * segments may use *different* moduli; a value leaving segment i is an ordinary
 * integer in [0, m_i), and the next segment reduces it with its own modulus.
 *
 * Public entry points
 * -------------------
 *   const engine = new TelemetryEngine([{ a, b, mod, steps }, ...]);
 *   engine.forward(start, at)                 // reading at absolute time `at`
 *   engine.forwardInterval(from, to, value)   // interval forward operator
 *   engine.inverseToStart(to, end)            // all sources at time 0
 *   engine.inverseInterval(from, to, end)     // all sources at `from`
 *   engine.replaceSegment(i, seg)             // mid-stream replacement
 *
 * Inverse answers are unions of ArithmeticProgression objects
 * `{ first, step, count }` (all BigInt), i.e. the compact set
 * `{ first + k*step : 0 <= k < count }`. No modular inverse of `a` is ever
 * assumed: solvability of `a*x ≡ y-b (mod m)` is decided with
 * d = gcd(a, m), and the d solutions form one arithmetic progression with
 * step m/d.
 *
 * Zero dependencies, ESM, BigInt throughout.
 */

export const ENGINE_VERSION = '1.0.0';

/* ------------------------------------------------------------------ */
/* BigInt helpers                                                      */
/* ------------------------------------------------------------------ */

/** Convert a number / bigint / decimal-string to a BigInt integer. */
export function asBigInt(value, name = 'value') {
  if (typeof value === 'bigint') return value;
  if (typeof value === 'number') {
    if (!Number.isFinite(value) || !Number.isInteger(value)) {
      throw new TypeError(`${name} must be an integer (number) or BigInt, received ${String(value)}`);
    }
    return BigInt(value);
  }
  if (typeof value === 'string') {
    const t = value.trim();
    if (/^[+-]?\d+$/.test(t)) return BigInt(t);
  }
  throw new TypeError(`${name} must be an integer or BigInt, received ${String(value)}`);
}

/** Canonical non-negative remainder: 0 <= mod(n, m) < m, m > 0. */
export function mod(n, m) {
  const mm = asBigInt(m, 'modulus');
  if (mm <= 0n) throw new RangeError(`modulus must be a positive integer, received ${m}`);
  const nn = asBigInt(n, 'integer');
  const r = nn % mm;
  return r < 0n ? r + mm : r;
}

/** Greatest common divisor of two integers (always non-negative). */
export function gcdBig(a, b) {
  let x = asBigInt(a, 'a') < 0n ? -asBigInt(a, 'a') : asBigInt(a, 'a');
  let y = asBigInt(b, 'b') < 0n ? -asBigInt(b, 'b') : asBigInt(b, 'b');
  while (y !== 0n) {
    const t = x % y;
    x = y;
    y = t;
  }
  return x;
}

/** Ceiling of a/b for positive b. */
function ceilDiv(a, b) {
  return (asBigInt(a, 'a') + b - 1n) / b;
}

/**
 * Modular inverse of `a` modulo `m`; caller guarantees gcd(a, m) = 1.
 * For m === 1 the only residue is 0 and the inverse is defined as 0.
 */
export function modInverse(a, m) {
  const mm = asBigInt(m, 'm');
  if (mm <= 0n) throw new RangeError(`modulus must be positive, received ${m}`);
  if (mm === 1n) return 0n;
  const aa = mod(a, mm);
  let oldR = aa;
  let r = mm;
  let oldS = 1n;
  let s = 0n;
  while (r !== 0n) {
    const q = oldR / r;
    const nextR = oldR - q * r;
    oldR = r;
    r = nextR;
    const nextS = oldS - q * s;
    oldS = s;
    s = nextS;
  }
  if (oldR !== 1n) {
    throw new Error(`modular inverse does not exist: gcd(${aa}, ${mm}) = ${oldR}`);
  }
  return mod(oldS, mm);
}

/* ------------------------------------------------------------------ */
/* Arithmetic progression set                                          */
/* ------------------------------------------------------------------ */

/**
 * A compact arithmetic-progression set:
 *   { first + k * step | k = 0, 1, ..., count - 1 }
 * All fields are BigInt. `count` may be enormous (e.g. a gcd-sized class);
 * the elements are never materialised unless explicitly enumerated.
 */
export class ArithmeticProgression {
  constructor(first, step, count) {
    this.first = asBigInt(first, 'first');
    this.step = asBigInt(step, 'step');
    this.count = asBigInt(count, 'count');
    if (this.step <= 0n) throw new RangeError('ArithmeticProgression step must be positive');
    if (this.count < 0n) throw new RangeError('ArithmeticProgression count must be non-negative');
  }

  /** Number of elements (BigInt). */
  get size() {
    return this.count;
  }

  /** Last element; returns `first` for an empty progression (count 0). */
  get last() {
    if (this.count === 0n) return this.first;
    return this.first + (this.count - 1n) * this.step;
  }

  /** Whether `x` belongs to the set (exact BigInt arithmetic). */
  has(x) {
    const xx = asBigInt(x, 'x');
    if (this.count === 0n || xx < this.first) return false;
    const d = xx - this.first;
    if (d % this.step !== 0n) return false;
    return d / this.step < this.count;
  }

  /** Lazy iterator over elements. Do not exhaust on trillion-wide sets. */
  *[Symbol.iterator]() {
    for (let k = 0n; k < this.count; k += 1n) {
      yield this.first + k * this.step;
    }
  }

  /** Materialise up to `limit` elements (default: all — only for small sets). */
  toArray(limit) {
    const out = [];
    if (limit === undefined || limit === null) {
      for (const v of this) out.push(v);
    } else {
      const max = asBigInt(limit, 'limit');
      let i = 0n;
      for (const v of this) {
        if (i >= max) break;
        out.push(v);
        i += 1n;
      }
    }
    return out;
  }

  /** Sorted unique BigInt array of the union of a list of progressions. */
  static unionToArray(aps) {
    const seen = new Set();
    for (const ap of aps) {
      for (const v of ap) seen.add(v);
    }
    return [...seen].sort((x, y) => (x < y ? -1 : x > y ? 1 : 0));
  }

  toJSON() {
    return { first: this.first.toString(), step: this.step.toString(), count: this.count.toString() };
  }

  toString() {
    if (this.count === 0n) return `AP(empty)`;
    return `AP{${this.first} + k*${this.step}, 0 <= k < ${this.count}}`;
  }
}

export const AP = ArithmeticProgression;

/* ------------------------------------------------------------------ */
/* Affine maps over a single modulus                                   */
/* ------------------------------------------------------------------ */

/**
 * Compose affine maps: returns `after ∘ before` modulo `m`.
 * A map is represented as `{ A, B }` with `x -> (A*x + B) mod m`.
 */
export function composeAffine(after, before, m) {
  const mm = asBigInt(m, 'mod');
  if (mm <= 0n) throw new RangeError(`modulus must be positive, received ${m}`);
  const aA = asBigInt(after.A, 'after.A');
  const aB = asBigInt(after.B, 'after.B');
  const bA = asBigInt(before.A, 'before.A');
  const bB = asBigInt(before.B, 'before.B');
  return {
    A: mod(aA * bA, mm),
    B: mod(aA * bB + aB, mm),
  };
}

/**
 * Compute the n-fold iterate of `f(x) = (a*x + b) mod m` by binary
 * exponentiation of affine pairs. O(log n) modular multiplications; safe for
 * n in the trillions or far beyond.
 */
export function affinePower(a, b, m, steps) {
  const mm = asBigInt(m, 'mod');
  if (mm <= 0n) throw new RangeError(`modulus must be positive, received ${m}`);
  let n = asBigInt(steps, 'steps');
  if (n < 0n) throw new RangeError(`steps must be non-negative, received ${steps}`);

  let A = mod(a, mm);
  let B = mod(b, mm);
  // Identity map: x -> x. Under m === 1 every residue is 0 anyway.
  let RA = 1n % mm;
  let RB = 0n;

  while (n > 0n) {
    if ((n & 1n) === 1n) {
      // R := base ∘ R
      const nextRA = mod(A * RA, mm);
      const nextRB = mod(A * RB + B, mm);
      RA = nextRA;
      RB = nextRB;
    }
    // base := base ∘ base
    const nextA = mod(A * A, mm);
    const nextB = mod(A * B + B, mm);
    A = nextA;
    B = nextB;
    n >>= 1n;
  }
  return { A: RA, B: RB };
}

export const powerAffine = affinePower;

/** Apply an affine pair `{A,B}` (already reduced modulo m) to x. */
export function applyAffine(pair, x, m) {
  const mm = asBigInt(m, 'mod');
  return mod(asBigInt(pair.A, 'A') * asBigInt(x, 'x') + asBigInt(pair.B, 'B'), mm);
}

/**
 * Solve `A*x + B ≡ y (mod m)` and return ALL canonical solutions in [0, m) as
 * one arithmetic progression, or `null` when no solution exists.
 *
 * With d = gcd(A, m): solvable iff d | (y - B); then the d solutions are
 * `x0, x0 + m/d, ..., x0 + (d-1)*(m/d)` — an AP `{first:x0, step:m/d, count:d}`.
 * Works for composite m and non-invertible A.
 */
export function solveAffineCongruence(A, B, m, y) {
  const mm = asBigInt(m, 'mod');
  if (mm <= 0n) throw new RangeError(`modulus must be positive, received ${m}`);
  const AA = mod(A, mm);
  const BB = mod(B, mm);
  const yy = asBigInt(y, 'y');

  const c = yy - BB;
  const d = gcdBig(AA, mm);
  if (mod(c, d) !== 0n) return null;

  const reducedMod = mm / d; // m/d
  if (reducedMod === 1n) {
    // A ≡ 0 (mod m) and the constant equation is solvable: every x works.
    return new ArithmeticProgression(0n, 1n, d);
  }
  const Ared = AA / d;
  const cred = c / d; // exact division (c is divisible by d)
  const inv = modInverse(Ared, reducedMod);
  const x0 = mod(cred * inv, reducedMod);
  return new ArithmeticProgression(x0, reducedMod, d);
}

/* ------------------------------------------------------------------ */
/* AP-union canonicalisation                                            */
/* ------------------------------------------------------------------ */

/**
 * Turn a sorted list of unique integers into maximal constant-gap run APs.
 * Adjacent run APs may share their boundary point; the union is exact.
 */
function runsToAPs(sorted) {
  if (sorted.length === 0) return [];
  if (sorted.length === 1) return [new ArithmeticProgression(sorted[0], 1n, 1n)];
  const gaps = new Array(sorted.length - 1);
  for (let i = 1; i < sorted.length; i += 1) gaps[i - 1] = sorted[i] - sorted[i - 1];
  const out = [];
  let gs = 0;
  for (let k = 1; k <= gaps.length; k += 1) {
    if (k === gaps.length || gaps[k] !== gaps[gs]) {
      const ge = k - 1;
      out.push(new ArithmeticProgression(sorted[gs], gaps[gs], BigInt(ge - gs + 2)));
      gs = k;
    }
  }
  return out;
}

/**
 * Canonicalise a list of AP sets into an exact compact union.
 *
 * - Exact duplicates are removed.
 * - When the total cardinality is small (<= enumLimit elements), the union is
 *   materialised and re-expressed as maximal constant-gap APs, which often
 *   collapses many residue columns into a few progressions.
 * - For very large symbolic sets only exact deduplication and safe structural
 *   merges (same first/step prefix extension, adjacent same-residue runs) are
 *   applied; no element is ever enumerated.
 */
export function canonicalizeAPs(input, options = {}) {
  const enumLimit = options.enumLimit === undefined ? 200000n : asBigInt(options.enumLimit, 'enumLimit');
  const raw = [];
  for (const item of input) {
    const ap = item instanceof ArithmeticProgression
      ? item
      : new ArithmeticProgression(item.first, item.step, item.count);
    if (ap.count > 0n) raw.push(ap);
  }
  if (raw.length === 0) return [];

  // Exact deduplication.
  const exact = new Map();
  for (const ap of raw) {
    const key = `${ap.first}|${ap.step}|${ap.count}`;
    if (!exact.has(key)) exact.set(key, ap);
  }
  let list = [...exact.values()];

  let total = 0n;
  for (const ap of list) total += ap.count;

  if (total <= enumLimit) {
    const values = new Set();
    for (const ap of list) {
      for (const v of ap) values.add(v);
    }
    const sorted = [...values].sort((x, y) => (x < y ? -1 : x > y ? 1 : 0));
    return runsToAPs(sorted);
  }

  // Large symbolic path: safe structural merges.
  const byResidue = new Map(); // key first|step -> AP with max count (prefix sets)
  for (const ap of list) {
    const key = `${ap.first}|${ap.step}`;
    const existing = byResidue.get(key);
    if (!existing) {
      byResidue.set(key, ap);
    } else if (ap.count > existing.count) {
      byResidue.set(key, ap);
    }
  }
  list = [...byResidue.values()];

  // Merge adjacent prefixes of the same residue class:
  // {f + k*s, k=0..n-1} followed by {f + n*s + k*s, ...} == one AP.
  const merged = [];
  const used = new Set();
  for (let i = 0; i < list.length; i += 1) {
    if (used.has(i)) continue;
    let cur = list[i];
    used.add(i);
    // Repeatedly extend with an AP starting exactly at cur.last + cur.step.
    let changed = true;
    while (changed) {
      changed = false;
      const nextFirst = cur.last + cur.step;
      for (let j = 0; j < list.length; j += 1) {
        if (used.has(j)) continue;
        const cand = list[j];
        if (cand.first === nextFirst && cand.step === cur.step) {
          cur = new ArithmeticProgression(cur.first, cur.step, cur.count + cand.count);
          used.add(j);
          changed = true;
          break;
        }
      }
    }
    merged.push(cur);
  }
  merged.sort((a, b) => (a.first < b.first ? -1 : a.first > b.first ? 1 : a.step < b.step ? -1 : 1));
  return merged;
}

/* ------------------------------------------------------------------ */
/* Backward propagation through one same-modulus chunk                  */
/* ------------------------------------------------------------------ */

/**
 * Preimage of an arithmetic-progression target P under one chunk map
 *   F(x) = (A*x + B) mod m
 * projected onto the integer domain [0, domainBound).
 *
 * Derivation (see README "Inverse algebra"): let G = gcd(A, m), M = m/G.
 * A target y = p + j*d is reachable iff G | (y - B); the valid j indices form
 * one AP in index space. For each valid target the source residues satisfy
 * x ≡ X0 + t*delta (mod M); the covered residues are a modular AP segment.
 * If the segment wraps the full cycle it collapses to a single ordinary AP of
 * step gcd(delta, M); otherwise one residue-column AP is emitted per distinct
 * residue and the caller canonicalises the union.
 *
 * Returns an array of ArithmeticProgression (possibly empty).
 */
function preimageOfAP(P, chunk, domainBound) {
  const { A, B, m } = chunk;
  const D = asBigInt(domainBound, 'domainBound');
  if (D <= 0n || P.count <= 0n) return [];

  const p = P.first;
  const d = P.step;
  const c = P.count;

  const G = gcdBig(A, m);
  const M = m / G;

  // Filter target indices j for which G | (p + j*d - B).
  const h = gcdBig(d, G);
  const rhs = mod(B - p, G); // solve d*j ≡ B - p (mod G)
  if (mod(rhs, h) !== 0n) return [];

  const indexMod = G / h; // period of valid j
  let j0 = 0n;
  if (indexMod > 1n) {
    const d2 = d / h;
    const rhs2 = rhs / h;
    const invD = modInverse(mod(d2, indexMod), indexMod);
    j0 = mod(rhs2 * invD, indexMod);
  }
  if (j0 >= c) return [];
  const nJ = (c - 1n - j0) / indexMod + 1n;

  // Valid targets form y_t = y0 + t*(indexMod*d), t = 0..nJ-1.
  const y0 = p + j0 * d;
  const z0 = (y0 - B) / G; // exact: G divides y0 - B
  const Ared = A / G;
  const invA = modInverse(Ared, M); // M === 1 -> modInverse returns 0
  const X0 = mod(z0 * invA, M);
  const e = d / h;
  const delta = mod(e * invA, M);

  const w = gcdBig(delta, M);
  const period = M / w;

  if (nJ >= period) {
    // Full coset of the subgroup generated by delta: x ≡ X0 (mod w).
    const r = mod(X0, w);
    if (r >= D) return [];
    const count = ceilDiv(D - r, w);
    return [new ArithmeticProgression(r, w, count)];
  }

  // Partial cycle: distinct residues r_t; emit one projected column per residue.
  const out = [];
  const seen = new Set();
  for (let t = 0n; t < nJ; t += 1n) {
    const r = mod(X0 + t * delta, M);
    const key = r.toString();
    if (seen.has(key)) continue;
    seen.add(key);
    if (r >= D) continue;
    const count = ceilDiv(D - r, M);
    out.push(new ArithmeticProgression(r, M, count));
  }
  return out;
}

/* ------------------------------------------------------------------ */
/* Segment engine                                                      */
/* ------------------------------------------------------------------ */

function normalizeSegment(input, index) {
  if (input === null || typeof input !== 'object') {
    throw new TypeError(`segment #${index} must be an object { a, b, mod, steps }`);
  }
  const modValue = input.mod !== undefined ? input.mod : input.modulus !== undefined ? input.modulus : input.m;
  const stepsValue = input.steps !== undefined ? input.steps : input.n !== undefined ? input.n : input.count;
  if (modValue === undefined) throw new TypeError(`segment #${index} is missing required field "mod"`);
  if (stepsValue === undefined) throw new TypeError(`segment #${index} is missing required field "steps"`);
  const seg = {
    a: asBigInt(input.a, `segment #${index}.a`),
    b: asBigInt(input.b, `segment #${index}.b`),
    mod: asBigInt(modValue, `segment #${index}.mod`),
    steps: asBigInt(stepsValue, `segment #${index}.steps`),
  };
  if (seg.mod <= 0n) throw new RangeError(`segment #${index}: mod must be positive, received ${seg.mod}`);
  if (seg.steps < 0n) throw new RangeError(`segment #${index}: steps must be non-negative, received ${seg.steps}`);
  return seg;
}

function lowerBoundEnds(ends, target) {
  // First index i with ends[i] >= target; ends is non-decreasing.
  let lo = 0;
  let hi = ends.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (ends[mid] < target) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

/**
 * The telemetry execution engine.
 *
 * Segments are stored in time order and every query is evaluated against the
 * current segment list, so `replaceSegment` / `updateSegment` take effect for
 * all subsequent cross-segment queries without any cache to invalidate.
 */
export class TelemetryEngine {
  constructor(segments = []) {
    this._segments = [];
    this._mutationVersion = 0;
    if (segments !== undefined && segments !== null) {
      if (!Array.isArray(segments)) throw new TypeError('TelemetryEngine expects an array of segments');
      for (let i = 0; i < segments.length; i += 1) this.addSegment(segments[i]);
    }
  }

  /** Number of stored segments. */
  get size() {
    return this._segments.length;
  }

  /** Monotonic counter incremented on every mutation (for cache hints). */
  get mutationVersion() {
    return this._mutationVersion;
  }

  /** Append a segment; returns its index. */
  addSegment(segment) {
    this._segments.push(normalizeSegment(segment, this._segments.length));
    this._mutationVersion += 1;
    return this._segments.length - 1;
  }

  /** Alias for addSegment. */
  appendSegment(segment) {
    return this.addSegment(segment);
  }

  /** Replace the whole segment at `index` (coefficients, modulus and steps). */
  replaceSegment(index, segment) {
    const i = this._checkIndex(index);
    this._segments[i] = normalizeSegment(segment, i);
    this._mutationVersion += 1;
    return this;
  }

  /** Patch fields of the segment at `index`; omitted fields are kept. */
  updateSegment(index, patch) {
    const i = this._checkIndex(index);
    if (patch === null || typeof patch !== 'object') {
      throw new TypeError('updateSegment patch must be an object');
    }
    this._segments[i] = normalizeSegment({ ...this._segments[i], ...patch }, i);
    this._mutationVersion += 1;
    return this;
  }

  /** Remove the segment at `index`. */
  removeSegment(index) {
    const i = this._checkIndex(index);
    this._segments.splice(i, 1);
    this._mutationVersion += 1;
    return this;
  }

  /** Return a defensive copy of a segment as plain BigInt fields. */
  segmentAt(index) {
    const i = this._checkIndex(index);
    return { ...this._segments[i] };
  }

  /** Return defensive copies of all segments. */
  segments() {
    return this._segments.map((s) => ({ ...s }));
  }

  /** Total number of steps across all segments (BigInt). */
  totalSteps() {
    let total = 0n;
    for (const s of this._segments) total += s.steps;
    return total;
  }

  _checkIndex(index) {
    const i = typeof index === 'number' ? index : Number(index);
    if (!Number.isInteger(i) || i < 0 || i >= this._segments.length) {
      throw new RangeError(`segment index out of range: ${String(index)} (have ${this._segments.length})`);
    }
    return i;
  }

  /** Cumulative step ends: ends[i] = sum of steps of segments 0..i. */
  _layout() {
    const ends = new Array(this._segments.length);
    let acc = 0n;
    for (let i = 0; i < this._segments.length; i += 1) {
      acc += this._segments[i].steps;
      ends[i] = acc;
    }
    return { ends, total: acc };
  }

  /**
   * Domain bound (exclusive upper bound) of a reading at absolute time `t`.
   * Time 0 is the free initial counter, canonicalised to the modulus of the
   * first segment that actually applies a step (the first step already reduces
   * modulo that segment's modulus; leading zero-step segments do not matter).
   * For t >= 1 the reading was produced by the segment owning step `t`, so the
   * bound is that segment's modulus.
   */
  readingDomain(time) {
    const t = asBigInt(time, 'time');
    if (t < 0n) throw new RangeError('time must be non-negative');
    const { ends, total } = this._layout();
    if (this._segments.length === 0 || total === 0n) return 1n;
    if (t === 0n) {
      const firstApplied = lowerBoundEnds(ends, 1n);
      return this._segments[firstApplied].mod;
    }
    if (t > total) throw new RangeError(`time ${t} exceeds total steps ${total}`);
    const owner = lowerBoundEnds(ends, t);
    return this._segments[owner].mod;
  }

  /**
   * Locate absolute time `t` in the segment layout.
   * Returns `{ time, index, segment, stepsBefore, offset }` where `offset` is
   * the number of steps into the owning segment (for t at a boundary this is
   * the segment's full step count when t equals its end).
   */
  locate(time) {
    const t = asBigInt(time, 'time');
    if (t < 0n) throw new RangeError('time must be non-negative');
    const { ends, total } = this._layout();
    if (t > total) throw new RangeError(`time ${t} exceeds total steps ${total}`);
    if (t === 0n) {
      const seg = this._segments[0] ?? null;
      return { time: 0n, index: seg ? 0 : -1, segment: seg ? { ...seg } : null, stepsBefore: 0n, offset: 0n };
    }
    const i = lowerBoundEnds(ends, t);
    const stepsBefore = i === 0 ? 0n : ends[i - 1];
    return {
      time: t,
      index: i,
      segment: { ...this._segments[i] },
      stepsBefore,
      offset: t - stepsBefore,
    };
  }

  /**
   * Decompose the half-open step interval (from, to] into maximal chunks of
   * consecutive steps belonging to one segment. Each chunk carries the powered
   * affine pair for its exact length.
   */
  _decompose(from, to) {
    const L = asBigInt(from, 'from');
    const R = asBigInt(to, 'to');
    if (L < 0n || R < 0n) throw new RangeError('interval times must be non-negative');
    if (L > R) throw new RangeError(`from (${L}) must be <= to (${R})`);
    const { ends, total } = this._layout();
    if (R > total) throw new RangeError(`to (${R}) exceeds total steps ${total}`);
    if (L === R) return { empty: true, L, R, chunks: [], ends, total };
    if (this._segments.length === 0) {
      throw new RangeError('engine has no segments; only time 0 is valid');
    }

    const makeChunk = (segIndex, q) => {
      const seg = this._segments[segIndex];
      const pair = affinePower(seg.a, seg.b, seg.mod, q);
      return { segIndex, m: seg.mod, q, A: pair.A, B: pair.B };
    };

    const chunks = [];
    // First applied step is L+1; find its owning segment.
    let i = lowerBoundEnds(ends, L + 1n);
    let cur = L;
    let end = R < ends[i] ? R : ends[i];
    let q = end - cur;
    if (q > 0n) chunks.push(makeChunk(i, q));
    cur = end;
    i += 1;
    while (cur < R) {
      if (i >= ends.length) throw new Error('internal layout error: ran past segment ends');
      end = R < ends[i] ? R : ends[i];
      q = end - cur;
      if (q > 0n) chunks.push(makeChunk(i, q));
      cur = end;
      i += 1;
    }
    return { empty: false, L, R, chunks, ends, total };
  }

  /**
   * Forward interval operator: given the reading `value` at time `from`,
   * return the reading at time `to`. The supplied value need not be in the
   * canonical domain; the first modular step normalises it.
   */
  forwardInterval(from, to, value) {
    const x0 = asBigInt(value, 'value');
    const { empty, chunks } = this._decompose(from, to);
    if (empty) return x0;
    let x = x0;
    for (const ch of chunks) {
      x = applyAffine(ch, x, ch.m);
    }
    return x;
  }

  /**
   * Forward query from the initial reading `start` at time 0 to time `at`.
   * This is the primary "给初值求任意时刻读数" operator.
   */
  forward(start, at) {
    return this.forwardInterval(0n, at, start);
  }

  /** Alias of forward. */
  readAt(start, at) {
    return this.forward(start, at);
  }

  /**
   * Inverse interval operator: given the ending reading `end` at time `to`,
   * return ALL possible readings at time `from` as a compact union of
   * ArithmeticProgression sets, canonicalised and projected onto the natural
   * reading domain at `from`.
   *
   * Returns an empty array when the end value has no source.
   */
  inverseInterval(from, to, end) {
    const L = asBigInt(from, 'from');
    const R = asBigInt(to, 'to');
    const y = asBigInt(end, 'end');
    const { empty, chunks, ends } = this._decompose(L, R);
    if (empty) {
      // Zero-length interval: the only value at `from` is the supplied reading.
      return [new ArithmeticProgression(y, 1n, 1n)];
    }

    // The ending reading is produced by the segment owning step R.
    const ownerR = lowerBoundEnds(ends, R);
    const endDomain = this._segments[ownerR].mod;
    if (y < 0n || y >= endDomain) return [];

    let sets = [new ArithmeticProgression(y, 1n, 1n)];

    for (let idx = chunks.length - 1; idx >= 0; idx -= 1) {
      const ch = chunks[idx];
      // Domain bound at this chunk's left endpoint:
      //  - first chunk starts at the query's `from`;
      //  - otherwise its left endpoint is the boundary produced by the
      //    immediately preceding (left) chunk's segment.
      const leftDomain = idx === 0 ? this.readingDomain(L) : chunks[idx - 1].m;

      const raw = [];
      for (const ap of sets) {
        const pre = preimageOfAP(ap, ch, leftDomain);
        for (const piece of pre) raw.push(piece);
      }
      sets = canonicalizeAPs(raw);
      if (sets.length === 0) break;
    }
    return sets;
  }

  /**
   * Inverse query from time 0: all canonical initial readings that produce
   * `end` at time `to`. This is the primary "给结束读数求全部起值" operator.
   */
  inverseToStart(to, end) {
    return this.inverseInterval(0n, to, end);
  }

  /** Alias of inverseToStart. */
  sourcesAt(to, end) {
    return this.inverseToStart(to, end);
  }

  /**
   * Unified interval operator. Pass `start` for a forward query or `end` for
   * an inverse query:
   *   engine.query({ from: 0, to: 100, start: 1 })
   *   engine.query({ from: 0, to: 100, end: 7 })
   */
  query(spec = {}) {
    const from = spec.from === undefined ? 0n : spec.from;
    const to = spec.to === undefined ? spec.at : spec.to;
    if (to === undefined) throw new TypeError('query spec requires `to` (or `at`)');
    if (spec.end !== undefined) return this.inverseInterval(from, to, spec.end);
    if (spec.start !== undefined) return this.forwardInterval(from, to, spec.start);
    throw new TypeError('query spec requires either `start` (forward) or `end` (inverse)');
  }
}

/**
 * Functional convenience: build an engine from segments and return bound
 * operators. Useful when a plain function API is preferred.
 */
export function createOperator(segments) {
  const engine = new TelemetryEngine(segments);
  return {
    engine,
    forward: (start, at) => engine.forward(start, at),
    forwardInterval: (from, to, value) => engine.forwardInterval(from, to, value),
    inverse: (to, end) => engine.inverseToStart(to, end),
    inverseInterval: (from, to, end) => engine.inverseInterval(from, to, end),
    replaceSegment: (i, s) => engine.replaceSegment(i, s),
    addSegment: (s) => engine.addSegment(s),
  };
}

export default TelemetryEngine;
