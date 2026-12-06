/**
 * Input validation helpers. Every public entry point funnels through these so
 * that malformed input fails fast with a stable error code instead of
 * producing a silently wrong address mapping.
 */

import { fail } from './errors.js';

const ADDRESS_LIMIT = 1n << 64n; // addresses are unsigned 64-bit

export function isPlainObject(value) {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

export function requireObject(value, what) {
  if (!isPlainObject(value)) {
    fail('INVALID_INPUT', `${what} must be a plain object`, { what });
  }
  return value;
}

export function requireString(value, what) {
  if (typeof value !== 'string' || value.length === 0) {
    fail('INVALID_INPUT', `${what} must be a non-empty string`, { what, value });
  }
  return value;
}

export function requireArch(value, what) {
  const arch = requireString(value, what);
  if (arch.trim() !== arch || /\s/.test(arch)) {
    fail('INVALID_INPUT', `${what} must not contain whitespace`, { what, value });
  }
  return arch;
}

/**
 * Accepts any non-negative integer, bigint, or canonical numeric string that
 * fits in an unsigned 64-bit integer. Returns a bigint. Fractional, negative,
 * exponent-notation and hex strings are rejected so that two callers cannot
 * describe the same address in two different textual ways.
 */
export function requireAddress(value, what) {
  let result;
  if (typeof value === 'bigint') {
    result = value;
  } else if (typeof value === 'number') {
    if (!Number.isInteger(value)) {
      fail('INVALID_INPUT', `${what} must be an integer address`, { what, value });
    }
    if (!Number.isSafeInteger(value)) {
      fail('INVALID_INPUT', `${what} exceeds the safe integer range; pass a bigint or decimal string`, {
        what,
        value,
      });
    }
    result = BigInt(value);
  } else if (typeof value === 'string') {
    if (!/^(0|[1-9][0-9]*)$/.test(value)) {
      fail('INVALID_INPUT', `${what} must be a canonical decimal address string`, { what, value });
    }
    result = BigInt(value);
  } else {
    fail('INVALID_INPUT', `${what} must be a bigint, safe integer or decimal string`, { what });
  }
  if (result < 0n || result >= ADDRESS_LIMIT) {
    fail('INVALID_INPUT', `${what} must fit in an unsigned 64-bit integer`, { what, value });
  }
  return result;
}

/**
 * Addresses are rendered as canonical `0x`-prefixed lowercase hex so results
 * compare cleanly regardless of how the caller supplied the input.
 */
export function hex(value) {
  return `0x${value.toString(16)}`;
}
