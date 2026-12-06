// Finite-field arithmetic for the agreed small prime p = F_p.
//
// Polynomials are stored as coefficient arrays in ascending power order
// (coeffs[i] is the coefficient of X^i), with every coefficient a canonical
// residue in [0, p-1]. Trailing zero coefficients are trimmed; the zero
// polynomial is encoded as [0].
//
// The task targets *small* primes, but modular products are evaluated with
// BigInt so that no Number overflow can occur even for larger primes.

/** Reduce an integer (Number safe integer or BigInt) modulo p to [0, p-1]. */
export function mod(n, p) {
  if (typeof n === 'bigint') {
    return Number(n % BigInt(p));
  }
  let r = n % p;
  if (r < 0) r += p;
  // Normalize negative zero (e.g. -101 % 101 === -0) to canonical +0.
  return r === 0 ? 0 : r;
}

/** Trial-division primality test, sufficient for the small agreed primes. */
export function isPrime(n) {
  if (!Number.isInteger(n) || n < 2) return false;
  if (n % 2 === 0) return n === 2;
  for (let d = 3; d * d <= n; d += 2) {
    if (n % d === 0) return false;
  }
  return true;
}

export function addMod(a, b, p) {
  return mod(a + b, p);
}

export function subMod(a, b, p) {
  return mod(a - b, p);
}

export function mulMod(a, b, p) {
  return Number((BigInt(a) * BigInt(b)) % BigInt(p));
}

export function powMod(a, e, p) {
  let base = mod(a, p);
  let result = 1;
  let exp = e;
  while (exp > 0) {
    if ((exp & 1) === 1) result = mulMod(result, base, p);
    base = mulMod(base, base, p);
    exp = Math.floor(exp / 2);
  }
  return result;
}

/**
 * Validate and canonicalize a coefficient array coming from a transcript or
 * from the prover. Throws TypeError for non-integer / non-array input.
 */
export function normalizePoly(coeffs, p) {
  if (!Array.isArray(coeffs)) {
    throw new TypeError('polynomial coefficients must be an array');
  }
  if (coeffs.length === 0) {
    return [0];
  }
  const out = new Array(coeffs.length);
  for (let i = 0; i < coeffs.length; i += 1) {
    const c = coeffs[i];
    if (typeof c !== 'number' || !Number.isSafeInteger(c)) {
      throw new TypeError(`coefficient at index ${i} is not a safe integer`);
    }
    out[i] = mod(c, p);
  }
  while (out.length > 1 && out[out.length - 1] === 0) {
    out.pop();
  }
  return out;
}

/** Formal degree; returns -1 for the zero polynomial. */
export function polyDegree(coeffs) {
  for (let i = coeffs.length - 1; i >= 0; i -= 1) {
    if (coeffs[i] !== 0) return i;
  }
  return -1;
}

/** Evaluate a polynomial at x in F_p using Horner's rule. */
export function evalPoly(coeffs, x, p) {
  const xp = mod(x, p);
  let acc = 0;
  for (let i = coeffs.length - 1; i >= 0; i -= 1) {
    acc = addMod(mulMod(acc, xp, p), coeffs[i], p);
  }
  return acc;
}

/** Polynomial addition over F_p (both arrays ascending). */
export function polyAdd(a, b, p) {
  const n = Math.max(a.length, b.length);
  const out = new Array(n).fill(0);
  for (let i = 0; i < n; i += 1) {
    const ai = i < a.length ? a[i] : 0;
    const bi = i < b.length ? b[i] : 0;
    out[i] = addMod(ai, bi, p);
  }
  return normalizePoly(out, p);
}

/** Polynomial multiplication over F_p (both arrays ascending). */
export function polyMul(a, b, p) {
  if (polyDegree(a) === -1 || polyDegree(b) === -1) return [0];
  const out = new Array(a.length + b.length - 1).fill(0);
  for (let i = 0; i < a.length; i += 1) {
    if (a[i] === 0) continue;
    for (let j = 0; j < b.length; j += 1) {
      if (b[j] === 0) continue;
      out[i + j] = addMod(out[i + j], mulMod(a[i], b[j], p), p);
    }
  }
  return normalizePoly(out, p);
}

/** True when two canonical coefficient arrays represent the same polynomial. */
export function polyEqual(a, b, p) {
  const na = normalizePoly(a, p);
  const nb = normalizePoly(b, p);
  return na.length === nb.length && na.every((v, i) => v === nb[i]);
}
