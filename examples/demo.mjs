#!/usr/bin/env node
// Worked, fully offline demonstration of the sum-check library.
// Run: node examples/demo.mjs

import {
  E,
  createSpec,
  computeClaim,
  generateTranscript,
  verifyTranscript,
  serializeTranscript,
  parseTranscript,
  transcriptFingerprint,
  assertValidTranscript,
} from '../src/index.mjs';

const spec = createSpec({
  prime: 101,
  variables: ['x', 'y'],
  degreeBounds: [1, 1],
  expression: E.add(
    E.mul(E.var('x'), E.var('y')),
    E.var('x'),
    E.var('y'),
    E.const(3),
  ),
});

console.log('=== Agreed specification ===');
console.log('prime =', spec.prime, '| variables =', spec.variables.join(', '),
  '| degreeBounds =', spec.degreeBounds.join(', '));
console.log('specHash =', spec.specHash);

const referenceSum = computeClaim(spec);
console.log('\n=== Reference sum over all 4 Boolean inputs ===');
console.log('C* = Σ_{x,y∈{0,1}} (xy + x + y + 3) mod 101 =', referenceSum);

const transcript = generateTranscript(spec, { challenges: [10, 20] });

console.log('\n=== Ordered transcript steps ===');
for (const step of transcript.steps) {
  if (step.kind === 'polynomial') {
    console.log(`#${step.seq} round ${step.round} polynomial in ${step.variable}: coeffs (low→high) =`, step.coefficients);
  } else if (step.kind === 'endpoint-check') {
    console.log(`#${step.seq} endpoint check: g(0)=${step.endpoint0}, g(1)=${step.endpoint1}, sum=${step.endpointSum}, claim=${step.expectedClaim}, ok=${step.ok}`);
  } else if (step.kind === 'challenge') {
    console.log(`#${step.seq} challenge r${step.round} =`, step.value);
  } else if (step.kind === 'claim-update') {
    console.log(`#${step.seq} new claim C${step.round} =`, step.claim);
  } else if (step.kind === 'claim') {
    console.log(`#${step.seq} initial claim C0 =`, step.claim);
  } else if (step.kind === 'final-anchor') {
    console.log(`#${step.seq} final anchor: P(${step.challenges.join(',')}) =`, step.expressionValue,
      '| final claim =', step.claim, '| ok =', step.ok);
  }
}
console.log('transcript fingerprint =', transcriptFingerprint(transcript).slice(0, 24), '...');

// Replay through serialization (persistence) and the verifier.
const replayed = parseTranscript(serializeTranscript(transcript));
const result = verifyTranscript(spec, replayed);
console.log('\n=== Replay verification ===');
console.log('valid =', result.valid, '| finalClaim =', result.finalClaim,
  '| challenges =', result.challenges);
assertValidTranscript(spec, transcript);

// Negative fixture: tamper the round-1 polynomial coefficient.
const tampered = structuredClone(transcript);
tampered.steps[1].coefficients = [7, 4]; // breaks g(0)+g(1) == 17
const bad = verifyTranscript(spec, tampered);
console.log('\n=== Tampered transcript (coefficient [7,3] -> [7,4]) ===');
console.log('valid =', bad.valid);
console.log('first violation:', bad.violation.code,
  `at stepIndex=${bad.violation.stepIndex}`, `(round ${bad.violation.round})`);
console.log('message:', bad.violation.message);

// Negative fixture: remove the final anchor.
const missingAnchor = structuredClone(transcript);
missingAnchor.steps.pop();
const noAnchor = verifyTranscript(spec, missingAnchor);
console.log('\n=== Transcript with final anchor removed ===');
console.log('valid =', noAnchor.valid, '|', noAnchor.violation.code,
  `at stepIndex=${noAnchor.violation.stepIndex}`);
