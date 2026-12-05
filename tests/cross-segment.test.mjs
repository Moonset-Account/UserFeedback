import assert from 'node:assert/strict';
import { test, describe, runLocal } from './harness.mjs';
import { TelemetryEngine } from '../src/telemetry-engine.mjs';
import {
  bruteForward,
  bruteInverse,
  enumerateAPs,
  mulberry32,
  randomSegments,
  totalSteps,
} from './helpers/oracle.mjs';

/** Compare engine inverse AP union with the exhaustive brute-force oracle. */
function assertInverseMatchesOracle(engine, segs, from, to, end, label) {
  const aps = engine.inverseInterval(from, to, end);
  const got = enumerateAPs(aps);
  const expected = bruteInverse(segs, from, to, end);
  assert.deepEqual(got, expected, `inverse mismatch for ${label} [${from},${to}] end=${end}`);
  // The headline requirement: every returned start, whatever AP it comes from,
  // must forward to the requested end.
  for (const ap of aps) {
    for (const x of ap) {
      assert.equal(
        engine.forwardInterval(from, to, x),
        BigInt(end),
        `returned source ${x} failed forward check (${label})`,
      );
    }
  }
  return aps;
}

function assertForwardMatchesOracle(engine, segs, from, to, x, label) {
  assert.equal(
    engine.forwardInterval(from, to, x),
    bruteForward(segs, from, to, x),
    `forward mismatch for ${label} [${from},${to}] x=${x}`,
  );
}

describe('randomized cross-segment oracle', () => {
  test('200 seeded random engines: forward and inverse exact against brute force', () => {
    const rng = mulberry32(0x5eed_1234);
    let inverseCases = 0;
    let forwardCases = 0;
    for (let caseIdx = 0; caseIdx < 200; caseIdx += 1) {
      const segs = randomSegments(rng, { count: 1 + Math.floor(rng() * 4), maxMod: 11, maxSteps: 6 });
      const engine = new TelemetryEngine(segs);
      const total = Number(totalSteps(segs));
      assert.equal(engine.totalSteps(), BigInt(total));

      // Forward checks at every time and several starts (including out-of-domain).
      for (let t = 0; t <= total; t += 1) {
        for (const x of [0n, 1n, 2n, 7n, 50n, -3n]) {
          assertForwardMatchesOracle(engine, segs, 0, BigInt(t), x, `case ${caseIdx}`);
          forwardCases += 1;
        }
      }

      // Random intervals with random ends drawn from the ending domain plus
      // a few out-of-range values.
      for (let q = 0; q < 24; q += 1) {
        const L = Math.floor(rng() * (total + 1));
        const R = L + Math.floor(rng() * (total - L + 1));
        const endDomain = Number(engine.readingDomain(R === 0 ? 0 : R));
        let end;
        const pick = rng();
        if (pick < 0.8) end = Math.floor(rng() * endDomain);
        else if (pick < 0.9) end = endDomain + Math.floor(rng() * 3); // out of domain
        else end = -Math.floor(rng() * 3) - 1; // negative
        assertInverseMatchesOracle(engine, segs, BigInt(L), BigInt(R), BigInt(end), `case ${caseIdx}`);
        inverseCases += 1;

        // Also forward-check a handful of arbitrary starts on the same interval.
        for (const x of [0n, 1n, BigInt(endDomain), BigInt(endDomain + 3)]) {
          assertForwardMatchesOracle(engine, segs, BigInt(L), BigInt(R), x, `case ${caseIdx}`);
          forwardCases += 1;
        }
      }
    }
    assert.ok(inverseCases >= 1000, `expected many inverse cases, got ${inverseCases}`);
    assert.ok(forwardCases > 5000, `expected many forward cases, got ${forwardCases}`);
    console.log(`  randomized oracle: ${forwardCases} forward + ${inverseCases} inverse cases verified`);
  });

  test('dense small-modulus exhaustive sweep over all intervals and ends', () => {
    // Hand-built dense family: every segment modulus in 1..4, varied slopes,
    // short steps; exhaustively check every interval and every possible end.
    const families = [
      [{ a: 0, b: 0, mod: 1, steps: 1 }],
      [{ a: 1, b: 1, mod: 2, steps: 2 }],
      [{ a: 2, b: 1, mod: 3, steps: 2 }],
      [{ a: 2, b: 0, mod: 4, steps: 2 }],
      [
        { a: 2, b: 1, mod: 3, steps: 2 },
        { a: 0, b: 2, mod: 4, steps: 1 },
      ],
      [
        { a: 3, b: 2, mod: 4, steps: 1 },
        { a: 2, b: 2, mod: 3, steps: 2 },
        { a: 1, b: -1, mod: 2, steps: 1 },
      ],
      [
        { a: 4, b: 0, mod: 6, steps: 1 },
        { a: 3, b: 1, mod: 4, steps: 2 },
        { a: 2, b: 0, mod: 9, steps: 1 },
      ],
    ];
    for (const segs of families) {
      const engine = new TelemetryEngine(segs);
      const total = Number(totalSteps(segs));
      for (let L = 0; L <= total; L += 1) {
        for (let R = L; R <= total; R += 1) {
          const domain = Number(engine.readingDomain(R));
          const ends = R === L ? [0n, 1n, 5n] : [...Array(domain).keys()].map((i) => BigInt(i));
          for (const y of ends) {
            assertInverseMatchesOracle(engine, segs, BigInt(L), BigInt(R), y,
              `family ${JSON.stringify(segs)} [${L},${R}]`);
          }
          for (let x = 0; x < Math.max(domain, 1); x += 1) {
            assertForwardMatchesOracle(engine, segs, BigInt(L), BigInt(R), BigInt(x),
              `family [${L},${R}]`);
          }
        }
      }
    }
  });
});

describe('mutation interleaving and repeated queries', () => {
  test('queries interleave with middle-segment replacement and stay consistent', () => {
    const rng = mulberry32(0xc0ffee);
    const initial = [
      { a: 2, b: 1, mod: 7, steps: 2 },
      { a: 3, b: 0, mod: 11, steps: 3 },
      { a: 1, b: 2, mod: 5, steps: 2 },
    ];
    const engine = new TelemetryEngine(initial);
    let current = initial.map((s) => ({ ...s }));

    for (let round = 0; round < 12; round += 1) {
      // A batch of mixed queries against the current layout.
      const total = Number(totalSteps(current));
      for (let q = 0; q < 8; q += 1) {
        const L = Math.floor(rng() * (total + 1));
        const R = L + Math.floor(rng() * (total - L + 1));
        const y = BigInt(Math.floor(rng() * Number(engine.readingDomain(R))));
        assertInverseMatchesOracle(engine, current, BigInt(L), BigInt(R), y, `round ${round}`);
        const x = BigInt(Math.floor(rng() * 20));
        assertForwardMatchesOracle(engine, current, BigInt(L), BigInt(R), x, `round ${round}`);
      }

      // Replace the middle segment (index 1) with a fresh random rule.
      const replacement = randomSegments(rng, { count: 1, maxMod: 9, maxSteps: 4 })[0];
      engine.replaceSegment(1, replacement);
      current = current.map((s, i) => (i === 1 ? { ...replacement } : s));

      // Re-query a cross-segment interval spanning all three segments.
      assertInverseMatchesOracle(engine, current, 0n, totalSteps(current), 0n, `post-replace ${round}`);
      assertForwardMatchesOracle(engine, current, 0n, totalSteps(current), 3n, `post-replace ${round}`);

      // Flip the middle segment again via patch and verify.
      engine.updateSegment(1, { b: (replacement.b + round) % replacement.mod });
      current = current.map((s, i) => (i === 1 ? { ...s, b: (replacement.b + round) % replacement.mod } : s));
      assertForwardMatchesOracle(engine, current, 0n, totalSteps(current), 5n, `patch ${round}`);
    }
  });

  test('same engine answers many repeated queries identically and independently', () => {
    const segs = [
      { a: 2, b: 3, mod: 13, steps: 4 },
      { a: 5, b: 1, mod: 17, steps: 6 },
    ];
    const engine = new TelemetryEngine(segs);
    const results = [];
    for (let i = 0; i < 50; i += 1) {
      const aps = engine.inverseToStart(10n, 7n);
      results.push(enumerateAPs(aps).join(','));
    }
    assert.ok(results.every((r) => r === results[0]));
    const expected = bruteInverse(segs, 0, 10, 7);
    assert.equal(results[0], expected.join(','));

    // Forward queries are pure too.
    const f1 = engine.forward(3n, 10n);
    for (let i = 0; i < 20; i += 1) assert.equal(engine.forward(3n, 10n), f1);
  });

  test('removing a segment changes cross-segment layout and queries', () => {
    const segs = [
      { a: 2, b: 0, mod: 6, steps: 1 },
      { a: 2, b: 0, mod: 10, steps: 1 },
      { a: 1, b: 1, mod: 4, steps: 1 },
    ];
    const engine = new TelemetryEngine(segs);
    assert.equal(engine.totalSteps(), 3n);
    assertInverseMatchesOracle(engine, segs, 0, 3, engine.forward(0n, 3n), 'before remove');

    engine.removeSegment(1);
    const after = [segs[0], segs[2]];
    assert.equal(engine.totalSteps(), 2n);
    assertInverseMatchesOracle(engine, after, 0, 2, engine.forward(0n, 2n), 'after remove');
    assertForwardMatchesOracle(engine, after, 0, 2, 2n, 'after remove');
  });
});

describe('scale and API shape', () => {
  test('many segments with trillion-step blocks answer quickly', () => {
    const segs = [];
    for (let i = 0; i < 24; i += 1) {
      segs.push({
        a: (i * 7 + 3) % 97,
        b: (i * 13 + 1) % 89,
        mod: 97 + (i % 5) * 7, // composite-ish varied moduli
        steps: 10n ** 12n + BigInt(i),
      });
    }
    const engine = new TelemetryEngine(segs);
    const total = engine.totalSteps();
    assert.equal(total, 24n * (10n ** 12n) + BigInt((24 * 23) / 2));

    const t0 = Date.now();
    const f = engine.forward(123456789n, total);
    const tForward = Date.now() - t0;
    assert.ok(typeof f === 'bigint' && f >= 0n);

    const t1 = Date.now();
    const aps = engine.inverseToStart(total, f);
    const tInverse = Date.now() - t1;
    assert.ok(tForward < 5000, `forward slow: ${tForward}ms`);
    assert.ok(tInverse < 5000, `inverse slow: ${tInverse}ms, pieces=${aps.length}`);

    // Every returned AP is an exact preimage piece, so its first element must
    // round-trip to `f`; we deliberately do not enumerate the (small-domain but
    // symbolically huge-count) sets here.
    for (const ap of aps) {
      assert.ok(ap.count > 0n);
      assert.equal(engine.forward(ap.first, total), f);
    }
    console.log(`  scale: forward ${tForward}ms, inverse ${tInverse}ms, AP pieces ${aps.length}`);
  });

  test('returned AP objects expose BigInt fields and compact JSON', () => {
    const hugeSteps = 10n ** 14n;
    const engine = new TelemetryEngine([{ a: 4, b: 2, mod: 12, steps: hugeSteps }]);
    const aps = engine.inverseToStart(hugeSteps, 6n);
    assert.equal(aps.length, 1);
    const ap = aps[0];
    assert.equal(typeof ap.first, 'bigint');
    assert.equal(typeof ap.step, 'bigint');
    assert.equal(typeof ap.count, 'bigint');
    const json = ap.toJSON();
    assert.equal(typeof json.first, 'string');
    assert.match(ap.toString(), /AP\{/);
  });
});

await runLocal();
