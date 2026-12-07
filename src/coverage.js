// Per-side received-log coverage, exact gap intervals and the common readable
// version watermark.
//
// Version intervals are INCLUSIVE integer ranges [from, to] of the global
// total-order version axis (log sequence numbers). Inputs accept any of:
//   [from, to]
//   { from, to }
//   { start, end }   (also interpreted as inclusive version bounds)
// Adjacent integer ranges such as [1,5] and [6,10] are merged because no
// integer log version is missing between them.

import { compareVersionsDefault } from './compare.js';

/**
 * Parse one received version range into canonical inclusive `{ from, to }`.
 */
export function parseVersionRange(input, context = 'range') {
  let from;
  let to;
  if (Array.isArray(input)) {
    if (input.length !== 2) {
      throw new TypeError(`${context}: expected [from, to] tuple, got ${JSON.stringify(input)}`);
    }
    [from, to] = input;
  } else if (input && typeof input === 'object') {
    from = input.from ?? input.start;
    to = input.to ?? input.end;
  } else {
    throw new TypeError(`${context}: unsupported range ${JSON.stringify(input)}`);
  }
  if (typeof from !== 'number' || !Number.isSafeInteger(from) ||
      typeof to !== 'number' || !Number.isSafeInteger(to)) {
    throw new TypeError(`${context}: version bounds must be safe integers, got ${JSON.stringify(input)}`);
  }
  if (from > to) {
    throw new RangeError(`${context}: range from ${from} is greater than to ${to}`);
  }
  return { from, to };
}

/**
 * Normalize a list of received ranges into sorted, disjoint, merged inclusive
 * intervals. Overlapping and adjacent (in integer version space) ranges merge.
 *
 * @param {Array<[number,number]|{from:number,to:number}|{start:number,end:number}>} ranges
 * @returns {{from:number,to:number}[]}
 */
export function normalizeLogRanges(ranges) {
  const list = (ranges ?? []).map((r, i) => parseVersionRange(r, `received range #${i}`));
  list.sort((a, b) => (a.from - b.from) || (a.to - b.to));
  /** @type {{from:number,to:number}[]} */
  const merged = [];
  for (const range of list) {
    const last = merged[merged.length - 1];
    // Adjacent integer intervals [a,b] + [b+1,c] cover every version.
    if (last && range.from <= last.to + 1) {
      if (range.to > last.to) last.to = range.to;
    } else {
      merged.push({ ...range });
    }
  }
  return merged;
}

/**
 * Complement of `covered` (already normalized/merged) inside the inclusive
 * domain [domainFrom, domainTo]. Returns exact missing intervals, ascending.
 */
export function missingIntervals(covered, domainFrom, domainTo) {
  if (!Number.isSafeInteger(domainFrom) || !Number.isSafeInteger(domainTo) || domainFrom > domainTo) {
    throw new RangeError(`missingIntervals: invalid domain [${domainFrom}, ${domainTo}]`);
  }
  /** @type {{from:number,to:number}[]} */
  const gaps = [];
  let cursor = domainFrom;
  for (const range of covered) {
    if (range.to < cursor) continue; // entirely before the moving cursor
    if (range.from > cursor) {
      const gapTo = Math.min(range.from - 1, domainTo);
      if (cursor <= gapTo) gaps.push({ from: cursor, to: gapTo });
    }
    cursor = Math.max(cursor, range.to + 1);
    if (cursor > domainTo) break;
  }
  if (cursor <= domainTo) gaps.push({ from: cursor, to: domainTo });
  return gaps;
}

/**
 * Length (in versions) of the contiguous covered prefix beginning at
 * `versionStart`. Returns `versionStart - 1` when the first version itself is
 * missing. Because normalized ranges merge adjacency, the first merged interval
 * is exactly the maximal gap-free prefix run.
 */
export function contiguousPrefixEnd(covered, versionStart) {
  const first = covered[0];
  if (!first || first.from > versionStart) return versionStart - 1;
  return first.to;
}

function maxCoveredEnd(covered, fallback) {
  return covered.reduce((m, r) => Math.max(m, r.to), fallback);
}

/**
 * Normalize the `coverage` argument, which may be either:
 *   { left: ranges, right: ranges }
 * or an array of `{ side, ranges }`.
 *
 * @returns {{side:string, covered:{from:number,to:number}[]}[]}
 */
export function normalizeCoverageMap(coverage) {
  if (coverage == null) return [];
  if (Array.isArray(coverage)) {
    return coverage.map((entry) => {
      if (!entry || typeof entry !== 'object' || entry.side === undefined) {
        throw new TypeError('coverage array entries must be { side, ranges }');
      }
      return { side: String(entry.side), covered: normalizeLogRanges(entry.ranges) };
    });
  }
  if (typeof coverage === 'object') {
    return Object.entries(coverage).map(([side, ranges]) => ({
      side,
      covered: normalizeLogRanges(ranges),
    }));
  }
  throw new TypeError('coverage must be an object keyed by side or an array of { side, ranges }');
}

/**
 * Assess coverage for every side over the version domain
 * [versionStart, versionEnd].
 *
 * The `highestCommonVersion` is the largest version v such that the whole
 * prefix [versionStart, v] is gap-free on EVERY side (capped at versionEnd).
 * It is `null` when even versionStart is not jointly covered.
 *
 * `blockers` are the exact intervals on the bottleneck side(s) whose contiguous
 * prefix ends at the common watermark: the first gap immediately after each
 * such side's prefix. These are the intervals that must be received to advance
 * the common readable version. Every remaining gap is available per side as
 * `sides[i].gaps`.
 *
 * @param {{coverage: object|Array, versionStart?: number, versionEnd?: number|null}} input
 */
export function assessReadiness({ coverage, versionStart = 1, versionEnd = null } = {}) {
  if (!Number.isSafeInteger(versionStart)) {
    throw new TypeError(`versionStart must be a safe integer, got ${String(versionStart)}`);
  }
  if (versionEnd !== null && (!Number.isSafeInteger(versionEnd) || versionEnd < versionStart)) {
    throw new RangeError(`versionEnd must be an integer >= versionStart, got ${String(versionEnd)}`);
  }

  const normalized = normalizeCoverageMap(coverage);
  const sides = normalized.map(({ side, covered }) => {
    const domainEnd = versionEnd ?? maxCoveredEnd(covered, versionStart - 1);
    const gaps = missingIntervals(covered, versionStart, domainEnd);
    const rawPrefixEnd = contiguousPrefixEnd(covered, versionStart);
    const prefixEnd = versionEnd === null ? rawPrefixEnd : Math.min(rawPrefixEnd, versionEnd);
    return {
      side,
      covered,
      prefixEnd,
      gaps,
      nextGap: gaps.length > 0 ? gaps[0] : null,
    };
  });

  const commonPrefixEnd = sides.length === 0
    ? versionStart - 1
    : Math.min(...sides.map((s) => s.prefixEnd));
  const highestCommonVersion = commonPrefixEnd >= versionStart ? commonPrefixEnd : null;

  /** @type {{side:string, range:{from:number,to:number}}[]} */
  const blockers = [];
  for (const sideReport of sides) {
    if (sideReport.prefixEnd === commonPrefixEnd && sideReport.nextGap !== null) {
      blockers.push({ side: sideReport.side, range: { ...sideReport.nextGap } });
    }
  }

  return {
    versionStart,
    versionEnd,
    commonPrefixEnd,
    highestCommonVersion,
    sides,
    blockers,
  };
}

/**
 * Gate a reader request at `targetVersion`: a side may serve the overall view
 * only when [versionStart, targetVersion] contains no missing interval on that
 * side. Returns every exact gap intersecting the requested window.
 */
export function evaluateTarget({ coverage, targetVersion, versionStart = 1 } = {}) {
  if (!Number.isSafeInteger(targetVersion)) {
    throw new TypeError(`targetVersion must be a safe integer, got ${String(targetVersion)}`);
  }
  if (targetVersion < versionStart) {
    throw new RangeError(`targetVersion ${targetVersion} is before versionStart ${versionStart}`);
  }
  const report = assessReadiness({ coverage, versionStart, versionEnd: targetVersion });
  /** @type {{side:string, range:{from:number,to:number}}[]} */
  const blockers = [];
  for (const sideReport of report.sides) {
    for (const gap of sideReport.gaps) {
      blockers.push({ side: sideReport.side, range: { ...gap } });
    }
  }
  return {
    targetVersion,
    publishable: blockers.length === 0,
    blockers,
    report,
  };
}

// Re-exported for callers that want the default comparator alongside coverage.
export { compareVersionsDefault };
