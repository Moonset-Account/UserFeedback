/**
 * Tie-aware maximum non-empty contiguous segment monoid.
 *
 * The public tie rule is:
 *   1. largest segment sum
 *   2. earliest zero-based start
 *   3. shortest length
 *
 * A fold state keeps the best prefix and suffix with the directional tie
 * choices needed to form crossing segments.  The same concat operation is
 * used for forward and reversed chunk states, so reversing a tied sequence
 * is handled from an explicitly reversed aggregate rather than by moving the
 * winner selected under the forward tie rule.
 */

export const TIE_RULE = Object.freeze([
  'maximum-sum',
  'earliest-start',
  'shortest-length',
]);

export function normalizeInteger(value, fieldName = 'integer') {
  if (typeof value === 'bigint') return value;
  if (typeof value === 'number') {
    if (!Number.isFinite(value) || !Number.isInteger(value)) {
      throw new TypeError(`${fieldName} must be an integer`);
    }
    if (!Number.isSafeInteger(value)) {
      throw new RangeError(`${fieldName} is outside the safe Number range; use a BigInt`);
    }
    return BigInt(value);
  }
  if (typeof value === 'string' && /^[+-]?\d+$/.test(value.trim())) {
    return BigInt(value.trim());
  }
  throw new TypeError(`${fieldName} must be an integer (number, bigint, or decimal string)`);
}

export function normalizeIntegers(values) {
  if (!Array.isArray(values)) {
    throw new TypeError('samples must be an array of integers');
  }
  return values.map((value, index) => normalizeInteger(value, `samples[${index}]`));
}

export function emptyState() {
  return Object.freeze({
    length: 0,
    sum: 0n,
    prefix: null,
    suffix: null,
    best: null,
  });
}

export function singletonState(value) {
  const sum = normalizeInteger(value, 'sample');
  const candidate = Object.freeze({ sum, start: 0, length: 1 });
  return Object.freeze({
    length: 1,
    sum,
    prefix: candidate,
    suffix: candidate,
    best: candidate,
  });
}

/**
 * Compare two candidates using the public global tie order.
 * Returns positive when `a` is preferred.
 */
export function compareCandidates(a, b) {
  if (a.sum !== b.sum) return a.sum > b.sum ? 1 : -1;
  if (a.start !== b.start) return a.start < b.start ? 1 : -1;
  if (a.length !== b.length) return a.length < b.length ? 1 : -1;
  return 0;
}

function preferred(a, b) {
  if (a === null) return b;
  if (b === null) return a;
  return compareCandidates(a, b) >= 0 ? a : b;
}

function shifted(candidate, offset) {
  return {
    sum: candidate.sum,
    start: candidate.start + offset,
    length: candidate.length,
  };
}

/**
 * Concatenate two non-empty-or-empty fold states. Coordinates in the result
 * are relative to the beginning of `a + b`.
 */
export function concatStates(a, b) {
  if (a.length === 0) return b;
  if (b.length === 0) return a;

  const length = a.length + b.length;
  const sum = a.sum + b.sum;

  // Best prefix: a prefix ending inside A, or all of A plus a prefix of B.
  const fullAPlusBPrefix = {
    sum: a.sum + b.prefix.sum,
    start: 0,
    length: a.length + b.prefix.length,
  };
  const prefix = preferred(a.prefix, fullAPlusBPrefix);

  // Best suffix: a suffix inside B shifted into AB, or a suffix of A plus all B.
  const bSuffixShifted = shifted(b.suffix, a.length);
  const aSuffixPlusAllB = {
    sum: a.suffix.sum + b.sum,
    start: a.suffix.start,
    length: a.suffix.length + b.length,
  };
  const suffix = preferred(bSuffixShifted, aSuffixPlusAllB);

  // Best segment is inside A, inside B, or crosses the A/B boundary.
  const bestInsideB = shifted(b.best, a.length);
  const crossing = {
    sum: a.suffix.sum + b.prefix.sum,
    start: a.suffix.start,
    length: a.suffix.length + b.prefix.length,
  };
  const best = preferred(preferred(a.best, bestInsideB), crossing);

  return Object.freeze({ length, sum, prefix, suffix, best });
}

export function aggregateFromValues(values) {
  const integers = normalizeIntegers(values);
  let state = emptyState();
  for (const value of integers) {
    state = concatStates(state, singletonState(value));
  }
  return state;
}

export function candidateToPublic(candidate) {
  if (candidate === null) return null;
  return {
    sum: candidate.sum,
    start: candidate.start,
    end: candidate.start + candidate.length,
    length: candidate.length,
  };
}

export function stateToSummary(state) {
  return {
    length: state.length,
    sum: state.sum,
    best: candidateToPublic(state.best),
  };
}

export function candidateToDTO(candidate) {
  if (candidate === null) return null;
  return {
    sum: candidate.sum.toString(10),
    start: candidate.start,
    length: candidate.length,
  };
}

export function stateToDTO(state) {
  return {
    length: state.length,
    sum: state.sum.toString(10),
    prefix: candidateToDTO(state.prefix),
    suffix: candidateToDTO(state.suffix),
    best: candidateToDTO(state.best),
  };
}

export function candidateFromDTO(dto) {
  if (dto === null || dto === undefined) return null;
  if (typeof dto.sum !== 'string' || !/^[+-]?\d+$/.test(dto.sum)) {
    throw new TypeError('invalid candidate sum in proof');
  }
  return {
    sum: BigInt(dto.sum),
    start: dto.start,
    length: dto.length,
  };
}

export function stateFromDTO(dto) {
  if (!dto || typeof dto !== 'object') throw new TypeError('invalid fold state in proof');
  if (!Number.isInteger(dto.length) || dto.length < 0) {
    throw new TypeError('invalid state length in proof');
  }
  if (typeof dto.sum !== 'string' || !/^[+-]?\d+$/.test(dto.sum)) {
    throw new TypeError('invalid state sum in proof');
  }
  return {
    length: dto.length,
    sum: BigInt(dto.sum),
    prefix: candidateFromDTO(dto.prefix),
    suffix: candidateFromDTO(dto.suffix),
    best: candidateFromDTO(dto.best),
  };
}

export function summaryToDTO(summary) {
  return {
    length: summary.length,
    sum: summary.sum.toString(10),
    best: summary.best === null
      ? null
      : {
          sum: summary.best.sum.toString(10),
          start: summary.best.start,
          end: summary.best.end,
          length: summary.best.length,
        },
  };
}

export function summaryFromDTO(dto) {
  if (!dto || typeof dto !== 'object') throw new TypeError('invalid result in proof');
  return {
    length: dto.length,
    sum: BigInt(dto.sum),
    best: dto.best === null
      ? null
      : {
          sum: BigInt(dto.best.sum),
          start: dto.best.start,
          end: dto.best.end,
          length: dto.best.length,
        },
  };
}

/** Brute-force oracle used by tests and local diagnostics. */
export function bruteForceSummary(values) {
  const integers = normalizeIntegers(values);
  let best = null;
  for (let start = 0; start < integers.length; start += 1) {
    let sum = 0n;
    for (let end = start; end < integers.length; end += 1) {
      sum += integers[end];
      const candidate = { sum, start, length: end - start + 1 };
      if (best === null || compareCandidates(candidate, best) > 0) {
        best = candidate;
      }
    }
  }
  return stateToSummary({
    length: integers.length,
    sum: integers.reduce((acc, value) => acc + value, 0n),
    best,
  });
}
