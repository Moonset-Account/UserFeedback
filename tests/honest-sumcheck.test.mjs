import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  E,
  createSpec,
  computeClaim,
  generateTranscript,
  verifyTranscript,
  assertValidTranscript,
  serializeTranscript,
  parseTranscript,
  randomSeed,
} from '../src/index.mjs';
import {
  demoSpec,
  linearXSpec,
  squareSpec,
  constantSpec,
  p2Spec,
  bruteForceClaim,
  syntacticDegreeBounds,
  rng,
  randomExpression,
  clone,
} from './fixtures.mjs';

// Expected step-kind sequence for n variables:
// claim, then per round [polynomial, endpoint-check, challenge, claim-update],
// then final-anchor. Total = 1 + 4n + 1.
function assertStepShape(t, n) {
  const kinds = t.steps.map((s) => s.kind);
  const expected = ['claim'];
  for (let r = 1; r <= n; r += 1) {
    expected.push('polynomial', 'endpoint-check', 'challenge', 'claim-update');
  }
  expected.push('final-anchor');
  assert.deepEqual(kinds, expected);
  assert.equal(t.steps.length, 4 * n + 2);
  t.steps.forEach((s, i) => assert.equal(s.seq, i, `seq at ${i}`));
}

test('hand anchor: P(x)=x over F5, one round, challenge 3', () => {
  const spec = linearXSpec();
  assert.equal(computeClaim(spec), 1); // x=0 -> 0, x=1 -> 1
  const t = generateTranscript(spec, { challenges: [3] });
  assertStepShape(t, 1);

  assert.equal(t.claim, 1);
  assert.deepEqual(t.steps[1].coefficients, [0, 1]); // g(X) = X
  assert.deepEqual(
    [t.steps[2].endpoint0, t.steps[2].endpoint1, t.steps[2].endpointSum, t.steps[2].expectedClaim],
    [0, 1, 1, 1],
  );
  assert.equal(t.steps[2].ok, true);
  assert.equal(t.steps[3].value, 3);
  assert.equal(t.steps[4].claim, 3); // g(3) = 3
  const anchor = t.steps[5];
  assert.equal(anchor.kind, 'final-anchor');
  assert.deepEqual(anchor.challenges, [3]);
  assert.equal(anchor.expressionValue, 3); // P(3)
  assert.equal(anchor.claim, 3);
  assert.equal(anchor.ok, true);

  const result = verifyTranscript(spec, t);
  assert.equal(result.valid, true, result.valid ? '' : result.violation.message);
  assert.equal(result.claim, 1);
  assert.equal(result.finalClaim, 3);
  assert.deepEqual(result.challenges, [3]);
  assert.equal(result.expressionValue, 3);
  assert.equal(result.rounds[0].endpoint.endpointSum, 1);
  assert.equal(result.rounds[0].degree, 1);

  // JSON round trip keeps the proof replayable.
  const replayed = parseTranscript(serializeTranscript(t));
  assert.equal(verifyTranscript(spec, replayed).valid, true);
  assert.doesNotThrow(() => assertValidTranscript(spec, t));
});

test('hand anchor: P(x,y)=xy+x+y+3 over F101 with challenges [10,20]', () => {
  const spec = demoSpec();
  assert.equal(computeClaim(spec), 17); // 3 + 4 + 4 + 6

  const t = generateTranscript(spec, { challenges: [10, 20] });
  assertStepShape(t, 2);

  // Round 1: g1(X) = sum_y P(X,y) = (X+3) + (2X+4) = 3X + 7.
  assert.deepEqual(t.steps[1].coefficients, [7, 3]);
  assert.deepEqual(
    [t.steps[2].endpoint0, t.steps[2].endpoint1, t.steps[2].endpointSum],
    [7, 10, 17],
  );
  assert.equal(t.steps[4].claim, 37); // g1(10) = 7 + 30 = 37

  // Round 2: g2(Y) = P(10,Y) = 11Y + 13.
  assert.deepEqual(t.steps[5].coefficients, [13, 11]);
  assert.deepEqual(
    [t.steps[6].endpoint0, t.steps[6].endpoint1, t.steps[6].endpointSum],
    [13, 24, 37],
  );
  assert.equal(t.steps[8].claim, 31); // g2(20) = 13 + 220 = 233 = 31 mod 101

  const anchor = t.steps[9];
  assert.deepEqual(anchor.challenges, [10, 20]);
  assert.equal(anchor.expressionValue, 31); // P(10,20) = 233 mod 101
  assert.equal(anchor.claim, 31);

  const result = verifyTranscript(spec, t);
  assert.equal(result.valid, true, result.valid ? '' : JSON.stringify(result.violation));
  assert.equal(result.finalClaim, 31);
});

test('degree boundary: polynomial of exactly the agreed degree is accepted', () => {
  const spec = squareSpec(); // (x+1)^2 over F7, bound 2
  assert.equal(computeClaim(spec), 5); // P(0)=1, P(1)=4
  const t = generateTranscript(spec, { challenges: [3] });
  assert.deepEqual(t.steps[1].coefficients, [1, 2, 1]);
  assert.equal(t.steps[1].coefficients.length - 1, 2);
  assert.equal(t.steps[2].endpointSum, 5); // g(0)+g(1) = 1 + 4
  assert.equal(t.steps[4].claim, 2); // P(3)=16 mod 7 = 2
  assert.equal(verifyTranscript(spec, t).valid, true);

  // The same expression cannot be generated under a tighter bound 1.
  const tight = createSpec({
    prime: 7,
    variables: ['x'],
    degreeBounds: [1],
    expression: spec.expression,
  });
  assert.throws(
    () => generateTranscript(tight, { challenges: [3] }),
    /exceeds the agreed per-variable degree cap/,
  );
});

test('boundary n=0: constant polynomial yields a claim step and only an anchor', () => {
  const spec = constantSpec(7, 13);
  assert.deepEqual(spec.variables, []);
  assert.equal(computeClaim(spec), 7);
  const t = generateTranscript(spec, { challenges: [] });
  assert.equal(t.steps.length, 2);
  assert.deepEqual(t.steps.map((s) => s.kind), ['claim', 'final-anchor']);
  assert.equal(t.steps[0].claim, 7);
  assert.deepEqual(t.steps[1].challenges, []);
  assert.equal(t.steps[1].expressionValue, 7);
  assert.equal(t.steps[1].claim, 7);
  const result = verifyTranscript(spec, t);
  assert.equal(result.valid, true, result.valid ? '' : result.violation.message);
  assert.equal(result.finalClaim, 7);
  assert.deepEqual(result.challenges, []);

  // Negative constant is reduced into the field.
  const neg = constantSpec(-2, 13);
  assert.equal(computeClaim(neg), 11);
  const t2 = generateTranscript(neg);
  assert.equal(verifyTranscript(neg, t2).valid, true);
  assert.equal(t2.steps[1].expressionValue, 11);
});

test('boundary p=2: Boolean field protocol still closes with challenges 0 and 1', () => {
  const spec = p2Spec();
  // Values: 00->1, 01->0, 10->0, 11->0 over F2 => sum 1.
  assert.equal(computeClaim(spec), 1);
  const t = generateTranscript(spec, { challenges: [0, 1] });
  assertStepShape(t, 2);
  // g1(X) = X + 1 over F2: endpoints 1 and 0, sum 1.
  assert.deepEqual(t.steps[1].coefficients, [1, 1]);
  assert.deepEqual([t.steps[2].endpoint0, t.steps[2].endpoint1, t.steps[2].endpointSum], [1, 0, 1]);
  assert.equal(t.steps[4].claim, 1); // g1(0) = 1
  // g2(Y) = P(0,Y) = Y + 1.
  assert.deepEqual(t.steps[5].coefficients, [1, 1]);
  assert.equal(t.steps[8].claim, 0); // g2(1) = 0
  assert.equal(t.steps[9].expressionValue, 0); // P(0,1) = 0
  const result = verifyTranscript(spec, t);
  assert.equal(result.valid, true, result.valid ? '' : JSON.stringify(result.violation));
  assert.equal(result.finalClaim, 0);
});

test('boundary challenges at field edges 0 and p-1', () => {
  const spec = demoSpec(); // F101
  const t = generateTranscript(spec, { challenges: [0, 100] });
  const result = verifyTranscript(spec, t);
  assert.equal(result.valid, true, result.valid ? '' : JSON.stringify(result.violation));
  // r1 = 0: C1 = g1(0) = 7.
  assert.equal(t.steps[4].claim, 7);
  // g2(Y) = P(0,Y) = Y + 3 -> coeffs [3,1]; endpoints 3 and 4 sum to C1 = 7.
  assert.deepEqual(t.steps[5].coefficients, [3, 1]);
  assert.deepEqual([t.steps[6].endpoint0, t.steps[6].endpoint1, t.steps[6].endpointSum], [3, 4, 7]);
  // r2 = 100 = -1: C2 = 3 + 100 = 103 = 2 mod 101; anchor P(0,100) = 103 = 2.
  assert.equal(t.steps[8].claim, 2);
  assert.equal(t.steps[9].expressionValue, 2);
  assert.equal(result.finalClaim, 2);
});

test('boundary challenges p-1/p-1: corrected closure check', () => {
  const spec = demoSpec();
  const t = generateTranscript(spec, { challenges: [100, 100] });
  const result = verifyTranscript(spec, t);
  assert.equal(result.valid, true, result.valid ? '' : JSON.stringify(result.violation));
  // Round 1: g1(100) = 7 + 3*100 = 307 = 4 mod 101.
  assert.equal(t.steps[4].claim, 4);
  // Round 2 polynomial collapses to constant 2; endpoint sum 2+2 = 4 = C1.
  assert.deepEqual(t.steps[5].coefficients, [2]);
  assert.deepEqual([t.steps[6].endpoint0, t.steps[6].endpoint1, t.steps[6].endpointSum], [2, 2, 4]);
  // Final anchor P(100,100) = 10203 mod 101 = 2.
  assert.equal(t.steps[9].expressionValue, 2);
  assert.equal(result.finalClaim, 2);
});

test('seeded generation is deterministic and same-seed replay is byte-identical', () => {
  const spec = demoSpec();
  const a = generateTranscript(spec, { seed: 'replay-seed-42' });
  const b = generateTranscript(spec, { seed: 'replay-seed-42' });
  assert.deepEqual(a, b);
  assert.equal(verifyTranscript(spec, a).valid, true);

  // Default seed is also fixed, so bare generation is reproducible.
  const d1 = generateTranscript(spec);
  const d2 = generateTranscript(spec);
  assert.deepEqual(d1, d2);
  assert.equal(d1.challengePolicy.type, 'seeded');

  // Different seeds produce different ordered challenge vectors (p=101, n=2).
  const seeds = ['seed-alpha', 'seed-beta', 'seed-gamma'].map((seed) =>
    generateTranscript(spec, { seed }).steps.filter((s) => s.kind === 'challenge').map((s) => s.value),
  );
  assert.notDeepEqual(seeds[0], seeds[1]);
  assert.notDeepEqual(seeds[0], seeds[2]);
  for (const vec of seeds) for (const r of vec) assert.ok(r >= 0 && r < 101);

  // Random seed option yields a working transcript.
  const rnd = generateTranscript(spec, { seed: randomSeed() });
  assert.equal(verifyTranscript(spec, rnd).valid, true);
});

test('custom challenge source and fixed challenges are honored', () => {
  const spec = demoSpec();
  const calls = [];
  const t = generateTranscript(spec, {
    challengeSource: (i) => {
      calls.push(i);
      return [1, 2][i];
    },
  });
  assert.deepEqual(calls, [0, 1]);
  assert.deepEqual(t.steps.filter((s) => s.kind === 'challenge').map((s) => s.value), [1, 2]);
  assert.equal(t.challengePolicy.type, 'custom-source');
  assert.equal(verifyTranscript(spec, t).valid, true);

  assert.throws(() => generateTranscript(spec, { challenges: [1] }), /1 entries but spec has 2 variables/);
});

test('randomized synthetic specs: every honest transcript verifies and matches brute force', () => {
  const rand = rng(20261207);
  const primes = [2, 3, 5, 7, 11, 13, 17, 23, 29];
  for (let caseIndex = 0; caseIndex < 24; caseIndex += 1) {
    const p = primes[Math.floor(rand() * primes.length)];
    const n = 1 + Math.floor(rand() * 4); // 1..4 variables
    const variables = Array.from({ length: n }, (_, i) => `v${i}`);
    const expression = randomExpression(rand, variables, 3);
    const bounds = syntacticDegreeBounds(expression, variables);
    const spec = createSpec({ prime: p, variables, degreeBounds: bounds, expression });

    const expectedClaim = bruteForceClaim(spec);
    const challenges = variables.map(() => Math.floor(rand() * p));
    const t = generateTranscript(spec, { challenges });

    assert.equal(t.claim, expectedClaim, `case ${caseIndex}: claim mismatch`);
    assertStepShape(t, n);

    const result = verifyTranscript(spec, t);
    assert.equal(result.valid, true, `case ${caseIndex}: ${result.valid ? '' : result.violation.message}`);
    assert.equal(result.finalClaim, evalAnchor(spec, challenges), `case ${caseIndex}: final claim`);
    assert.deepEqual(result.challenges, challenges);

    // Serialized replay must agree.
    const json = serializeTranscript(t);
    const reparsed = parseTranscript(json);
    const again = verifyTranscript(spec, reparsed);
    assert.equal(again.valid, true, `case ${caseIndex} replay: ${again.valid ? '' : again.violation.message}`);

    // Re-verification is stable and does not depend on prior calls.
    assert.deepEqual(verifyTranscript(spec, clone(t)).challenges, challenges);
  }
});

function evalAnchor(spec, challenges) {
  // Small independent anchor evaluation for the property test.
  const env = {};
  spec.variables.forEach((v, i) => { env[v] = challenges[i]; });
  const walk = (node) => {
    if (node.kind === 'const') return ((node.value % spec.prime) + spec.prime) % spec.prime;
    if (node.kind === 'var') return env[node.name] % spec.prime;
    if (node.kind === 'add') return node.args.reduce((a, c) => (a + walk(c)) % spec.prime, 0);
    return node.args.reduce((a, c) => (a * walk(c)) % spec.prime, 1);
  };
  return walk(spec.expression);
}

test('wrong initial claim produces a verifiable rejected proof at the first round', () => {
  const spec = demoSpec();
  // The generator can emit a complete record for an overridden (false) claim;
  // the protocol check must reject it at the round-1 polynomial step.
  const t = generateTranscript(spec, { challenges: [10, 20], claim: 18 });
  assert.equal(t.steps[2].ok, false); // faithful record of the failed endpoint rule
  const result = verifyTranscript(spec, t);
  assert.equal(result.valid, false);
  assert.equal(result.violation.code, 'ENDPOINT_MISMATCH');
  assert.equal(result.violation.stepIndex, 1);
  assert.equal(result.violation.round, 1);
  assert.throws(
    () => assertValidTranscript(spec, t),
    (err) => err.name === 'TranscriptViolation' && err.code === 'ENDPOINT_MISMATCH' && err.stepIndex === 1,
  );
});
