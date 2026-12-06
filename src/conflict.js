// Conflict judgement between two rhythm templates.
//
// Two templates conflict iff there exists ONE legal integer observation O
// that BOTH templates can accept under the registration convention:
//   * one common multiplier r per template across the whole sequence;
//   * at most one adjacent-pair merge of O per template (only if allowed);
//   * inclusive rate bounds, exact integer arithmetic.
//
// The solver enumerates the small set of merge "shapes" (none / one merge at
// each position for each side), reduces every shape to homogeneous linear
// equations between the two integer scale parameters, and intersects the
// resulting integer scale domains.  Every found witness is independently
// re-checked with the direct matcher in template.js before it is returned.

import { normalizeTemplate, acceptsObservation, scaleDomain } from './template.js';
import { gcdBig, ceilDiv, floorDiv } from './rational.js';

/** @param {any} x @returns {x is import('./template.js').NormalizedTemplate} */
function isNormalized(x) {
  return Boolean(x && x.normalized === true && Array.isArray(x.intervals) && typeof x.intervals[0] === 'bigint');
}

function asNormalized(x) {
  return isNormalized(x) ? x : normalizeTemplate(x);
}

/**
 * Build the linear descriptor of one template for a fixed merge shape.
 *
 * `fix[c] = alpha` means coordinate O[c] is forced to `s * alpha`.
 * `sum` describes one merge pair: `O[coords[0]] + O[coords[1]] = s * q`.
 *
 * @param {import('./template.js').NormalizedTemplate} t
 * @param {0|1} mode 0 = no merge (L == n), 1 = one merge (L == n+1)
 * @param {number|null} j merge index when mode === 1
 * @param {number} L observation length
 */
function describe(t, mode, j, L) {
  const n = t.length;
  /** @type {(bigint|null)[]} */
  const fix = new Array(L).fill(null);
  /** @type {{coords:[number,number], q:bigint}|null} */
  let sum = null;

  if (mode === 0) {
    for (let i = 0; i < n; i += 1) fix[i] = t.primitive[i];
  } else {
    for (let i = 0; i < n; i += 1) {
      if (i === j) {
        sum = { coords: [j, j + 1], q: t.primitive[j] };
      } else if (i < j) {
        fix[i] = t.primitive[i];
      } else {
        // output index i (i > j) reads observation coordinate i+1
        fix[i + 1] = t.primitive[i];
      }
    }
  }
  return { t, mode, j, L, fix, sum };
}

const samePair = (a, b) => a[0] === b[0] && a[1] === b[1];

/**
 * Solve one fixed merge-shape configuration.
 * @returns {object|null} witness details or null when infeasible
 */
function solveConfig(dA, dB) {
  const domA = scaleDomain(dA.t);
  const domB = scaleDomain(dB.t);
  if (domA.min > domA.max || domB.min > domB.max) return null;

  const L = dA.L;
  if (dB.L !== L) return null;

  // Equations of the form  sA * a = sB * b  with positive a,b.
  /** @type {{a:bigint,b:bigint}[]} */
  const equations = [];
  // Free coordinates expressed as  O[c] = ca*sA + cb*sB  (signed).
  /** @type {Map<number, {ca:bigint, cb:bigint}[]>} */
  const freeExprs = new Map();
  // Same-pair split sums: S = Dsum * k must be at least 2 (two positive parts).
  /** @type {{scale:'A'|'B', q:bigint}[]} */
  const splitBounds = [];

  const addFreeExpr = (coord, expr) => {
    const list = freeExprs.get(coord);
    if (list) list.push(expr);
    else freeExprs.set(coord, [expr]);
  };

  // Coordinates forced by both sides.
  for (let c = 0; c < L; c += 1) {
    const fa = dA.fix[c];
    const fb = dB.fix[c];
    if (fa !== null && fb !== null) equations.push({ a: fa, b: fb });
  }

  // Process each side's optional merge sum against the other descriptor.
  /**
   * @param {{fix:(bigint|null)[], sum:any}} self
   * @param {{fix:(bigint|null)[], sum:any}} other
   * @param {boolean} selfIsA
   */
  const processSum = (self, other, selfIsA) => {
    if (!self.sum) return;
    const [c1, c2] = self.sum.coords;
    const q = self.sum.q;
    const f1 = other.fix[c1];
    const f2 = other.fix[c2];

    if (f1 !== null && f2 !== null) {
      // Both pair coordinates are pinned by the other template.
      const sumOther = f1 + f2;
      if (selfIsA) equations.push({ a: q, b: sumOther }); // sA*q = sB*sumOther
      else equations.push({ a: sumOther, b: q }); // sA*sumOther = sB*q
    } else if (f1 === null && f2 === null) {
      // The pair is free for both sides: it must be the same merge pair.
      if (!other.sum || !samePair(other.sum.coords, self.sum.coords)) return;
      const qOther = other.sum.q;
      if (selfIsA) equations.push({ a: q, b: qOther }); // sA*qA = sB*qB
      else equations.push({ a: qOther, b: q });
      // Pair total S = sSelf*q; converted to a k lower bound after Q is known.
      splitBounds.push({ scale: selfIsA ? 'A' : 'B', q });
    } else {
      // Exactly one coordinate is pinned by the other side; the other is a
      // shared free coordinate whose value is determined by the sum.
      const freeCoord = f1 !== null ? c2 : c1;
      const fFixed = f1 !== null ? f1 : f2;
      if (selfIsA) {
        // O[free] = sA*q - sB*fFixed
        addFreeExpr(freeCoord, { ca: q, cb: -fFixed });
      } else {
        // O[free] = sB*q - sA*fFixed
        addFreeExpr(freeCoord, { ca: -fFixed, cb: q });
      }
    }
  };

  processSum(dA, dB, true);
  processSum(dB, dA, false);

  // A shared free coordinate defined by both sums yields a scale relation.
  for (const exprs of freeExprs.values()) {
    if (exprs.length === 2) {
      const [e1, e2] = exprs;
      const ca = e1.ca - e2.ca;
      const cb = e1.cb - e2.cb;
      if (ca === 0n && cb === 0n) continue;
      // ca*sA + cb*sB = 0 with positive scales -> coefficients opposite signs.
      if (ca > 0n && cb < 0n) equations.push({ a: ca, b: -cb });
      else if (ca < 0n && cb > 0n) equations.push({ a: -ca, b: cb });
      else return null;
    }
  }

  if (equations.length === 0) return null;

  // Derive the common reduced ratio Q = sA/sB = qn/qd; solutions are
  // sA = qn*k, sB = qd*k for one positive integer k.
  let qn = null;
  let qd = null;
  for (const e of equations) {
    if (e.a <= 0n || e.b <= 0n) return null;
    const g = gcdBig(e.a, e.b);
    const n = e.b / g; // sA/sB = b/a
    const d = e.a / g;
    if (qn === null) {
      qn = n;
      qd = d;
    } else if (qn !== n || qd !== d) {
      return null; // contradictory uniform-scale constraints
    }
  }

  // Intersect integer k ranges imposed by both scale domains.
  let kLo = 1n;
  let kHi = null;
  const tightenLo = (v) => { if (v > kLo) kLo = v; };
  const tightenHi = (v) => { kHi = kHi === null ? v : (v < kHi ? v : kHi); };

  tightenLo(ceilDiv(domA.min, qn));
  tightenHi(floorDiv(domA.max, qn));
  tightenLo(ceilDiv(domB.min, qd));
  tightenHi(floorDiv(domB.max, qd));

  // Positivity of shared free coordinates: O[c] = k*D with D > 0 required.
  for (const exprs of freeExprs.values()) {
    for (const e of exprs) {
      const D = e.ca * qn + e.cb * qd;
      if (D <= 0n) return null; // would force a zero/negative interval
    }
  }

  // Same-pair splits need total S >= 2 so both parts are positive integers.
  for (const entry of splitBounds) {
    const Dsum = entry.scale === 'A' ? entry.q * qn : entry.q * qd;
    if (Dsum <= 0n) return null;
    tightenLo(ceilDiv(2n, Dsum));
  }

  if (kHi !== null && kLo > kHi) return null;

  const k = kLo; // deterministic minimal witness scale multiplier
  const sA = qn * k;
  const sB = qd * k;
  if (sA < domA.min || sA > domA.max) return null;
  if (sB < domB.min || sB > domB.max) return null;

  // Construct the shared observation.
  /** @type {(bigint|null)[]} */
  const O = new Array(L).fill(null);
  for (let c = 0; c < L; c += 1) {
    if (dA.fix[c] !== null) O[c] = sA * dA.fix[c];
    if (dB.fix[c] !== null) {
      const v = sB * dB.fix[c];
      if (O[c] !== null && O[c] !== v) return null;
      O[c] = v;
    }
  }

  // Fill merge pairs.
  const fillSum = (d, sSelf, selfIsA) => {
    if (!d.sum) return true;
    const [c1, c2] = d.sum.coords;
    const total = sSelf * d.sum.q;
    const v1 = O[c1];
    const v2 = O[c2];
    if (v1 !== null && v2 !== null) {
      if (v1 + v2 !== total) return false;
    } else if (v1 === null && v2 === null) {
      // Split the merged total into two positive integer intervals.
      if (total < 2n) return false;
      O[c1] = 1n;
      O[c2] = total - 1n;
    } else {
      const freeC = v1 !== null ? c2 : c1;
      const known = v1 !== null ? v1 : v2;
      const rest = total - known;
      if (rest <= 0n) return false;
      O[freeC] = rest;
    }
    return true;
  };

  if (!fillSum(dA, sA, true)) return null;
  if (!fillSum(dB, sB, false)) return null;

  for (let c = 0; c < L; c += 1) {
    const v = O[c];
    if (v === null || v <= 0n) return null;
  }

  // Exact independent re-verification through the direct acceptance matcher.
  if (!acceptsObservation(dA.t, O)) return null;
  if (!acceptsObservation(dB.t, O)) return null;

  return {
    witness: O,
    k,
    ratio: { qn, qd },
    scaleA: sA,
    scaleB: sB,
    modeA: dA.mode,
    mergeAtA: dA.j,
    modeB: dB.mode,
    mergeAtB: dB.j,
  };
}

/**
 * Find a concrete shared legal integer observation for two templates.
 * Returns null when no merge-shape configuration is feasible.
 *
 * @param {any} a raw spec or NormalizedTemplate
 * @param {any} b raw spec or NormalizedTemplate
 */
export function findConflictWitness(a, b) {
  const tA = asNormalized(a);
  const tB = asNormalized(b);

  const modeList = (t) => (t.allowRepeat ? [0, 1] : [0]);
  const mergePositions = (t, mode, L) => {
    if (mode === 0) return [null];
    // L = n + 1; valid pair starts are 0 .. n-1.
    return Array.from({ length: t.length }, (_, i) => i);
  };

  for (const mA of modeList(tA)) {
    for (const mB of modeList(tB)) {
      const LA = tA.length + mA;
      const LB = tB.length + mB;
      if (LA !== LB) continue;
      const L = LA;
      const positionsA = mergePositions(tA, mA, L);
      const positionsB = mergePositions(tB, mB, L);
      for (const jA of positionsA) {
        const dA = describe(tA, mA, jA, L);
        for (const jB of positionsB) {
          const dB = describe(tB, mB, jB, L);
          const solution = solveConfig(dA, dB);
          if (solution) {
            return { ...solution, templateA: tA, templateB: tB };
          }
        }
      }
    }
  }
  return null;
}

/** Pure boolean conflict predicate for two normalized templates. */
export function templatesConflictNorm(tA, tB) {
  return findConflictWitness(tA, tB) !== null;
}

/** Pure boolean conflict predicate for two raw template specs. */
export function templatesConflict(a, b) {
  return templatesConflictNorm(asNormalized(a), asNormalized(b));
}

/**
 * The registration judgement interface.
 *
 * Returns ONLY `{ conflict, templateIds }` — no rhythm data, no reasons.
 * `corpus` is either:
 *   - a RhythmRegistry instance (duck-typed via `_conflictCorpus()`), or
 *   - an array of entries: `{ id, ...templateSpec }` or `{ id, tpl }`.
 *
 * @param {any} candidate raw template spec
 * @param {any} corpus
 * @returns {{ conflict: boolean, templateIds: string[] }}
 */
export function judgeConflict(candidate, corpus) {
  const cand = asNormalized(candidate);
  const entries = extractCorpus(corpus);
  /** @type {string[]} */
  const templateIds = [];
  for (const entry of entries) {
    if (templatesConflictNorm(cand, entry.tpl)) {
      templateIds.push(entry.id);
    }
  }
  return Object.freeze({
    conflict: templateIds.length > 0,
    templateIds: Object.freeze(templateIds),
  });
}

function extractCorpus(corpus) {
  if (corpus === null || typeof corpus !== 'object') {
    throw new TypeError('judgeConflict(candidate, corpus): corpus must be a registry or an array');
  }
  if (typeof corpus._conflictCorpus === 'function') {
    return corpus._conflictCorpus();
  }
  if (Array.isArray(corpus)) {
    return corpus.map((item, i) => {
      if (isNormalized(item)) {
        return { id: String(item.id ?? `template#${i + 1}`), tpl: item };
      }
      if (item && isNormalized(item.tpl)) {
        return { id: String(item.id ?? `template#${i + 1}`), tpl: item.tpl };
      }
      const tpl = normalizeTemplate(item);
      return { id: String(item?.id ?? `template#${i + 1}`), tpl };
    });
  }
  throw new TypeError('judgeConflict(candidate, corpus): unsupported corpus shape');
}
