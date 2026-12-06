// Ordered-transcript verifier (the review side of the sum-check protocol).
//
// verifyTranscript(agreedSpec, transcript) replays the canonical ordered
// step log against the *agreed* spec (never the spec embedded in the record),
// recomputing every check:
//
//   1. envelope / format / spec fingerprint binding;
//   2. the initial claim step and its header copy;
//   3. for each round in agreed variable order:
//        - polynomial step: round number, variable name, canonical coeffs,
//          degree <= agreed per-variable bound;
//        - endpoint rule: g_i(0) + g_i(1) == current claim;
//        - the recorded endpoint-check event must match the recomputation;
//        - challenge step carries a valid F_p element;
//        - claim-update must equal g_i(challenge);
//   4. the final-anchor step: its challenge vector equals the recorded
//      challenges, and the original expression evaluated at that vector
//      equals the final claim;
//   5. no missing rounds / missing anchor / trailing steps.
//
// It returns a discriminated result:
//   { valid: true, ...verified data }
//   { valid: false, violation: TranscriptViolation }
// and `assertValidTranscript` throws the violation. Every violation carries
// `stepIndex` (index into transcript.steps; steps.length marks the expected
// insertion position for a missing trailing anchor) and `round` when known.

import { createSpec, TRANSCRIPT_FORMAT, TRANSCRIPT_VERSION } from './spec.mjs';
import { evalExpression } from './expression.mjs';
import { evalPoly, mod, normalizePoly, polyDegree } from './field.mjs';
import { parseTranscript } from './transcript.mjs';

export const ERROR_CODES = Object.freeze({
  MALFORMED_TRANSCRIPT: 'MALFORMED_TRANSCRIPT',
  BAD_FORMAT: 'BAD_FORMAT',
  SPEC_MISMATCH: 'SPEC_MISMATCH',
  MALFORMED_STEP: 'MALFORMED_STEP',
  SEQ_MISMATCH: 'SEQ_MISMATCH',
  UNEXPECTED_STEP: 'UNEXPECTED_STEP',
  CLAIM_MALFORMED: 'CLAIM_MALFORMED',
  CLAIM_HEADER_MISMATCH: 'CLAIM_HEADER_MISMATCH',
  ROUND_SKIPPED: 'ROUND_SKIPPED',
  ROUND_NUMBER_MISMATCH: 'ROUND_NUMBER_MISMATCH',
  VARIABLE_MISMATCH: 'VARIABLE_MISMATCH',
  POLYNOMIAL_MALFORMED: 'POLYNOMIAL_MALFORMED',
  DEGREE_EXCEEDED: 'DEGREE_EXCEEDED',
  ENDPOINT_MISMATCH: 'ENDPOINT_MISMATCH',
  CHECK_RECORD_MISMATCH: 'CHECK_RECORD_MISMATCH',
  CHALLENGE_MALFORMED: 'CHALLENGE_MALFORMED',
  CLAIM_UPDATE_MISMATCH: 'CLAIM_UPDATE_MISMATCH',
  MISSING_FINAL_ANCHOR: 'MISSING_FINAL_ANCHOR',
  ANCHOR_MALFORMED: 'ANCHOR_MALFORMED',
  ANCHOR_CHALLENGE_MISMATCH: 'ANCHOR_CHALLENGE_MISMATCH',
  FINAL_ANCHOR_MISMATCH: 'FINAL_ANCHOR_MISMATCH',
  ANCHOR_RECORD_MISMATCH: 'ANCHOR_RECORD_MISMATCH',
  EXTRA_STEPS: 'EXTRA_STEPS',
});

export class TranscriptViolation extends Error {
  constructor({ code, stepIndex = null, round = null, message, details = undefined }) {
    super(message ?? `transcript violation: ${code}`);
    this.name = 'TranscriptViolation';
    this.code = code;
    this.stepIndex = stepIndex;
    this.round = round;
    this.details = details;
  }
}

function reject(code, fields = {}) {
  return { valid: false, violation: new TranscriptViolation({ code, ...fields }) };
}

function isPlainStep(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

/** Read a field element from a JSON-safe integer; null when malformed. */
function readField(value, p) {
  if (typeof value !== 'number' || !Number.isSafeInteger(value)) return null;
  return mod(value, p);
}

/** Read and canonicalize a coefficient array; { ok:false } when malformed. */
function readCoefficients(raw, p) {
  if (!Array.isArray(raw) || raw.length === 0) return { ok: false };
  const mapped = [];
  for (const c of raw) {
    if (typeof c !== 'number' || !Number.isSafeInteger(c)) return { ok: false };
    mapped.push(c);
  }
  return { ok: true, value: normalizePoly(mapped, p) };
}

/**
 * Replay and verify a transcript against the agreed spec.
 * @param {object} specInput raw or normalized agreed specification
 * @param {object|string} transcript transcript object or serialized JSON
 * @returns {{valid:true, claim:number, finalClaim:number, challenges:number[], expressionValue:number, rounds:Array}}
 *          | {{valid:false, violation: TranscriptViolation}}
 */
export function verifyTranscript(specInput, transcriptInput) {
  const spec = createSpec(specInput);
  const p = spec.prime;
  const n = spec.variables.length;
  const bounds = spec.degreeBounds;

  let transcript = transcriptInput;
  if (typeof transcript === 'string') {
    try {
      transcript = parseTranscript(transcript);
    } catch {
      return reject(ERROR_CODES.MALFORMED_TRANSCRIPT, {
        stepIndex: null,
        message: 'transcript text is not valid JSON object',
      });
    }
  }

  if (!isPlainStep(transcript)) {
    return reject(ERROR_CODES.MALFORMED_TRANSCRIPT, {
      stepIndex: null,
      message: 'transcript must be a JSON object',
    });
  }
  if (transcript.format !== TRANSCRIPT_FORMAT || transcript.version !== TRANSCRIPT_VERSION) {
    return reject(ERROR_CODES.BAD_FORMAT, {
      stepIndex: null,
      message: `expected format ${TRANSCRIPT_FORMAT}@${TRANSCRIPT_VERSION}, got ${String(transcript.format)}@${String(transcript.version)}`,
      details: { format: transcript.format ?? null, version: transcript.version ?? null },
    });
  }

  // The verifier trusts the agreed spec, not the copy embedded in the record.
  const recordedHash = transcript.spec?.specHash ?? null;
  if (recordedHash !== spec.specHash) {
    return reject(ERROR_CODES.SPEC_MISMATCH, {
      stepIndex: null,
      message: 'transcript spec fingerprint does not match the agreed specification',
      details: { agreedSpecHash: spec.specHash, recordedSpecHash: recordedHash },
    });
  }

  const steps = transcript.steps;
  if (!Array.isArray(steps)) {
    return reject(ERROR_CODES.MALFORMED_TRANSCRIPT, {
      stepIndex: null,
      message: 'transcript.steps must be an array',
    });
  }
  if (steps.length === 0) {
    return reject(ERROR_CODES.MALFORMED_TRANSCRIPT, {
      stepIndex: 0,
      message: 'transcript.steps is empty; expected a claim step first',
    });
  }

  // ---- Step 0: initial claim -------------------------------------------------
  const claimStep = steps[0];
  if (!isPlainStep(claimStep)) {
    return reject(ERROR_CODES.MALFORMED_STEP, { stepIndex: 0, message: 'step 0 is not an object' });
  }
  if (claimStep.kind !== 'claim') {
    return reject(ERROR_CODES.UNEXPECTED_STEP, {
      stepIndex: 0,
      message: `step 0 must be kind "claim", found ${JSON.stringify(claimStep.kind)}`,
      details: { expected: 'claim', actual: claimStep.kind },
    });
  }
  if (claimStep.seq !== 0) {
    return reject(ERROR_CODES.SEQ_MISMATCH, {
      stepIndex: 0,
      message: `claim step seq must be 0, found ${String(claimStep.seq)}`,
      details: { expected: 0, actual: claimStep.seq },
    });
  }
  const initialClaim = readField(claimStep.claim, p);
  if (initialClaim === null) {
    return reject(ERROR_CODES.CLAIM_MALFORMED, {
      stepIndex: 0,
      message: 'claim step "claim" must be an integer field element',
      details: { actual: claimStep.claim },
    });
  }
  if (transcript.claim !== undefined) {
    const headerClaim = readField(transcript.claim, p);
    if (headerClaim === null || headerClaim !== initialClaim) {
      return reject(ERROR_CODES.CLAIM_HEADER_MISMATCH, {
        stepIndex: 0,
        message: 'top-level transcript.claim does not match the claim step value',
        details: { headerClaim: transcript.claim, claimStepClaim: claimStep.claim },
      });
    }
  }

  let currentClaim = initialClaim;
  const challenges = [];
  const verifiedRounds = [];
  let index = 1; // next unprocessed step index

  for (let round = 1; round <= n; round += 1) {
    const roundName = spec.variables[round - 1];

    // ---- polynomial (prover message) ---------------------------------------
    const polyIndex = index;
    if (polyIndex >= steps.length) {
      return reject(ERROR_CODES.ROUND_SKIPPED, {
        stepIndex: steps.length,
        round,
        message: `transcript ends before the round ${round} polynomial for variable ${roundName}`,
      });
    }
    const polyStep = steps[polyIndex];
    if (!isPlainStep(polyStep)) {
      return reject(ERROR_CODES.MALFORMED_STEP, { stepIndex: polyIndex, round });
    }
    if (polyStep.kind !== 'polynomial') {
      return reject(ERROR_CODES.ROUND_SKIPPED, {
        stepIndex: polyIndex,
        round,
        message: `expected the round ${round} polynomial step for ${roundName}, found kind ${JSON.stringify(polyStep.kind)}; a round was skipped or steps are interleaved out of order`,
        details: { expectedKind: 'polynomial', actualKind: polyStep.kind },
      });
    }
    if (polyStep.seq !== polyIndex) {
      return reject(ERROR_CODES.SEQ_MISMATCH, {
        stepIndex: polyIndex,
        round,
        message: `polynomial step seq ${String(polyStep.seq)} does not match its position ${polyIndex}`,
        details: { expectedSeq: polyIndex, actualSeq: polyStep.seq },
      });
    }
    if (!Number.isInteger(polyStep.round) || polyStep.round !== round) {
      const code = Number.isInteger(polyStep.round) && polyStep.round > round
        ? ERROR_CODES.ROUND_SKIPPED
        : ERROR_CODES.ROUND_NUMBER_MISMATCH;
      return reject(code, {
        stepIndex: polyIndex,
        round,
        message: `polynomial step is labelled round ${String(polyStep.round)} but the agreed order expects round ${round} (variable ${roundName})`,
        details: { expectedRound: round, actualRound: polyStep.round ?? null },
      });
    }
    if (polyStep.variable !== roundName) {
      return reject(ERROR_CODES.VARIABLE_MISMATCH, {
        stepIndex: polyIndex,
        round,
        message: `round ${round} polynomial targets variable ${JSON.stringify(polyStep.variable)} but agreed order position ${round} is ${JSON.stringify(roundName)}`,
        details: { expectedVariable: roundName, actualVariable: polyStep.variable ?? null },
      });
    }

    const parsedPoly = readCoefficients(polyStep.coefficients, p);
    if (!parsedPoly.ok) {
      return reject(ERROR_CODES.POLYNOMIAL_MALFORMED, {
        stepIndex: polyIndex,
        round,
        message: 'polynomial.coefficients must be a non-empty array of safe integers',
        details: { actual: polyStep.coefficients },
      });
    }
    const coefficients = parsedPoly.value;
    const degree = polyDegree(coefficients);
    const bound = bounds[round - 1];
    if (degree > bound) {
      return reject(ERROR_CODES.DEGREE_EXCEEDED, {
        stepIndex: polyIndex,
        round,
        message: `round ${round} polynomial degree ${degree} exceeds the agreed per-variable bound ${bound}`,
        details: { degree, bound, coefficients },
      });
    }

    // ---- endpoint rule: g(0) + g(1) == current claim ------------------------
    const endpoint0 = evalPoly(coefficients, 0, p);
    const endpoint1 = evalPoly(coefficients, 1, p);
    const endpointSum = mod(endpoint0 + endpoint1, p);
    if (endpointSum !== currentClaim) {
      return reject(ERROR_CODES.ENDPOINT_MISMATCH, {
        stepIndex: polyIndex,
        round,
        message: `round ${round} endpoint sum g_${round}(0)+g_${round}(1)=${endpointSum} does not equal current claim ${currentClaim} (mod ${p})`,
        details: { endpoint0, endpoint1, endpointSum, expectedClaim: currentClaim },
      });
    }

    // ---- recorded endpoint-check event must agree with recomputation --------
    const checkIndex = polyIndex + 1;
    const checkStep = steps[checkIndex];
    if (!isPlainStep(checkStep) || checkStep.kind !== 'endpoint-check') {
      return reject(ERROR_CODES.UNEXPECTED_STEP, {
        stepIndex: checkIndex,
        round,
        message: `expected an endpoint-check step immediately after the round ${round} polynomial`,
        details: { expectedKind: 'endpoint-check', actualKind: isPlainStep(checkStep) ? checkStep.kind : null },
      });
    }
    if (checkStep.seq !== checkIndex) {
      return reject(ERROR_CODES.SEQ_MISMATCH, { stepIndex: checkIndex, round, ...seqDetails(checkIndex, checkStep.seq) });
    }
    if (checkStep.round !== round) {
      return reject(ERROR_CODES.ROUND_NUMBER_MISMATCH, {
        stepIndex: checkIndex,
        round,
        message: `endpoint-check step is labelled round ${String(checkStep.round)}, expected ${round}`,
        details: { expectedRound: round, actualRound: checkStep.round ?? null },
      });
    }
    const recE0 = readField(checkStep.endpoint0, p);
    const recE1 = readField(checkStep.endpoint1, p);
    const recSum = readField(checkStep.endpointSum, p);
    const recExpected = readField(checkStep.expectedClaim, p);
    if (
      recE0 === null || recE1 === null || recSum === null || recExpected === null ||
      recE0 !== endpoint0 || recE1 !== endpoint1 || recSum !== endpointSum ||
      recExpected !== currentClaim || checkStep.ok !== true
    ) {
      return reject(ERROR_CODES.CHECK_RECORD_MISMATCH, {
        stepIndex: checkIndex,
        round,
        message: 'recorded endpoint-check does not match the verifier recomputation',
        details: {
          recorded: {
            endpoint0: checkStep.endpoint0,
            endpoint1: checkStep.endpoint1,
            endpointSum: checkStep.endpointSum,
            expectedClaim: checkStep.expectedClaim,
            ok: checkStep.ok,
          },
          recomputed: { endpoint0, endpoint1, endpointSum, expectedClaim: currentClaim, ok: true },
        },
      });
    }

    // ---- independent challenge --------------------------------------------
    const challengeIndex = checkIndex + 1;
    const challengeStep = steps[challengeIndex];
    if (!isPlainStep(challengeStep) || challengeStep.kind !== 'challenge') {
      return reject(ERROR_CODES.UNEXPECTED_STEP, {
        stepIndex: challengeIndex,
        round,
        message: `expected a challenge step after the round ${round} endpoint-check`,
        details: { expectedKind: 'challenge', actualKind: isPlainStep(challengeStep) ? challengeStep.kind : null },
      });
    }
    if (challengeStep.seq !== challengeIndex) {
      return reject(ERROR_CODES.SEQ_MISMATCH, { stepIndex: challengeIndex, round, ...seqDetails(challengeIndex, challengeStep.seq) });
    }
    if (challengeStep.round !== round) {
      return reject(ERROR_CODES.ROUND_NUMBER_MISMATCH, {
        stepIndex: challengeIndex,
        round,
        message: `challenge step is labelled round ${String(challengeStep.round)}, expected ${round}`,
        details: { expectedRound: round, actualRound: challengeStep.round ?? null },
      });
    }
    const challenge = readField(challengeStep.value, p);
    if (challenge === null) {
      return reject(ERROR_CODES.CHALLENGE_MALFORMED, {
        stepIndex: challengeIndex,
        round,
        message: `round ${round} challenge must be an integer field element`,
        details: { actual: challengeStep.value },
      });
    }
    challenges.push(challenge);

    // ---- new claim = g_i(challenge) ----------------------------------------
    const updateIndex = challengeIndex + 1;
    const updateStep = steps[updateIndex];
    if (!isPlainStep(updateStep) || updateStep.kind !== 'claim-update') {
      return reject(ERROR_CODES.UNEXPECTED_STEP, {
        stepIndex: updateIndex,
        round,
        message: `expected a claim-update step after the round ${round} challenge`,
        details: { expectedKind: 'claim-update', actualKind: isPlainStep(updateStep) ? updateStep.kind : null },
      });
    }
    if (updateStep.seq !== updateIndex) {
      return reject(ERROR_CODES.SEQ_MISMATCH, { stepIndex: updateIndex, round, ...seqDetails(updateIndex, updateStep.seq) });
    }
    if (updateStep.round !== round) {
      return reject(ERROR_CODES.ROUND_NUMBER_MISMATCH, {
        stepIndex: updateIndex,
        round,
        message: `claim-update step is labelled round ${String(updateStep.round)}, expected ${round}`,
        details: { expectedRound: round, actualRound: updateStep.round ?? null },
      });
    }
    const recordedClaim = readField(updateStep.claim, p);
    if (recordedClaim === null) {
      return reject(ERROR_CODES.CLAIM_MALFORMED, {
        stepIndex: updateIndex,
        round,
        message: 'claim-update "claim" must be an integer field element',
        details: { actual: updateStep.claim },
      });
    }
    const expectedClaimBefore = currentClaim;
    const nextClaim = evalPoly(coefficients, challenge, p);
    if (recordedClaim !== nextClaim) {
      return reject(ERROR_CODES.CLAIM_UPDATE_MISMATCH, {
        stepIndex: updateIndex,
        round,
        message: `round ${round} claim update ${recordedClaim} != g_${round}(${challenge})=${nextClaim}`,
        details: { challenge, expectedClaim: nextClaim, actualClaim: recordedClaim },
      });
    }
    currentClaim = nextClaim;
    verifiedRounds.push({
      round,
      variable: roundName,
      degreeBound: bound,
      polynomial: coefficients,
      degree,
      endpoint: { endpoint0, endpoint1, endpointSum, expectedClaim: expectedClaimBefore },
      challenge,
      claimBefore: expectedClaimBefore,
      claimAfter: currentClaim,
    });

    index = updateIndex + 1;
  }

  // ---- final anchor: direct substitution into the original expression -------
  const anchorIndex = index;
  if (anchorIndex >= steps.length) {
    return reject(ERROR_CODES.MISSING_FINAL_ANCHOR, {
      stepIndex: steps.length,
      round: n,
      message: `transcript completed ${n} round(s) but is missing the final-anchor step at position ${steps.length}`,
    });
  }
  const anchorStep = steps[anchorIndex];
  if (!isPlainStep(anchorStep) || anchorStep.kind !== 'final-anchor') {
    return reject(ERROR_CODES.ANCHOR_MALFORMED, {
      stepIndex: anchorIndex,
      round: n,
      message: `expected the final-anchor step at position ${anchorIndex}, found ${isPlainStep(anchorStep) ? JSON.stringify(anchorStep.kind) : typeof anchorStep}`,
      details: { expectedKind: 'final-anchor', actualKind: isPlainStep(anchorStep) ? anchorStep.kind : null },
    });
  }
  if (anchorStep.seq !== anchorIndex) {
    return reject(ERROR_CODES.SEQ_MISMATCH, { stepIndex: anchorIndex, round: n, ...seqDetails(anchorIndex, anchorStep.seq) });
  }
  if (!Number.isInteger(anchorStep.round) || anchorStep.round !== n) {
    return reject(ERROR_CODES.ANCHOR_MALFORMED, {
      stepIndex: anchorIndex,
      round: n,
      message: `final-anchor round label must be ${n} (number of variables/rounds)`,
      details: { expectedRound: n, actualRound: anchorStep.round ?? null },
    });
  }
  if (!Array.isArray(anchorStep.challenges) || anchorStep.challenges.length !== n) {
    return reject(ERROR_CODES.ANCHOR_MALFORMED, {
      stepIndex: anchorIndex,
      round: n,
      message: `final-anchor.challenges must be an array of length ${n}`,
      details: { actual: anchorStep.challenges },
    });
  }
  for (let j = 0; j < n; j += 1) {
    const anchorChallenge = readField(anchorStep.challenges[j], p);
    if (anchorChallenge === null || anchorChallenge !== challenges[j]) {
      return reject(ERROR_CODES.ANCHOR_CHALLENGE_MISMATCH, {
        stepIndex: anchorIndex,
        round: n,
        message: `anchor challenge at index ${j} does not match the recorded round-${j + 1} challenge`,
        details: { index: j, expectedChallenge: challenges[j], actualChallenge: anchorStep.challenges[j] },
      });
    }
  }

  const finalEnv = {};
  spec.variables.forEach((name, j) => {
    finalEnv[name] = challenges[j];
  });
  let expressionValue;
  try {
    expressionValue = evalExpression(spec.expression, finalEnv, p);
  } catch (err) {
    return reject(ERROR_CODES.ANCHOR_MALFORMED, {
      stepIndex: anchorIndex,
      round: n,
      message: `failed to evaluate the agreed expression at the challenge vector: ${err.message}`,
    });
  }

  const anchorExpressionValue = readField(anchorStep.expressionValue, p);
  if (anchorExpressionValue === null || anchorExpressionValue !== expressionValue) {
    return reject(ERROR_CODES.FINAL_ANCHOR_MISMATCH, {
      stepIndex: anchorIndex,
      round: n,
      message: `final anchor expression value ${String(anchorStep.expressionValue)} != P(${challenges.join(', ')})=${expressionValue} (mod ${p})`,
      details: { challenges: [...challenges], expectedExpressionValue: expressionValue, actualExpressionValue: anchorStep.expressionValue },
    });
  }
  const anchorClaim = readField(anchorStep.claim, p);
  if (anchorClaim === null || anchorClaim !== currentClaim) {
    return reject(ERROR_CODES.FINAL_ANCHOR_MISMATCH, {
      stepIndex: anchorIndex,
      round: n,
      message: `final anchor claim ${String(anchorStep.claim)} != last round claim ${currentClaim}`,
      details: { expectedClaim: currentClaim, actualClaim: anchorStep.claim },
    });
  }
  if (anchorStep.ok !== true) {
    return reject(ERROR_CODES.ANCHOR_RECORD_MISMATCH, {
      stepIndex: anchorIndex,
      round: n,
      message: 'final-anchor.ok must be true once all anchor values recompute correctly',
    });
  }

  if (anchorIndex + 1 < steps.length) {
    return reject(ERROR_CODES.EXTRA_STEPS, {
      stepIndex: anchorIndex + 1,
      round: n,
      message: `found ${steps.length - anchorIndex - 1} step(s) after the final anchor; the ordered transcript must end at the anchor`,
      details: { trailingCount: steps.length - anchorIndex - 1 },
    });
  }

  return {
    valid: true,
    format: TRANSCRIPT_FORMAT,
    version: TRANSCRIPT_VERSION,
    prime: p,
    variables: [...spec.variables],
    claim: initialClaim,
    finalClaim: currentClaim,
    challenges: [...challenges],
    expressionValue,
    rounds: verifiedRounds,
  };
}

function seqDetails(expectedSeq, actualSeq) {
  return { details: { expectedSeq, actualSeq } };
}

/** Verify and throw TranscriptViolation on the first irregular step. */
export function assertValidTranscript(specInput, transcriptInput) {
  const result = verifyTranscript(specInput, transcriptInput);
  if (!result.valid) {
    throw result.violation;
  }
  return result;
}
