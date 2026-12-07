// Byte-level helpers. Every symbol in the merge engine is a non-empty array of
// byte values (0..255). String inputs / string rule sides are encoded as UTF-8
// bytes, so plain ASCII synthetic data maps 1:1 to its byte values while raw
// byte arrays and Uint8Array inputs cover arbitrary byte-level cases.

/**
 * Normalize a BytesLike value to a fresh array of byte integers.
 * @param {string|Array<number>|Uint8Array} input
 * @returns {number[]}
 */
export function toBytes(input) {
  if (input === null || input === undefined) {
    throw new TypeError('bytes input must not be null or undefined');
  }
  if (typeof input === 'string') {
    return Array.from(new TextEncoder().encode(input));
  }
  if (input instanceof Uint8Array) {
    return Array.from(input);
  }
  if (Array.isArray(input)) {
    for (let i = 0; i < input.length; i += 1) {
      const b = input[i];
      if (!Number.isInteger(b) || b < 0 || b > 255) {
        throw new RangeError(`byte at index ${i} is not an integer in [0,255]: ${String(b)}`);
      }
    }
    return input.slice();
  }
  throw new TypeError(`unsupported bytes input type: ${typeof input}`);
}

/**
 * Canonical, collision-free key for a byte sequence.
 * @param {Array<number>|Uint8Array} bytes
 * @returns {string}
 */
export function bytesKey(bytes) {
  return Array.from(bytes).join(',');
}

/**
 * Canonical key for an adjacent ordered pair of symbols.
 * @param {Array<number>} left
 * @param {Array<number>} right
 * @returns {string}
 */
export function pairKey(left, right) {
  return `${bytesKey(left)}|${bytesKey(right)}`;
}

/** Concatenate two byte arrays without mutating either. */
export function concatBytes(left, right) {
  return left.concat(right);
}

/** Best-effort UTF-8 decoding for diagnostics; never throws on bad sequences. */
export function bytesToText(bytes) {
  return new TextDecoder('utf-8', { fatal: false }).decode(Uint8Array.from(bytes));
}

/** Deep equality for id sequences / byte arrays. */
export function deepEqualSeq(a, b) {
  return (
    Array.isArray(a) &&
    Array.isArray(b) &&
    a.length === b.length &&
    a.every((value, i) => Object.is(value, b[i]))
  );
}
