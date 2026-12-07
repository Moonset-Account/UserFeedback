// Boundary-safety analysis over a finite set of caller-supplied suffix
// candidates. A boundary is safe for the new tokenizer iff no final merge
// token straddles it for the current input itself and for every candidate
// suffix appended after the current input.

import { toBytes, bytesToText } from './bytes.js';
import { findCrossing } from './merge.js';

/**
 * Check one boundary against the base input and every candidate suffix.
 *
 * @param {object} args
 * @param {string|Array<number>|Uint8Array} args.input current bytes received so far
 * @param {Array<unknown>} args.rules new tokenizer merge rules
 * @param {number} args.boundary integer byte offset in the input
 * @param {Array<string|Array<number>|Uint8Array>} [args.suffixCandidates] finite candidate future suffixes
 * @returns {{
 *   boundary:number, baseLength:number, safe:boolean,
 *   checks: Array<{
 *     kind:'base'|'candidate', index:number|null,
 *     suffixBytes:number[]|null, suffixText:string|null,
 *     crossed:boolean,
 *     crossing:{start:number,end:number,bytes:number[]}|null
 *   }>,
 *   offenders: Array<object>
 * }}
 */
export function analyzeSuffixCandidates({ input, rules, boundary, suffixCandidates = [] }) {
  const base = toBytes(input);
  if (!Number.isInteger(boundary) || boundary < 0 || boundary > base.length) {
    throw new RangeError(
      `boundary must be an integer in [0, ${base.length}], got ${String(boundary)}`,
    );
  }
  if (!Array.isArray(suffixCandidates)) {
    throw new TypeError('suffixCandidates must be an array');
  }

  /** @type {Array<object>} */
  const checks = [];

  const baseCrossing = findCrossing(base, rules, boundary);
  checks.push({
    kind: 'base',
    index: null,
    suffixBytes: null,
    suffixText: null,
    crossed: baseCrossing !== null,
    crossing: baseCrossing,
  });

  suffixCandidates.forEach((candidate, index) => {
    const suffixBytes = toBytes(candidate);
    const extended = base.concat(suffixBytes);
    const crossing = findCrossing(extended, rules, boundary);
    checks.push({
      kind: 'candidate',
      index,
      suffixBytes,
      suffixText: bytesToText(suffixBytes),
      crossed: crossing !== null,
      crossing,
    });
  });

  const offenders = checks.filter((check) => check.crossed);
  return { boundary, baseLength: base.length, safe: offenders.length === 0, checks, offenders };
}

/**
 * Scan byte boundaries in increasing offset order and return the FIRST
 * (earliest) boundary that is safe for the base input and every suffix
 * candidate. Returns `null` when no boundary in `[minBoundary, maxBoundary]`
 * is safe.
 *
 * @param {object} args
 * @param {string|Array<number>|Uint8Array} args.input
 * @param {Array<unknown>} args.rules
 * @param {Array<string|Array<number>|Uint8Array>} [args.suffixCandidates]
 * @param {number} [args.minBoundary] inclusive, defaults to 0
 * @param {number} [args.maxBoundary] inclusive, defaults to input byte length
 * @returns {{boundary:number, safe:true, checks:Array<object>, offenders:Array<object>}|null}
 */
export function findEarliestSafeBoundary({
  input,
  rules,
  suffixCandidates = [],
  minBoundary = 0,
  maxBoundary,
}) {
  const base = toBytes(input);
  const min = Number.isInteger(minBoundary) ? minBoundary : 0;
  const max = Number.isInteger(maxBoundary) ? maxBoundary : base.length;
  if (min < 0 || max > base.length || min > max) {
    throw new RangeError(
      `scan range must satisfy 0 <= minBoundary(${min}) <= maxBoundary(${max}) <= ${base.length}`,
    );
  }

  for (let boundary = min; boundary <= max; boundary += 1) {
    const analysis = analyzeSuffixCandidates({ input: base, rules, boundary, suffixCandidates });
    if (analysis.safe) {
      return { boundary, safe: true, checks: analysis.checks, offenders: analysis.offenders };
    }
  }
  return null;
}
