import { test } from 'node:test';
import assert from 'node:assert/strict';

import { generateTranscript, verifyTranscript, ERROR_CODES } from '../src/index.mjs';
import { demoSpec, otherSessionSpec, clone } from './fixtures.mjs';

// The canonical two-round fixture has indices:
// 0 claim | 1 poly1 | 2 check1 | 3 challenge1 | 4 update1
//         | 5 poly2 | 6 check2 | 7 challenge2 | 8 update2 | 9 anchor

function verifySteps(spec, steps, extra = {}) {
  const transcript = {
    format: 'finite-field-sumcheck-transcript',
    version: 1,
    spec,
    claim: steps[0]?.claim ?? null,
    challengePolicy: null,
    steps,
    ...extra,
  };
  return verifyTranscript(spec, transcript);
}

test('interleaving: challenge swapped before its endpoint-check is caught at index 2', () => {
  const spec = demoSpec();
  const t = generateTranscript(spec, { challenges: [10, 20] });
  const s = t.steps;
  // Swap the endpoint-check (2) and challenge (3) of round 1.
  const reordered = [s[0], s[1], s[3], s[2], s[4], s[5], s[6], s[7], s[8], s[9]];
  const r = verifySteps(spec, reordered);
  assert.equal(r.valid, false);
  assert.equal(r.violation.code, ERROR_CODES.UNEXPECTED_STEP);
  assert.equal(r.violation.stepIndex, 2);
  assert.equal(r.violation.details.expectedKind, 'endpoint-check');
  assert.equal(r.violation.details.actualKind, 'challenge');
});

test('interleaving: challenge moved ahead of the round polynomial is a skipped round at index 1', () => {
  const spec = demoSpec();
  const t = generateTranscript(spec, { challenges: [10, 20] });
  const s = t.steps;
  // Round-1 challenge occupies the polynomial position.
  const reordered = [s[0], s[3], s[1], s[2], s[4], s[5], s[6], s[7], s[8], s[9]];
  const r = verifySteps(spec, reordered);
  assert.equal(r.valid, false);
  assert.equal(r.violation.code, ERROR_CODES.ROUND_SKIPPED);
  assert.equal(r.violation.stepIndex, 1);
});

test('interleaving: claim-update before challenge is caught at index 3', () => {
  const spec = demoSpec();
  const t = generateTranscript(spec, { challenges: [10, 20] });
  const s = t.steps;
  // Swap challenge (3) and claim-update (4).
  const reordered = [s[0], s[1], s[2], s[4], s[3], s[5], s[6], s[7], s[8], s[9]];
  const r = verifySteps(spec, reordered);
  assert.equal(r.valid, false);
  assert.equal(r.violation.code, ERROR_CODES.UNEXPECTED_STEP);
  assert.equal(r.violation.stepIndex, 3);
  assert.equal(r.violation.details.expectedKind, 'challenge');
  assert.equal(r.violation.details.actualKind, 'claim-update');
});

test('interleaving: round-2 block inserted before round-1 check completes is caught early', () => {
  const spec = demoSpec();
  const t = generateTranscript(spec, { challenges: [10, 20] });
  const s = t.steps;
  // Insert round-2 polynomial right after round-1 polynomial, before check1.
  const interleaved = [s[0], s[1], s[5], s[2], s[3], s[4], s[6], s[7], s[8], s[9]];
  const r = verifySteps(spec, interleaved);
  assert.equal(r.valid, false);
  // Position 2 expects endpoint-check for round 1 but finds round-2 polynomial.
  assert.equal(r.violation.code, ERROR_CODES.UNEXPECTED_STEP);
  assert.equal(r.violation.stepIndex, 2);
});

test('cross-session interleaving: foreign session polynomial at round position rejected by variable order', () => {
  const specA = demoSpec(); // F101, variables x,y
  const specB = otherSessionSpec(); // F7, variables a,b
  const ta = generateTranscript(specA, { challenges: [10, 20] });
  const tb = generateTranscript(specB, { challenges: [2, 3] });

  // Foreign round-1 polynomial occupies A's round-1 polynomial slot.
  const merged = [ta.steps[0], tb.steps[1], ...ta.steps.slice(2)];
  const r = verifySteps(specA, merged);
  assert.equal(r.valid, false);
  assert.equal(r.violation.code, ERROR_CODES.VARIABLE_MISMATCH);
  assert.equal(r.violation.stepIndex, 1);
  assert.equal(r.violation.details.expectedVariable, 'x');
  assert.equal(r.violation.details.actualVariable, 'a');

  // Foreign polynomial inserted after A's valid round-1 polynomial: the
  // endpoint-check slot is occupied -> first irregular step at index 2.
  const merged2 = [ta.steps[0], ta.steps[1], tb.steps[1], ...ta.steps.slice(2)];
  const r2 = verifySteps(specA, merged2);
  assert.equal(r2.valid, false);
  assert.equal(r2.violation.stepIndex, 2);
});

test('interleaving of two complete ordered traces cannot be replayed as one', () => {
  const specA = demoSpec();
  const specB = otherSessionSpec();
  const ta = generateTranscript(specA, { challenges: [10, 20] });
  const tb = generateTranscript(specB, { challenges: [2, 3] });

  // Alternate blocks at the event level: claim A, poly A1, poly B1, ...
  const mixed = [
    ta.steps[0],
    ta.steps[1],
    tb.steps[1],
    ta.steps[2],
    ta.steps[3],
    ta.steps[4],
    ta.steps[5],
    ta.steps[6],
    ta.steps[7],
    ta.steps[8],
    ta.steps[9],
  ];
  const r = verifySteps(specA, mixed);
  assert.equal(r.valid, false);
  assert.equal(r.violation.stepIndex, 2);
  assert.equal(r.violation.code, ERROR_CODES.UNEXPECTED_STEP);

  // The two original traces still verify independently.
  assert.equal(verifyTranscript(specA, clone(ta)).valid, true);
  assert.equal(verifyTranscript(specB, clone(tb)).valid, true);
});

test('out-of-order seq labels alone are detected even when kinds are in the right order', () => {
  const spec = demoSpec();
  const t = generateTranscript(spec, { challenges: [10, 20] });
  // Keep kinds/positions but scramble every seq label.
  t.steps.forEach((s, i) => { s.seq = (i + 1) % t.steps.length; });
  const r = verifyTranscript(spec, t);
  assert.equal(r.valid, false);
  // Step 0 claim expects seq 0 but carries 1.
  assert.equal(r.violation.code, ERROR_CODES.SEQ_MISMATCH);
  assert.equal(r.violation.stepIndex, 0);
});

test('replaying a valid interleaved-free transcript through string and object paths agrees', () => {
  const spec = demoSpec();
  const t = generateTranscript(spec, { seed: 'interleave-replay' });
  const asString = JSON.stringify(t);
  const r1 = verifyTranscript(spec, t);
  const r2 = verifyTranscript(spec, asString);
  assert.equal(r1.valid, true);
  assert.equal(r2.valid, true);
  assert.deepEqual(r1.challenges, r2.challenges);
  assert.equal(r1.finalClaim, r2.finalClaim);
});
