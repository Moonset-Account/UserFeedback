import assert from 'node:assert/strict';
import { test, describe, runLocal } from './harness.mjs';
import { TelemetryEngine, ArithmeticProgression } from '../src/telemetry-engine.mjs';
import { bruteForward, bruteInverse, enumerateAPs } from './helpers/oracle.mjs';

function assertAPUnionEquals(aps, expected) {
  const got = enumerateAPs(aps);
  assert.deepEqual(got, [...expected].map((x) => BigInt(x)).sort((a, b) => (a < b ? -1 : a > b ? 1 : 0)));
}

/** Every element of every returned AP must forward to the requested end. */
function assertAllSourcesForward(engine, from, to, end, aps) {
  let checked = 0n;
  for (const ap of aps) {
    for (const x of ap) {
      assert.equal(
        engine.forwardInterval(from, to, x),
        BigInt(end),
        `returned source ${x} of ${ap.toString()} must map to end ${end}`,
      );
      checked += 1n;
    }
  }
  return checked;
}

describe('inverse single segment', () => {
  test('coprime slope gives exactly one source', () => {
    const engine = new TelemetryEngine([{ a: 3, b: 1, mod: 10, steps: 1 }]);
    // 3x + 1 ≡ 4 (mod 10) -> 3x ≡ 3 -> x = 1 (inv 3 is 7).
    const aps = engine.inverseToStart(1n, 4n);
    assert.equal(aps.length, 1);
    assert.ok(aps[0] instanceof ArithmeticProgression);
    assert.deepEqual(aps[0].toArray(), [1n]);
    assertAllSourcesForward(engine, 0n, 1n, 4n, aps);
  });

  test('non-invertible composite slope gives d sources as one AP', () => {
    const engine = new TelemetryEngine([{ a: 4, b: 2, mod: 12, steps: 1 }]);
    const aps = engine.inverseToStart(1n, 6n);
    assert.equal(aps.length, 1);
    assert.equal(aps[0].first, 1n);
    assert.equal(aps[0].step, 3n);
    assert.equal(aps[0].count, 4n);
    assertAPUnionEquals(aps, [1, 4, 7, 10]);
    assertAllSourcesForward(engine, 0n, 1n, 6n, aps);

    // Independent brute-force completeness check.
    assert.deepEqual(bruteInverse([{ a: 4, b: 2, mod: 12, steps: 1 }], 0, 1, 6), [1n, 4n, 7n, 10n]);
  });

  test('same end value may have no source', () => {
    const engine = new TelemetryEngine([{ a: 4, b: 2, mod: 12, steps: 1 }]);
    const aps = engine.inverseToStart(1n, 0n);
    assert.deepEqual(aps, []);
    assert.deepEqual(bruteInverse([{ a: 4, b: 2, mod: 12, steps: 1 }], 0, 1, 0), []);
  });

  test('inverse over many steps in one segment uses the iterated map', () => {
    // f(x) = 2x (mod 6); f^2(x) = 4x (mod 6).
    const segs = [{ a: 2, b: 0, mod: 6, steps: 2 }];
    const engine = new TelemetryEngine(segs);
    const aps = engine.inverseToStart(2n, 4n);
    // 4x ≡ 4 (mod 6) -> gcd 2 -> x ≡ 1 (mod 3) -> {1,4}.
    assert.equal(aps.length, 1);
    assert.equal(aps[0].first, 1n);
    assert.equal(aps[0].step, 3n);
    assert.equal(aps[0].count, 2n);
    assertAPUnionEquals(aps, [1, 4]);
    assertAllSourcesForward(engine, 0n, 2n, 4n, aps);
    assert.deepEqual(bruteInverse(segs, 0, 2, 4), [1n, 4n]);

    // End 2: 4x ≡ 2 mod 6 -> 2x ≡ 1 mod 3 -> x ≡ 2 mod 3 -> {2,5}.
    const aps2 = engine.inverseToStart(2n, 2n);
    assertAPUnionEquals(aps2, [2, 5]);
    assertAllSourcesForward(engine, 0n, 2n, 2n, aps2);

    // End 1 is unreachable (parity).
    assert.deepEqual(engine.inverseToStart(2n, 1n), []);
  });

  test('trillion-step inverse stays compact and fast with huge gcd class', () => {
    // a = 0: after >=1 step every reading is exactly b; all m starts collide.
    const m = 1_000_000_000n;
    const hugeSteps = 10n ** 15n;
    const engine = new TelemetryEngine([{ a: 0n, b: 7n, mod: m, steps: hugeSteps }]);
    const t0 = Date.now();
    const aps = engine.inverseToStart(hugeSteps, 7n);
    const elapsed = Date.now() - t0;
    assert.equal(aps.length, 1);
    assert.equal(aps[0].first, 0n);
    assert.equal(aps[0].step, 1n);
    assert.equal(aps[0].count, m); // one AP encodes a billion sources
    assert.ok(elapsed < 2000, `query took ${elapsed}ms`);
    // Spot-check sources without enumerating the billion elements.
    assert.ok(aps[0].has(0n));
    assert.ok(aps[0].has(999_999_999n));
    assert.ok(aps[0].has(123_456_789n));
    assert.equal(engine.forward(123_456_789n, hugeSteps), 7n);
    // Wrong end has no source.
    assert.deepEqual(engine.inverseToStart(hugeSteps, 8n), []);
  });

  test('huge exponent with non-trivial slope still yields correct AP', () => {
    // m = 2^40; a = 2; after n = 10^12 steps the slope A = 2^n mod 2^40 = 0
    // (n >= 40), so F^n(x) = B constant. Compute B via the engine and verify
    // the inverse is either the whole domain or empty.
    const m = 2n ** 40n;
    const n = 1_000_000_000_000n;
    const engine = new TelemetryEngine([{ a: 2n, b: 1n, mod: m, steps: n }]);
    const end = engine.forward(0n, n);
    const aps = engine.inverseToStart(n, end);
    assert.equal(aps.length, 1);
    assert.equal(aps[0].count, m);
    assert.equal(aps[0].step, 1n);
    assert.ok(aps[0].has(m - 1n));
    assert.equal(engine.forward(m - 1n, n), end);
    // Here end = 2^n - 1 ≡ m - 1 (mod m); any other residue has no source
    // because the iterated slope vanished modulo 2^40.
    assert.equal(end, m - 1n);
    assert.deepEqual(engine.inverseToStart(n, 0n), []);
    assert.deepEqual(engine.inverseToStart(n, end + m), []); // out of domain
  });

  test('modulus 1 inverse semantics', () => {
    const hugeSteps = 10n ** 12n;
    const engine = new TelemetryEngine([{ a: 5, b: 3, mod: 1, steps: hugeSteps }]);
    assert.deepEqual(engine.inverseToStart(hugeSteps, 0n).map((a) => a.toArray()), [[0n]]);
    assert.deepEqual(engine.inverseToStart(hugeSteps, 1n), []);
  });
});

describe('inverse interval boundaries and domains', () => {
  test('zero-length interval returns the supplied value as singleton AP', () => {
    const engine = new TelemetryEngine([{ a: 2, b: 0, mod: 10, steps: 5 }]);
    const aps = engine.inverseInterval(3n, 3n, 7n);
    assert.deepEqual(aps.map((a) => a.toArray()), [[7n]]);
    assert.equal(engine.forwardInterval(3n, 3n, 7n), 7n);
  });

  test('end reading outside the ending segment domain has no source', () => {
    const engine = new TelemetryEngine([{ a: 1, b: 0, mod: 5, steps: 3 }]);
    assert.deepEqual(engine.inverseToStart(3n, 5n), []);
    assert.deepEqual(engine.inverseToStart(3n, -1n), []);
  });

  test('leading zero-step segment does not define the time-0 canonical domain', () => {
    // Segment 0 applies no steps (modulus 9 is irrelevant); segment 1 is the
    // first applied rule: 2*x mod 6. Canonical initial domain is [0,6).
    const segs = [
      { a: 99, b: 1, mod: 9, steps: 0 },
      { a: 2, b: 0, mod: 6, steps: 1 },
    ];
    const engine = new TelemetryEngine(segs);
    assert.equal(engine.readingDomain(0n), 6n);
    const aps = engine.inverseToStart(1n, 0n);
    assertAPUnionEquals(aps, bruteInverse(segs, 0, 1, 0));
    assertAPUnionEquals(aps, [0, 3]);
    assertAllSourcesForward(engine, 0n, 1n, 0n, aps);

    // The periodic extension is documented: x = 6 also maps to 0, but the
    // canonical AP list represents the complete residue system in [0,6).
    assert.equal(engine.forward(6n, 1n), 0n);
  });

  test('start exactly at a segment boundary uses the previous modulus domain', () => {
    // Segment 0: m=6, a=2,b=0, 1 step -> R1 = 2*x mod 6 in {0,2,4}.
    // Segment 1: m=10, a=2,b=0, 1 step -> R2 = 2*R1 mod 10.
    const segs = [
      { a: 2, b: 0, mod: 6, steps: 1 },
      { a: 2, b: 0, mod: 10, steps: 1 },
    ];
    const engine = new TelemetryEngine(segs);

    // Query [1,2] applies ONLY segment 1; the start reading R1 lives in the
    // previous segment's domain [0,6), so the mod-10 solution z=7 is excluded.
    assertAPUnionEquals(engine.inverseInterval(1n, 2n, 2n), bruteInverse(segs, 1, 2, 2));
    assertAPUnionEquals(engine.inverseInterval(1n, 2n, 2n), [1]); // 2z≡2 -> {1,6}, keep <6 -> {1}
    assertAPUnionEquals(engine.inverseInterval(1n, 2n, 4n), bruteInverse(segs, 1, 2, 4));
    assertAPUnionEquals(engine.inverseInterval(1n, 2n, 4n), [2]); // {2,7} -> keep {2}
    assertAPUnionEquals(engine.inverseInterval(1n, 2n, 0n), bruteInverse(segs, 1, 2, 0));
    assertAPUnionEquals(engine.inverseInterval(1n, 2n, 0n), [0, 5]);
    for (const y of [0n, 2n, 4n]) {
      assertAllSourcesForward(engine, 1n, 2n, y, engine.inverseInterval(1n, 2n, y));
    }

    // Full [0,2] chain: the boundary projection happens between the two layers.
    // Trajectories from x in [0,6): x -> R1 in {0,2,4} -> R2 in {0,4,8}.
    const full4 = engine.inverseInterval(0n, 2n, 4n);
    assertAPUnionEquals(full4, bruteInverse(segs, 0, 2, 4));
    assertAPUnionEquals(full4, [1, 4]);
    assertAllSourcesForward(engine, 0n, 2n, 4n, full4);

    const full0 = engine.inverseInterval(0n, 2n, 0n);
    assertAPUnionEquals(full0, bruteInverse(segs, 0, 2, 0));
    assertAPUnionEquals(full0, [0, 3]);
    assertAllSourcesForward(engine, 0n, 2n, 0n, full0);

    assert.deepEqual(engine.inverseInterval(0n, 2n, 2n), []); // R2 never equals 2
    assert.deepEqual(bruteInverse(segs, 0, 2, 2), []);
  });

  test('boundary domain larger than the right modulus keeps periodic representatives', () => {
    // Previous segment modulus 20 (boundary reading domain [0,20));
    // next segment modulus 6 with a=0,b=3: every step outputs 3 regardless of input.
    const segs = [
      { a: 1, b: 0, mod: 20, steps: 1 }, // R1 = x mod 20
      { a: 0, b: 3, mod: 6, steps: 1 }, // R2 = 3
    ];
    const engine = new TelemetryEngine(segs);
    const aps = engine.inverseInterval(1n, 2n, 3n);
    // Invert seg1: slope 0, constant 3 ≡ end 3 -> all input residues mod 6.
    // Project periodic class {r + k*1? ...} onto [0,20): every z in 0..19 works
    // because seg1 ignores z entirely (a=0). Expected AP union covers 0..19.
    const values = enumerateAPs(aps);
    assert.deepEqual(values, [...Array(20).keys()].map((i) => BigInt(i)));
    assertAllSourcesForward(engine, 1n, 2n, 3n, aps);
    assert.deepEqual(bruteInverse(segs, 1, 2, 3), [...Array(20).keys()].map((i) => BigInt(i)));

    // End 4 is impossible (seg1 always outputs 3 mod 6).
    assert.deepEqual(engine.inverseInterval(1n, 2n, 4n), []);
  });

  test('inverse over a tail partial chunk inside one segment', () => {
    // Segment m=8, a=3, b=1, 5 steps; query [2,5] applies 3 steps of it.
    const segs = [{ a: 3, b: 1, mod: 8, steps: 5 }];
    const engine = new TelemetryEngine(segs);
    for (const y of [0n, 1n, 2n, 3n, 4n, 5n, 6n, 7n]) {
      const aps = engine.inverseInterval(2n, 5n, y);
      assertAPUnionEquals(aps, bruteInverse(segs, 2, 5, y));
      assertAllSourcesForward(engine, 2n, 5n, y, aps);
    }
  });
});

describe('inverse cross-segment deterministic scenarios', () => {
  test('two segments with different composite moduli, multiple sources each layer', () => {
    const segs = [
      { a: 2, b: 1, mod: 6, steps: 2 }, // F0^2
      { a: 4, b: 2, mod: 12, steps: 1 }, // F1
    ];
    const engine = new TelemetryEngine(segs);
    const total = engine.totalSteps();
    for (let y = 0n; y < 12n; y += 1n) {
      const aps = engine.inverseToStart(total, y);
      assertAPUnionEquals(aps, bruteInverse(segs, 0, total, y));
      assertAllSourcesForward(engine, 0n, total, y, aps);
    }
  });

  test('replacement creates and removes sources and re-query stays exact', () => {
    const segs = [
      { a: 2, b: 0, mod: 6, steps: 1 },
      { a: 1, b: 0, mod: 10, steps: 1 },
    ];
    const engine = new TelemetryEngine(segs);
    const total = 2n;

    // Original middle/last rule a=1,b=0,m=10 is invertible: chain is R2 = R1.
    for (let y = 0n; y < 10n; y += 1n) {
      const aps = engine.inverseToStart(total, y);
      assertAPUnionEquals(aps, bruteInverse(segs, 0, total, y));
    }

    // Replace the LAST segment with a non-invertible rule (a=2,b=0,m=10).
    engine.replaceSegment(1, { a: 2, b: 0, mod: 10, steps: 1 });
    const replaced = [segs[0], { a: 2, b: 0, mod: 10, steps: 1 }];
    for (let y = 0n; y < 10n; y += 1n) {
      const aps = engine.inverseToStart(total, y);
      assertAPUnionEquals(aps, bruteInverse(replaced, 0, total, y));
      assertAllSourcesForward(engine, 0n, total, y, aps);
    }

    // Replace the middle (first) segment too; cross query must use both new rules.
    engine.replaceSegment(0, { a: 4, b: 2, mod: 12, steps: 1 });
    const replaced2 = [
      { a: 4, b: 2, mod: 12, steps: 1 },
      { a: 2, b: 0, mod: 10, steps: 1 },
    ];
    for (let y = 0n; y < 10n; y += 1n) {
      const aps = engine.inverseToStart(total, y);
      assertAPUnionEquals(aps, bruteInverse(replaced2, 0, total, y));
      assertAllSourcesForward(engine, 0n, total, y, aps);
    }
  });

  test('query spec unified operator routes forward and inverse', () => {
    const engine = new TelemetryEngine([{ a: 2, b: 1, mod: 10, steps: 3 }]);
    assert.equal(engine.query({ to: 3, start: 0n }), engine.forward(0n, 3n));
    const aps = engine.query({ to: 3, end: engine.forward(0n, 3n) });
    assertAPUnionEquals(aps, bruteInverse([{ a: 2, b: 1, mod: 10, steps: 3 }], 0, 3, engine.forward(0n, 3n)));
    assert.throws(() => engine.query({ to: 1 }), /query spec requires either/);
  });
});

await runLocal();
