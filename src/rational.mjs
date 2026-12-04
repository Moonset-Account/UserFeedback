// Exact rational arithmetic over BigInt, plus banker's (half-to-even) rounding.
// All rationals are kept normalized: denominator strictly positive, gcd = 1.
// Zero is always represented as 0n/1n.

function bigAbs(x) {
  return x < 0n ? -x : x;
}

export function gcd(a, b) {
  a = bigAbs(a);
  b = bigAbs(b);
  while (b !== 0n) {
    [a, b] = [b, a % b];
  }
  return a;
}

// Accept {n, d} (BigInt/number/string integers), two integer args, an integer,
// or another Rational-shaped object. Returns a normalized {n, d} object.
export function rat(n, d = 1n) {
  let num;
  let den;
  if (n !== null && typeof n === 'object') {
    num = BigInt(n.n);
    den = BigInt(n.d ?? 1n);
  } else {
    num = BigInt(n);
    den = BigInt(d);
  }
  if (den === 0n) {
    throw new RangeError('rational denominator must not be zero');
  }
  if (den < 0n) {
    num = -num;
    den = -den;
  }
  if (num === 0n) {
    return { n: 0n, d: 1n };
  }
  const g = gcd(num, den);
  return { n: num / g, d: den / g };
}

export function add(a, b) {
  a = rat(a);
  b = rat(b);
  return rat(a.n * b.d + b.n * a.d, a.d * b.d);
}

export function sub(a, b) {
  a = rat(a);
  b = rat(b);
  return rat(a.n * b.d - b.n * a.d, a.d * b.d);
}

export function mul(a, b) {
  a = rat(a);
  b = rat(b);
  return rat(a.n * b.n, a.d * b.d);
}

// Multiply a rational by an integer pulse count.
export function scaleInt(a, count) {
  a = rat(a);
  return rat(a.n * BigInt(count), a.d);
}

export function negate(a) {
  a = rat(a);
  return { n: -a.n, d: a.d };
}

export function sign(a) {
  a = rat(a);
  if (a.n === 0n) return 0;
  return a.n < 0n ? -1 : 1;
}

export function isZero(a) {
  return rat(a).n === 0n;
}

export function eq(a, b) {
  a = rat(a);
  b = rat(b);
  return a.n === b.n && a.d === b.d;
}

// Round to the nearest integer; a value exactly halfway between two integers
// rounds to the even one (round-half-to-even / banker's rounding).
// Works for both positive and negative values (e.g. -5/2 -> -6n, -3/2 -> -2n).
export function roundHalfEven(a) {
  a = rat(a);
  const q = a.n / a.d; // truncation toward zero
  const r = a.n % a.d; // sign follows the numerator
  if (r === 0n) return q;

  if (a.n > 0n) {
    const twice = r * 2n;
    if (twice < a.d) return q; // below the half
    if (twice > a.d) return q + 1n; // above the half
    // exactly one half -> choose the even neighbor
    return (q & 1n) === 0n ? q : q + 1n;
  }

  // negative numerator: r < 0n, q truncated toward zero (q > exact value).
  const twice = (-r) * 2n;
  if (twice < a.d) return q; // closer to q (toward zero)
  if (twice > a.d) return q - 1n; // closer to q-1
  // exactly one half -> choose the even neighbor
  return (q & 1n) === 0n ? q : q - 1n;
}

// Fractional part left after rounding, i.e. exact - rounded. Its sign follows
// the exact cumulative value; this is the carried remainder.
export function remainder(a) {
  return sub(a, { n: roundHalfEven(a), d: 1n });
}

// Human-readable form, e.g. {n:3n,d:2n} -> "3/2"; integers render without "/1".
export function ratToString(a) {
  a = rat(a);
  return a.d === 1n ? `${a.n}` : `${a.n}/${a.d}`;
}
