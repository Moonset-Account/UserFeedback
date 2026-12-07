// Comparison primitives for keys and total-order versions.
//
// Versions in this library are dense-ish safe integers (log sequence numbers),
// so gap intervals can be computed exactly with integer arithmetic. Keys may be
// numbers, bigints or strings (or any comparable values when a custom
// `compareKey` is supplied).

/**
 * Default total ordering for keys. Numbers and bigints compare numerically;
 * strings compare lexicographically; mixed families fall back to `String`.
 *
 * @param {unknown} a
 * @param {unknown} b
 * @returns {-1|0|1}
 */
export function compareKeysDefault(a, b) {
  if (a === b) return 0;
  if (typeof a === 'number' && typeof b === 'number') {
    return a < b ? -1 : 1;
  }
  if (typeof a === 'bigint' && typeof b === 'bigint') {
    return a < b ? -1 : 1;
  }
  if (typeof a === 'string' && typeof b === 'string') {
    return a < b ? -1 : 1;
  }
  const sa = String(a);
  const sb = String(b);
  return sa < sb ? -1 : sa > sb ? 1 : 0;
}

/**
 * Default total ordering for versions: safe-integer ascending.
 *
 * @param {unknown} a
 * @param {unknown} b
 * @returns {-1|0|1}
 */
export function compareVersionsDefault(a, b) {
  if (
    typeof a !== 'number' ||
    !Number.isSafeInteger(a) ||
    typeof b !== 'number' ||
    !Number.isSafeInteger(b)
  ) {
    throw new TypeError(
      `Versions must be safe integers for exact gap arithmetic, got ${String(a)} and ${String(b)}. ` +
        'Supply a custom compareVersion and use the coverage helpers with integer ranges if you need another order.'
    );
  }
  return a < b ? -1 : a > b ? 1 : 0;
}

/** Comparator returning -1/0/1 -> pick the greater value. */
export function maxByCompare(a, b, compare) {
  return compare(a, b) >= 0 ? a : b;
}

/** Comparator returning -1/0/1 -> pick the smaller value. */
export function minByCompare(a, b, compare) {
  return compare(a, b) <= 0 ? a : b;
}
