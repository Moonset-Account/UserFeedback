import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  createSpec,
  generateTranscript,
  verifyTranscript,
  assertValidTranscript,
  TranscriptViolation,
  ERROR_CODES,
  serializeTranscript,
  transcriptFingerprint,
} from '../src/index.mjs';
import { E } from '../src/index.mjs';
import { demoSpec, clone, otherSessionSpec } from './fixtures.mjs';

// Canonical two-round fixture with fixed challenges [10, 20].
// Step indices:
//   0 claim
//   1 polynomial r1 (x)          2 endpoint-check r1
//   3 challenge r1=10            4 claim-update r1=37
//   5 polynomial r2 (y)          6 endpoint-check r2
//   7 challenge r2=20            8 claim-update r2=31
//   9 final-anchor
function base() {
  return generateTranscript(demoSpec(), { challenges: [10, 20] });
}

function expectRejection(t, spec, code, stepIndex, round = undefined) {
  const result = verifyTranscript(spec, t);
  assert.equal(result.valid, false, `expected rejection ${code} but transcript verified`);
  const v = result.violation;
  assert.ok(v instanceof TranscriptViolation, 'violation should be a TranscriptViolation');
  assert.equal(v.code, code, `code mismatch: got ${v.code} (${v.message})`);
  assert.equal(v.stepIndex, stepIndex, `stepIndex mismatch for ${code}: got ${v.stepIndex}, expected ${stepIndex}; message: ${v.message}`);
  if (round !== undefined) assert.equal(v.round, round);
  assert.throws(() => assertValidTranscript(spec, t), (err) => err instanceof TranscriptViolation && err.code === code);
  return v;
}

test('valid fixture verifies and serializes', () => {
  const spec = demoSpec();
  const t = base();
  assert.equal(verifyTranscript(spec, t).valid, true);
  assert.equal(verifyTranscript(spec, serializeTranscript(t)).valid, true);
});

test('header claim tamper is located at the claim step (index 0)', () => {
  const spec = demoSpec();
  const t = base();
  t.claim = 999; // top-level only; step 0 still says 17
  expectRejection(t, spec, ERROR_CODES.CLAIM_HEADER_MISMATCH, 0);
});

test('tampered initial claim step fails at the first polynomial step (index 1)', () => {
  const spec = demoSpec();
  const t = base();
  t.claim = 18;
  t.steps[0].claim = 18;
  const v = expectRejection(t, spec, ERROR_CODES.ENDPOINT_MISMATCH, 1, 1);
  assert.equal(v.details.expectedClaim, 18);
  assert.equal(v.details.endpointSum, 17);
});

test('degree above the agreed bound is rejected at the polynomial step', () => {
  const spec = demoSpec(); // bounds [1,1]
  const t = base();
  t.steps[1].coefficients = [7, 3, 0, 5]; // formal degree 3 in x > 1
  expectRejection(t, spec, ERROR_CODES.DEGREE_EXCEEDED, 1, 1);

  const t2 = base();
  t2.steps[5].coefficients = [13, 11, 9]; // degree 2 in y > 1
  expectRejection(t2, spec, ERROR_CODES.DEGREE_EXCEEDED, 5, 2);
});

test('malformed polynomial coefficients are rejected at the polynomial step', () => {
  const spec = demoSpec();
  for (const bad of [[1, 'x'], { 0: 1 }, [1.5], [], 'nope', null]) {
    const t = base();
    t.steps[1].coefficients = bad;
    expectRejection(t, spec, ERROR_CODES.POLYNOMIAL_MALFORMED, 1, 1);
  }
});

test('endpoint arithmetic mismatch (degree still within bound) at index 1', () => {
  const spec = demoSpec();
  const t = base();
  t.steps[1].coefficients = [7, 4]; // degree 1 OK; g(0)+g(1)=18 != 17
  expectRejection(t, spec, ERROR_CODES.ENDPOINT_MISMATCH, 1, 1);
});

test('a lying recorded endpoint-check is located at the check step (index 2)', () => {
  const spec = demoSpec();
  const t = base();
  t.steps[2].ok = false;
  expectRejection(t, spec, ERROR_CODES.CHECK_RECORD_MISMATCH, 2, 1);

  const t2 = base();
  t2.steps[2].endpointSum = 99;
  expectRejection(t2, spec, ERROR_CODES.CHECK_RECORD_MISMATCH, 2, 1);
});

test('malformed challenge is located at the challenge step (index 3)', () => {
  const spec = demoSpec();
  const t = base();
  t.steps[3].value = 'r';
  expectRejection(t, spec, ERROR_CODES.CHALLENGE_MALFORMED, 3, 1);
});

test('tampered challenge breaks the claim update at index 4', () => {
  const spec = demoSpec();
  const t = base();
  t.steps[3].value = 99; // was 10; update still records g1(10)=37
  const v = expectRejection(t, spec, ERROR_CODES.CLAIM_UPDATE_MISMATCH, 4, 1);
  assert.equal(v.details.challenge, 99);
  assert.equal(v.details.expectedClaim, 1); // g1(99) = 1 mod 101
  assert.equal(v.details.actualClaim, 37);
});

test('tampered claim-update value is located at the update step (index 4)', () => {
  const spec = demoSpec();
  const t = base();
  t.steps[4].claim = 38;
  expectRejection(t, spec, ERROR_CODES.CLAIM_UPDATE_MISMATCH, 4, 1);
});

test('skipping an entire round block is reported at the displaced anchor position (index 5)', () => {
  const spec = demoSpec();
  const t = base();
  t.steps = t.steps.filter((_, i) => ![5, 6, 7, 8].includes(i));
  // New array: indices 0..4 are round 1; the old anchor now sits at index 5
  // where the round-2 polynomial was expected.
  assert.equal(t.steps.length, 6);
  expectRejection(t, spec, ERROR_CODES.ROUND_SKIPPED, 5, 2);
});

test('round number gap (1 -> 3) is a skipped round at the polynomial step', () => {
  const spec = demoSpec();
  const t = base();
  t.steps[5].round = 3;
  expectRejection(t, spec, ERROR_CODES.ROUND_SKIPPED, 5, 2);
});

test('duplicate / backwards round label is a round-number mismatch', () => {
  const spec = demoSpec();
  const t = base();
  t.steps[5].round = 1;
  expectRejection(t, spec, ERROR_CODES.ROUND_NUMBER_MISMATCH, 5, 2);
});

test('wrong variable at an agreed round position is a variable mismatch', () => {
  const spec = demoSpec();
  const t = base();
  t.steps[1].variable = 'z';
  expectRejection(t, spec, ERROR_CODES.VARIABLE_MISMATCH, 1, 1);
});

test('missing final anchor is reported at steps.length', () => {
  const spec = demoSpec();
  const t = base();
  t.steps.pop(); // remove anchor at index 9 -> length 9
  expectRejection(t, spec, ERROR_CODES.MISSING_FINAL_ANCHOR, 9, 2);

  // Zero-variable transcript: claim + anchor; removing the anchor leaves one step.
  const zero = generateTranscript(createSpec({
    prime: 13,
    variables: [],
    degreeBounds: [],
    expression: E.const(7),
  }));
  zero.steps.pop();
  expectRejection(zero, createSpec({
    prime: 13,
    variables: [],
    degreeBounds: [],
    expression: E.const(7),
  }), ERROR_CODES.MISSING_FINAL_ANCHOR, 1, 0);
});

test('wrong kind at the anchor position is an anchor malformed step', () => {
  const spec = demoSpec();
  const t = base();
  t.steps[9] = { kind: 'challenge', seq: 9, round: 2, value: 5 };
  expectRejection(t, spec, ERROR_CODES.ANCHOR_MALFORMED, 9, 2);
});

test('anchor challenge vector divergence is located at the anchor (index 9)', () => {
  const spec = demoSpec();
  const t = base();
  t.steps[9].challenges[1] = 99;
  const v = expectRejection(t, spec, ERROR_CODES.ANCHOR_CHALLENGE_MISMATCH, 9, 2);
  assert.equal(v.details.index, 1);
  assert.equal(v.details.expectedChallenge, 20);
  assert.equal(v.details.actualChallenge, 99);
});

test('anchor direct expression value mismatch is a final anchor mismatch', () => {
  const spec = demoSpec();
  const t = base();
  t.steps[9].expressionValue = 0;
  const v = expectRejection(t, spec, ERROR_CODES.FINAL_ANCHOR_MISMATCH, 9, 2);
  assert.equal(v.details.expectedExpressionValue, 31);
});

test('anchor final claim mismatch is a final anchor mismatch', () => {
  const spec = demoSpec();
  const t = base();
  t.steps[9].claim = 0;
  expectRejection(t, spec, ERROR_CODES.FINAL_ANCHOR_MISMATCH, 9, 2);
});

test('anchor ok flag false with correct values is a record mismatch', () => {
  const spec = demoSpec();
  const t = base();
  t.steps[9].ok = false;
  expectRejection(t, spec, ERROR_CODES.ANCHOR_RECORD_MISMATCH, 9, 2);
});

test('trailing steps after the anchor are rejected at the first trailing index', () => {
  const spec = demoSpec();
  const t = base();
  t.steps.push({ kind: 'claim', seq: 10, claim: 17 });
  expectRejection(t, spec, ERROR_CODES.EXTRA_STEPS, 10, 2);
});

test('unknown step kind in the stream is located at its index', () => {
  const spec = demoSpec();
  const t = base();
  t.steps[2] = { kind: 'audit-note', seq: 2 };
  expectRejection(t, spec, ERROR_CODES.UNEXPECTED_STEP, 2, 1);
});

test('seq field not matching array position is a sequence mismatch', () => {
  const spec = demoSpec();
  const t = base();
  t.steps[3].seq = 99;
  expectRejection(t, spec, ERROR_CODES.SEQ_MISMATCH, 3, 1);
});

test('spec disagreement (prime / variable order / expression) is SPEC_MISMATCH before steps', () => {
  const agreed = demoSpec();

  const otherPrime = createSpec({
    prime: 103,
    variables: ['x', 'y'],
    degreeBounds: [1, 1],
    expression: agreed.expression,
  });
  expectRejection(base(), otherPrime, ERROR_CODES.SPEC_MISMATCH, null);

  const reordered = createSpec({
    prime: 101,
    variables: ['y', 'x'],
    degreeBounds: [1, 1],
    expression: agreed.expression,
  });
  expectRejection(base(), reordered, ERROR_CODES.SPEC_MISMATCH, null);

  const changedExpr = createSpec({
    prime: 101,
    variables: ['x', 'y'],
    degreeBounds: [1, 1],
    expression: E.add(E.mul(E.var('x'), E.var('y')), E.const(4)),
  });
  expectRejection(base(), changedExpr, ERROR_CODES.SPEC_MISMATCH, null);

  // A transcript produced under a different session spec is rejected.
  const foreign = generateTranscript(otherSessionSpec(), { challenges: [2, 3] });
  expectRejection(foreign, agreed, ERROR_CODES.SPEC_MISMATCH, null);
});

test('envelope and parsing failures are reported without a step index', () => {
  const spec = demoSpec();
  assert.equal(verifyTranscript(spec, '{not json').valid, false);
  assert.equal(verifyTranscript(spec, '{not json}').violation.code, ERROR_CODES.MALFORMED_TRANSCRIPT);
  assert.equal(verifyTranscript(spec, null).violation.code, ERROR_CODES.MALFORMED_TRANSCRIPT);
  assert.equal(verifyTranscript(spec, []).violation.code, ERROR_CODES.MALFORMED_TRANSCRIPT);

  const wrongFormat = base();
  wrongFormat.format = 'something-else';
  assert.equal(verifyTranscript(spec, wrongFormat).violation.code, ERROR_CODES.BAD_FORMAT);

  const wrongVersion = base();
  wrongVersion.version = 99;
  assert.equal(verifyTranscript(spec, wrongVersion).violation.code, ERROR_CODES.BAD_FORMAT);

  const noSteps = { ...base(), steps: [] };
  const r = verifyTranscript(spec, noSteps);
  assert.equal(r.valid, false);
  assert.equal(r.violation.code, ERROR_CODES.MALFORMED_TRANSCRIPT);
  assert.equal(r.violation.stepIndex, 0);
});

test('first irregular step wins when several defects are present', () => {
  const spec = demoSpec();

  // Defect at index 1 (degree) plus missing anchor -> index 1 reported.
  const t1 = base();
  t1.steps[1].coefficients = [9, 9, 9];
  t1.steps.pop();
  expectRejection(t1, spec, ERROR_CODES.DEGREE_EXCEEDED, 1, 1);

  // Valid polynomial, lying check at index 2, and removed anchor -> index 2.
  const t2 = base();
  t2.steps[2].ok = false;
  t2.steps.pop();
  expectRejection(t2, spec, ERROR_CODES.CHECK_RECORD_MISMATCH, 2, 1);

  // Two independent tamperings in round 2 -> earliest round-2 defect index 5.
  const t3 = base();
  t3.steps[5].coefficients = [1]; // endpoint changes too, but degree is fine...
  // [1] is constant degree 0 <= 1; endpoint sum 2 != 37 -> ENDPOINT at 5.
  expectRejection(t3, spec, ERROR_CODES.ENDPOINT_MISMATCH, 5, 2);
});

test('verification is non-mutating and repeatable', () => {
  const spec = demoSpec();
  const t = clone(base());
  const snapshot = JSON.stringify(t);
  const r1 = verifyTranscript(spec, t);
  const r2 = verifyTranscript(spec, t);
  assert.equal(r1.valid, true);
  assert.equal(r2.valid, true);
  assert.equal(JSON.stringify(t), snapshot);
  assert.deepEqual(r1.challenges, r2.challenges);
  assert.deepEqual(r1.rounds.map((r) => r.claimAfter), [37, 31]);
});

test('transcript fingerprint is stable across clones and sensitive to any step change', () => {
  const t = base();
  const fp1 = transcriptFingerprint(t);
  const fp2 = transcriptFingerprint(clone(t));
  assert.equal(fp1, fp2);
  assert.match(fp1, /^[0-9a-f]{64}$/);

  const tampered = clone(t);
  tampered.steps[3].value = 99;
  assert.notEqual(transcriptFingerprint(tampered), fp1);

  const reordered = clone(t);
  [reordered.steps[2], reordered.steps[3]] = [reordered.steps[3], reordered.steps[2]];
  assert.notEqual(transcriptFingerprint(reordered), fp1);

  // Serialization -> parse preserves the fingerprint.
  assert.equal(transcriptFingerprint(JSON.parse(serializeTranscript(t))), fp1);
});
