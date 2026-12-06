// Template domain model and the deterministic acceptance rule.
//
// A template records:
//   intervals    - positive integer millisecond gaps between adjacent taps
//   rateRange    - inclusive [min, max] overall speed multiplier range; the
//                  SAME multiplier r applies to every interval of one judgement
//   allowRepeat  - whether one sensor duplicate may be tolerated by merging
//                  at most one pair of adjacent observed intervals (the pair
//                  is replaced by its sum)
//
// An observation is a sequence of positive integer millisecond intervals.
// Acceptance is exact (no fuzzy tolerance is defined by the task): after at
// most one adjacent-pair merge (only when allowRepeat is true), every merged
// interval must equal r times the corresponding template interval for one
// common rational r inside the inclusive rate range.

import {
  gcdBig,
  parseRate,
  ratCmp,
  ratToString,
  ceilDiv,
  floorDiv,
} from './rational.js';

export const MAX_INTERVAL_MS = Number.MAX_SAFE_INTEGER;

export class TemplateValidationError extends Error {
  constructor(message, { index, field, cause } = {}) {
    super(message);
    this.name = 'TemplateValidationError';
    if (index !== undefined) this.index = index;
    if (field !== undefined) this.field = field;
    if (cause !== undefined) this.cause = cause;
  }
}

/**
 * Validate and normalise a raw template spec.
 *
 * Input shape:
 *   {
 *     id?: string,            // client-supplied template number
 *     owner?: string,         // subject that may replace this template
 *     intervals: number[],    // >=1 positive safe integers (ms)
 *     rateRange: [rate, rate],// positive inclusive bounds (number|string)
 *     allowRepeat: boolean
 *   }
 *
 * @returns {NormalizedTemplate}
 */
export function normalizeTemplate(input, { requireId = false } = {}) {
  if (input === null || typeof input !== 'object' || Array.isArray(input)) {
    throw new TemplateValidationError('template must be a plain object');
  }

  let id = null;
  if (input.id !== undefined && input.id !== null) {
    if (typeof input.id !== 'string' || input.id.trim() === '') {
      throw new TemplateValidationError('template id must be a non-empty string', { field: 'id' });
    }
    id = input.id.trim();
    if (id.length > 128) {
      throw new TemplateValidationError('template id must be at most 128 characters', { field: 'id' });
    }
    if (/[\u0000-\u001f\u007f]/.test(id)) {
      throw new TemplateValidationError('template id must not contain control characters', { field: 'id' });
    }
  }
  if (requireId && id === null) {
    throw new TemplateValidationError('template id is required', { field: 'id' });
  }

  let owner = null;
  if (input.owner !== undefined && input.owner !== null) {
    if (typeof input.owner !== 'string' || input.owner.trim() === '') {
      throw new TemplateValidationError('owner must be a non-empty string', { field: 'owner' });
    }
    owner = input.owner.trim();
    if (owner.length > 128) {
      throw new TemplateValidationError('owner must be at most 128 characters', { field: 'owner' });
    }
  }

  const rawIntervals = input.intervals;
  if (!Array.isArray(rawIntervals) || rawIntervals.length === 0) {
    throw new TemplateValidationError('intervals must be a non-empty array of integer milliseconds', {
      field: 'intervals',
    });
  }
  if (rawIntervals.length > 256) {
    throw new TemplateValidationError('intervals must contain at most 256 entries', { field: 'intervals' });
  }
  const intervals = [];
  for (let i = 0; i < rawIntervals.length; i += 1) {
    const v = rawIntervals[i];
    if (typeof v !== 'number' || !Number.isInteger(v) || v <= 0 || v > MAX_INTERVAL_MS) {
      throw new TemplateValidationError(
        `intervals[${i}] must be a positive safe integer millisecond value, got ${String(v)}`,
        { field: 'intervals', index: i },
      );
    }
    intervals.push(BigInt(v));
  }

  const range = input.rateRange;
  if (!Array.isArray(range) || range.length !== 2) {
    throw new TemplateValidationError('rateRange must be a [min, max] tuple', { field: 'rateRange' });
  }
  let lo;
  let hi;
  try {
    lo = parseRate(range[0]);
    hi = parseRate(range[1]);
  } catch (err) {
    throw new TemplateValidationError(`invalid rateRange: ${err.message}`, {
      field: 'rateRange',
      cause: err,
    });
  }
  if (ratCmp(lo, hi) > 0) {
    throw new TemplateValidationError('rateRange min must not be greater than max', { field: 'rateRange' });
  }

  if (typeof input.allowRepeat !== 'boolean') {
    throw new TemplateValidationError('allowRepeat must be a boolean', { field: 'allowRepeat' });
  }

  const g = intervals.reduce((acc, v) => gcdBig(acc, v), 0n);
  const primitive = intervals.map((v) => v / g);

  return {
    normalized: true,
    id,
    owner,
    intervals, // BigInt[] in ms
    length: intervals.length,
    gcd: g,
    primitive, // intervals / gcd — the primitive integer shape
    rateLo: lo,
    rateHi: hi,
    allowRepeat: input.allowRepeat,
  };
}

/**
 * Integer scale domain for this template under exact proportional matching.
 *
 * If merged sequence X = r * intervals with a common rate r and X is an
 * integer vector, writing intervals = g * primitive (g = gcd) gives
 * X = s * primitive with s = r * g a positive integer.  The inclusive rate
 * range translates to the inclusive integer interval [sMin, sMax].
 *
 * @returns {{min: bigint, max: bigint}} possibly empty when min > max
 */
export function scaleDomain(t) {
  const sMin = ceilDiv(t.rateLo.n * t.gcd, t.rateLo.d);
  const sMax = floorDiv(t.rateHi.n * t.gcd, t.rateHi.d);
  return { min: sMin, max: sMax };
}

/**
 * All candidate merged forms of an observation for a template.
 * Each candidate is `{ mergeAt: null | number, sequence: BigInt[] }`.
 * The no-merge form is always present; exactly one adjacent pair merge is
 * added only when the template permits a sensor repeat.
 *
 * @param {BigInt[]|number[]} observation
 * @param {NormalizedTemplate} t
 */
export function mergeCandidates(observation, t) {
  const obs = observation.map((v) => (typeof v === 'bigint' ? v : BigInt(v)));
  const candidates = [{ mergeAt: null, sequence: obs }];
  if (t.allowRepeat) {
    for (let j = 0; j + 1 < obs.length; j += 1) {
      const merged = [];
      for (let i = 0; i < obs.length; i += 1) {
        if (i === j) {
          merged.push(obs[j] + obs[j + 1]);
        } else if (i === j + 1) {
          // swallowed into the merged pair
        } else {
          merged.push(obs[i]);
        }
      }
      candidates.push({ mergeAt: j, sequence: merged });
    }
  }
  return candidates;
}

/**
 * Compute the single uniform ratio r = X_i / intervals_i if all ratios agree.
 * Returns a reduced rational or null when ratios disagree / lengths differ.
 */
export function commonRatio(mergedSequence, t) {
  if (mergedSequence.length !== t.length) return null;
  let ratio = null;
  for (let i = 0; i < t.length; i += 1) {
    const a = t.intervals[i];
    const x = mergedSequence[i];
    if (x <= 0n) return null;
    const r = { n: x, d: a };
    const g = gcdBig(r.n, r.d);
    const reduced = { n: r.n / g, d: r.d / g };
    if (ratio === null) {
      ratio = reduced;
    } else if (ratio.n !== reduced.n || ratio.d !== reduced.d) {
      return null;
    }
  }
  return ratio;
}

/**
 * The deterministic acceptance judgement for one concrete observation.
 *
 * @returns {{ accepted: boolean, rate: {n:bigint,d:bigint}|null, mergeAt: number|null }}
 */
export function judgeObservation(t, observation) {
  const candidates = mergeCandidates(observation, t);
  for (const cand of candidates) {
    const r = commonRatio(cand.sequence, t);
    if (r !== null && ratCmp(r, t.rateLo) >= 0 && ratCmp(r, t.rateHi) <= 0) {
      return { accepted: true, rate: r, mergeAt: cand.mergeAt };
    }
  }
  return { accepted: false, rate: null, mergeAt: null };
}

/** Boolean convenience predicate used by tests and the solver self-check. */
export function acceptsObservation(t, observation) {
  return judgeObservation(t, observation).accepted;
}

// A receipt carries a one-way integrity fingerprint instead of the raw rhythm.
import { createHash } from 'node:crypto';

/**
 * Stable non-reversible fingerprint of the rhythm parameters.  The digest is
 * safe to put on receipts: it never serialises the raw interval array itself.
 */
export function rhythmDigest(t) {
  const canonical = [
    `v=1`,
    `intervals=${t.intervals.map((v) => v.toString()).join(',')}`,
    `rate=${ratToString(t.rateLo)}..${ratToString(t.rateHi)}`,
    `repeat=${t.allowRepeat ? 1 : 0}`,
  ].join('|');
  return createHash('sha256').update(canonical, 'utf8').digest('hex');
}

/** Redacted, receipt-safe metadata for a stored template. */
export function safeTemplateMetadata(record) {
  return {
    templateId: record.id,
    owner: record.owner,
    version: record.version,
    status: 'committed',
    intervalCount: record.tpl.length,
    allowRepeat: record.tpl.allowRepeat,
    digest: record.digest,
    createdAt: record.createdAt,
    updatedAt: record.updatedAt ?? record.createdAt,
  };
}
