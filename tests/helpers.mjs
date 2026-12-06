// Shared test helpers: deterministic synthetic rhythm generators and an
// independent bounded exhaustive oracle used for differential testing of the
// exact conflict solver.  Everything here is local and offline.

import { acceptsObservation } from '../index.js';

/** Deterministic PRNG so differential failures are reproducible. */
export function mulberry32(seed) {
  let a = seed >>> 0;
  return function next() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function randInt(rng, min, max) {
  return min + Math.floor(rng() * (max - min + 1));
}

/** Small fraction arithmetic on plain numbers for the independent oracle. */
function gcdNum(a, b) {
  while (b) [a, b] = [b, a % b];
  return a;
}

export function parseFrac(v) {
  if (typeof v === 'number') return decimalToFrac(String(v));
  const s = String(v).trim();
  if (s.includes('/')) {
    const [n, d] = s.split('/').map((x) => Number(x.trim()));
    const g = gcdNum(n, d);
    return [n / g, d / g];
  }
  return decimalToFrac(s);
}

function decimalToFrac(s) {
  const m = /^(\d+)(?:\.(\d+))?$/.exec(s);
  if (!m) throw new Error(`oracle: cannot parse ${s}`);
  const num = Number(m[1] + (m[2] ?? ''));
  const den = 10 ** (m[2]?.length ?? 0);
  const g = gcdNum(num, den);
  return [num / g, den / g];
}

/**
 * Independent acceptance implementation written with plain-number arithmetic
 * and its own merge enumeration (deliberately not importing the solver).
 *
 * @param {object} spec raw template spec
 * @param {number[]} obs integer observation
 */
export function oracleAccepts(spec, obs) {
  const I = spec.intervals;
  const [loN, loD] = parseFrac(spec.rateRange[0]);
  const [hiN, hiD] = parseFrac(spec.rateRange[1]);

  const sequences = [obs];
  if (spec.allowRepeat) {
    for (let j = 0; j + 1 < obs.length; j += 1) {
      const merged = obs.slice();
      merged[j] = merged[j] + merged[j + 1];
      merged.splice(j + 1, 1);
      sequences.push(merged);
    }
  }

  for (const X of sequences) {
    if (X.length !== I.length) continue;
    const g = gcdNum(X[0], I[0]);
    const rn = X[0] / g;
    const rd = I[0] / g; // common rate r = rn / rd
    let uniform = true;
    for (let i = 0; i < I.length; i += 1) {
      if (X[i] * rd !== I[i] * rn) {
        uniform = false;
        break;
      }
    }
    if (!uniform) continue;
    // Inclusive range: lo <= rn/rd <= hi.
    if (loN * rd <= rn * loD && rn * hiD <= hiN * rd) return true;
  }
  return false;
}

/** Enumerate every positive-integer observation of lengths 1..maxLen. */
export function* enumerateObservations(maxLen, bound) {
  for (let len = 1; len <= maxLen; len += 1) {
    const count = bound ** len;
    for (let code = 0; code < count; code += 1) {
      const obs = new Array(len);
      let c = code;
      for (let i = 0; i < len; i += 1) {
        obs[i] = 1 + (c % bound);
        c = Math.floor(c / bound);
      }
      yield obs;
    }
  }
}

/**
 * Bounded exhaustive conflict oracle.  For the generated domain
 * (intervals <= maxInterval, rate hi <= maxHi) every feasible witness has
 * every coordinate <= maxInterval * maxHi and length <= maxN + 1, so the
 * enumeration box covers all witnesses of the solver's existential domain.
 */
export function oracleConflict(a, b, { maxLen = 4, bound = 10 } = {}) {
  for (const obs of enumerateObservations(maxLen, bound)) {
    if (oracleAccepts(a, obs) && oracleAccepts(b, obs)) {
      return { conflict: true, observation: obs };
    }
  }
  return { conflict: false, observation: null };
}

/** Cross-check a solver witness with the production matcher and the oracle. */
export function witnessCrossCheck(rawA, rawB, witnessInfo) {
  const O = witnessInfo.witness.map((v) => Number(v));
  const prodA = acceptsObservation(witnessInfo.templateA, witnessInfo.witness);
  const prodB = acceptsObservation(witnessInfo.templateB, witnessInfo.witness);
  const orA = oracleAccepts(rawA, O);
  const orB = oracleAccepts(rawB, O);
  return { O, prodA, prodB, orA, orB, ok: prodA && prodB && orA && orB };
}

const RATE_CHOICES = ['1/2', '3/4', '1', '4/3', '3/2', '2'];
const RATE_ORDER = { '1/2': 0, '3/4': 1, '1': 2, '4/3': 3, '3/2': 4, '2': 5 };

/** Generate a random small synthetic template inside the oracle's box. */
export function randomSpec(rng, { maxLen = 3, maxInterval = 4, withId = false } = {}) {
  const len = randInt(rng, 1, maxLen);
  const intervals = Array.from({ length: len }, () => randInt(rng, 1, maxInterval));
  const loIdx = randInt(rng, 0, 3); // '1/2'..'1'
  const hiIdx = randInt(rng, Math.max(loIdx, 2), RATE_CHOICES.length - 1); // >= 1
  const spec = {
    intervals,
    rateRange: [RATE_CHOICES[loIdx], RATE_CHOICES[hiIdx]],
    allowRepeat: rng() < 0.5,
  };
  if (withId) spec.id = `RND-${Math.floor(rng() * 1e9).toString(36)}`;
  return spec;
}

/** Recursively collect every object key in a JSON-safe value. */
export function collectKeys(value, acc = new Set()) {
  if (Array.isArray(value)) {
    for (const v of value) collectKeys(v, acc);
  } else if (value && typeof value === 'object') {
    for (const [k, v] of Object.entries(value)) {
      acc.add(k);
      collectKeys(v, acc);
    }
  }
  return acc;
}

/** Assert no decimal token from the secret intervals appears as a whole number. */
export function containsRawInterval(jsonText, intervals) {
  return intervals.some((v) => new RegExp(`(?<![0-9A-Za-z])${v}(?![0-9A-Za-z])`).test(jsonText));
}
