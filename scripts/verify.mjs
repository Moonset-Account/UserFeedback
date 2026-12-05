/**
 * Standalone local verification (zero dependencies).
 *
 * Runs a much larger randomized cross-check against the direct step-by-step
 * oracle plus targeted boundary / scale / replacement scenarios, using plain
 * node:assert so it executes on the Node runtime available in this sandbox
 * (Node 16.13.0) as well as the target Node.js 24.15.0.
 *
 * Usage: node scripts/verify.mjs
 */
import assert from 'node:assert/strict';
import { performance } from 'node:perf_hooks';
import { TelemetryEngine, AP, affinePower } from '../src/telemetry-engine.mjs';
import {
  bruteForward,
  bruteInverse,
  enumerateAPs,
  mulberry32,
  randomSegments,
  totalSteps,
} from '../tests/helpers/oracle.mjs';

let checks = 0;
function check(cond, msg) {
  checks += 1;
  assert.ok(cond, msg);
}

function verifyCase(segs, L, R, y, label) {
  const engine = new TelemetryEngine(segs);
  const aps = engine.inverseInterval(BigInt(L), BigInt(R), BigInt(y));
  const got = enumerateAPs(aps);
  const expected = bruteInverse(segs, L, R, y);
  assert.deepEqual(got, expected, `inverse mismatch: ${label} [${L},${R}] y=${y} segs=${JSON.stringify(segs)}`);
  for (const ap of aps) {
    for (const x of ap) {
      check(
        engine.forwardInterval(BigInt(L), BigInt(R), x) === BigInt(y),
        `round-trip failed for source ${x}`,
      );
    }
  }
  // Forward oracle on a spread of starts.
  const D = Number(engine.readingDomain(BigInt(L)));
  for (const x of [0n, 1n, 2n, BigInt(Math.max(D - 1, 0)), BigInt(D), 12345n, -7n]) {
    assert.equal(
      engine.forwardInterval(BigInt(L), BigInt(R), x),
      bruteForward(segs, L, R, x),
      `forward mismatch [${L},${R}] x=${x}`,
    );
    checks += 1;
  }
}

function main() {
  const tStart = performance.now();

  // 1) Large seeded randomized campaign across small composite moduli.
  const rng = mulberry32(20261206);
  let cases = 0;
  for (let i = 0; i < 4000; i += 1) {
    const segs = randomSegments(rng, {
      count: 1 + Math.floor(rng() * 5),
      maxMod: 12,
      maxSteps: 7,
    });
    const total = Number(totalSteps(segs));
    const L = Math.floor(rng() * (total + 1));
    const R = L + Math.floor(rng() * (total - L + 1));
    const domain = Number(new TelemetryEngine(segs).readingDomain(R === 0 ? 0 : R));
    const roll = rng();
    const y = roll < 0.85
      ? Math.floor(rng() * domain)
      : roll < 0.95
        ? domain + Math.floor(rng() * 4)
        : -Math.floor(rng() * 5) - 1;
    verifyCase(segs, L, R, y, `random#${i}`);
    cases += 1;
  }

  // 2) Exhaustive sweep over every interval/end for a fixed adversarial family.
  const family = [
    { a: 6, b: 4, mod: 12, steps: 2 }, // gcd-rich
    { a: 0, b: 5, mod: 7, steps: 3 }, // constant segment
    { a: 10, b: -3, mod: 15, steps: 1 }, // gcd(10,15)=5
    { a: 1, b: 1, mod: 1, steps: 2 }, // modulus 1
  ];
  const engine = new TelemetryEngine(family);
  const total = Number(totalSteps(family));
  for (let L = 0; L <= total; L += 1) {
    for (let R = L; R <= total; R += 1) {
      const d = Number(engine.readingDomain(R));
      const ends = R === L ? [0, 3, 99] : [...Array(Math.max(d, 1)).keys()];
      for (const y of ends) verifyCase(family, L, R, y, `family [${L},${R}] y=${y}`);
    }
  }

  // 3) Trillion-step single segment: independent scalar powmod + geometric sum.
  {
    const m = 1_000_003n; // prime
    const n = 5_000_000_000_000n;
    const a = 7n;
    const b = 11n;
    const e = affinePower(a, b, m, n);

    const powMod = (base, exp, mod) => {
      let r = 1n % mod;
      let bs = base % mod;
      while (exp > 0n) {
        if (exp & 1n) r = (r * bs) % mod;
        bs = (bs * bs) % mod;
        exp >>= 1n;
      }
      return r;
    };
    const expectA = powMod(a, n, m);
    // S = 1 + a + ... + a^(n-1) = (a^n - 1) / (a - 1) modulo m.
    const inv6 = modInverseSafe(a - 1n, m);
    const expectSum = ((expectA - 1n + m) % m) * inv6 % m;
    const expectB = b * expectSum % m;
    check(e.A === expectA, `affine A matches independent powmod (${e.A} vs ${expectA})`);
    check(e.B === expectB, `affine B matches geometric sum (${e.B} vs ${expectB})`);

    const eng = new TelemetryEngine([{ a, b, mod: m, steps: n }]);
    const y = eng.forward(3n, n);
    const aps = eng.inverseToStart(n, y);
    const union = AP.unionToArray(aps);
    // m prime and a^n non-zero mod m => slope invertible => exactly one source.
    check(union.length === 1, `expected exactly one source, got ${union.length}`);
    check(eng.forward(union[0], n) === y, 'unique source round-trips');
  }

  // 4) Replacement interleaving at scale-ish step counts.
  {
    const segs = [
      { a: 2n, b: 1n, mod: 6n, steps: 10 ** 12 },
      { a: 3n, b: 2n, mod: 10n, steps: 10 ** 12 },
      { a: 1n, b: -1n, mod: 7n, steps: 10 ** 12 },
    ];
    const eng = new TelemetryEngine(segs);
    const T = eng.totalSteps();
    const y1 = eng.forward(42n, T);
    const aps1 = eng.inverseToStart(T, y1);
    for (const ap of aps1) check(eng.forward(ap.first, T) === y1, 'pre-replace round trip');

    eng.replaceSegment(1, { a: 4n, b: 0n, mod: 12n, steps: 10 ** 12 });
    const y2 = eng.forward(42n, T);
    const aps2 = eng.inverseToStart(T, y2);
    for (const ap of aps2) check(eng.forward(ap.first, T) === y2, 'post-replace round trip');
    check(y1 !== y2 || aps1.length !== aps2.length, 'replacement visibly affects results');

    // Cross-interval query after replacement with a sub-interval crossing the
    // replaced boundary, checked against a moderate-step re-creation of the same
    // rules (same coefficients/moduli, small lengths) via the oracle.
    const small = [
      { a: 2, b: 1, mod: 6, steps: 2 },
      { a: 4, b: 0, mod: 12, steps: 2 },
      { a: 1, b: -1, mod: 7, steps: 2 },
    ];
    const smallEng = new TelemetryEngine(small);
    const smallT = Number(smallEng.totalSteps());
    for (let L = 0; L < smallT; L += 1) {
      for (let R = L + 1; R <= smallT; R += 1) {
        const d = Number(smallEng.readingDomain(R));
        for (let y = 0; y < d; y += 1) verifyCase(small, L, R, y, `small-cross [${L},${R}]`);
      }
    }
  }

  const ms = (performance.now() - tStart).toFixed(1);
  console.log(`verify.mjs OK: ${cases} randomized campaigns + exhaustive family + scale/replacement`);
  console.log(`assertions executed: ${checks}; elapsed ${ms}ms; node ${process.version}`);
}

function modInverseSafe(a, m) {
  // Local copy of extended gcd for the standalone script.
  let [oldR, r] = [((a % m) + m) % m, m];
  let [oldS, s] = [1n, 0n];
  while (r !== 0n) {
    const q = oldR / r;
    [oldR, r] = [r, oldR - q * r];
    [oldS, s] = [s, oldS - q * s];
  }
  return ((oldS % m) + m) % m;
}

main();
