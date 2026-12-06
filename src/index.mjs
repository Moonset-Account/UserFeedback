// Public API of the finite-field sum-check proof library.
//
// Typical flow:
//   import { E, createSpec, generateTranscript, verifyTranscript,
//            serializeTranscript, parseTranscript } from './src/index.mjs';
//
//   const spec = createSpec({
//     prime: 101,
//     variables: ['x', 'y'],
//     degreeBounds: [1, 1],
//     expression: E.add(E.mul(E.var('x'), E.var('y')), E.var('x'), E.var('y'), E.const(3)),
//   });
//   const transcript = generateTranscript(spec, { challenges: [10, 20] });
//   const result = verifyTranscript(spec, transcript); // { valid: true, ... }

export { E } from './expression.mjs';
export {
  createSpec,
  SpecError,
  TRANSCRIPT_FORMAT,
  TRANSCRIPT_VERSION,
  SPEC_FORMAT,
} from './spec.mjs';
export {
  computeClaim,
  computeRoundPolynomial,
  generateTranscript,
  ProverError,
} from './prover.mjs';
export {
  verifyTranscript,
  assertValidTranscript,
  TranscriptViolation,
  ERROR_CODES,
} from './verifier.mjs';
export {
  serializeTranscript,
  parseTranscript,
  canonicalStringify,
  canonicalize,
  hashCanonical,
  transcriptFingerprint,
  emptyTranscriptEnvelope,
} from './transcript.mjs';
export {
  createSeededChallengeSource,
  deriveChallenge,
  randomSeed,
  digestToField,
} from './challenges.mjs';
export {
  mod,
  isPrime,
  addMod,
  mulMod,
  evalPoly,
  normalizePoly,
  polyDegree,
  polyAdd,
  polyMul,
  polyEqual,
} from './field.mjs';
export { evalExpression, symbolicUnivariate, normalizeExpression, ExpressionError } from './expression.mjs';
