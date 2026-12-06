// Exact rational arithmetic backed by BigInt.
//
// The conflict judgement is existential over *integer* millisecond
// observations and a single uniform multiplier per template.  Rate bounds
// are therefore compared as exact fractions (decimal literals such as
// "0.8" become 4/5), never as binary floats, so inclusive boundaries are
// judged deterministically.

/** @param {bigint} a @param {bigint} b */
export function gcdBig(a, b) {
  if (a < 0n) a = -a;
  if (b < 0n) b = -b;
  while (b !== 0n) {
    const t = a % b;
    a = b;
    b = t;
  }
  return a;
}

/** @param {bigint} a @param {bigint} b */
export function lcmBig(a, b) {
  return (a / gcdBig(a, b)) * b;
}

/**
 * Normalise a fraction to lowest terms with a positive denominator.
 * @param {bigint|number|string} n numerator
 * @param {bigint|number|string} [d] denominator
 * @returns {{n: bigint, d: bigint}}
 */
export function rat(n, d = 1n) {
  const N = toBigIntValue(n);
  const D = toBigIntValue(d);
  if (D === 0n) throw new RangeError('rational denominator must not be zero');
  let nn = N;
  let dd = D;
  if (dd < 0n) {
    nn = -nn;
    dd = -dd;
  }
  const g = gcdBig(nn, dd);
  return { n: nn / g, d: dd / g };
}

/** Convert an integer-like value to BigInt. */
export function toBigIntValue(v) {
  if (typeof v === 'bigint') return v;
  if (typeof v === 'number') {
    if (!Number.isInteger(v) || !Number.isSafeInteger(v)) {
      throw new RangeError(`expected a safe integer, got ${String(v)}`);
    }
    return BigInt(v);
  }
  if (typeof v === 'string') {
    const s = v.trim();
    if (/^[+-]?\d+$/.test(s)) return BigInt(s);
    throw new RangeError(`expected an integer string, got ${JSON.stringify(v)}`);
  }
  throw new TypeError(`cannot convert ${typeof v} to BigInt`);
}

/**
 * Parse a positive rate bound.  Accepted forms:
 *   - number: 0.8 (its shortest decimal spelling is treated exactly)
 *   - string decimal: "0.8", "1", "1.25", "1e3"
 *   - string fraction: "3/4"
 *   - bigint / integer
 *
 * @returns {{n: bigint, d: bigint}} reduced positive fraction
 */
export function parseRate(v) {
  if (typeof v === 'bigint') return rat(v, 1n);
  if (typeof v === 'number') {
    if (!Number.isFinite(v) || v <= 0) {
      throw new RangeError(`rate bound must be a positive finite number, got ${v}`);
    }
    return parseDecimalString(String(v));
  }
  if (typeof v === 'string') {
    const s = v.trim();
    if (s.length === 0) throw new RangeError('rate bound must not be empty');
    if (s.includes('/')) {
      const [a, b] = s.split('/');
      if (b === undefined || a.trim() === '' || b.trim() === '') {
        throw new RangeError(`invalid fraction rate ${JSON.stringify(v)}`);
      }
      const r = rat(a.trim(), b.trim());
      if (r.n <= 0n) throw new RangeError(`rate bound must be positive, got ${v}`);
      return r;
    }
    const r = parseDecimalString(s);
    if (r.n <= 0n) throw new RangeError(`rate bound must be positive, got ${v}`);
    return r;
  }
  throw new TypeError(`unsupported rate bound ${JSON.stringify(v)}`);
}

/** Parse a decimal string (optionally with an exponent) into a fraction. */
function parseDecimalString(s) {
  const m = /^([+-]?)(\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$/.exec(s);
  if (!m) throw new RangeError(`invalid decimal rate ${JSON.stringify(s)}`);
  const sign = m[1] === '-' ? -1n : 1n;
  const intPart = m[2];
  const fracPart = m[3] ?? '';
  const exp = m[4] === undefined ? 0 : Number(m[4]);
  if (!Number.isFinite(exp)) throw new RangeError(`bad exponent in ${s}`);

  // Value = sign * digits / 10^fracLen * 10^exp
  const digits = BigInt(intPart + fracPart);
  const fracLen = fracPart.length;
  // numerator/denominator before applying exponent
  let num = sign * digits;
  let den = 10n ** BigInt(fracLen);
  if (exp >= 0) {
    num *= 10n ** BigInt(exp);
  } else {
    den *= 10n ** BigInt(-exp);
  }
  return rat(num, den);
}

/** Compare two rationals: -1 if a<b, 0 if equal, 1 if a>b. */
export function ratCmp(a, b) {
  const lhs = a.n * b.d;
  const rhs = b.n * a.d;
  if (lhs < rhs) return -1;
  if (lhs > rhs) return 1;
  return 0;
}

export function ratEq(a, b) {
  return a.n * b.d === b.n * a.d;
}

export function ratMul(a, b) {
  return rat(a.n * b.n, a.d * b.d);
}

export function ratDiv(a, b) {
  return rat(a.n * b.d, a.d * b.n);
}

export function ratAdd(a, b) {
  return rat(a.n * b.d + b.n * a.d, a.d * b.d);
}

export function ratSub(a, b) {
  return rat(a.n * b.d - b.n * a.d, a.d * b.d);
}

/** Floor(a / b) for positive BigInts a,b. */
export function floorDiv(a, b) {
  return a / b;
}

/** Ceil(a / b) for positive BigInts a,b. */
export function ceilDiv(a, b) {
  return (a + b - 1n) / b;
}

/** Render a rational as a stable canonical string ("3/4" or "2"). */
export function ratToString(r) {
  return r.d === 1n ? r.n.toString() : `${r.n.toString()}/${r.d.toString()}`;
}
