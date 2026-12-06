// Public API for the duty-shift tap-rhythm registration service.
//
// The registration judgement interface `judgeConflict` returns only
// `{ conflict, templateIds }`.  `findConflictWitness` is a diagnostics /
// verification helper used by the test suite; production registration flows
// go through `RhythmRegistry`, which never exposes rhythm data on receipts
// or logs.

export { RhythmRegistry, RegistrationError, createJsonLineLogger, TemplateValidationError } from './src/registry.js';
export {
  judgeConflict,
  templatesConflict,
  templatesConflictNorm,
  findConflictWitness,
} from './src/conflict.js';
export {
  normalizeTemplate,
  judgeObservation,
  acceptsObservation,
  mergeCandidates,
  commonRatio,
  scaleDomain,
  rhythmDigest,
  TemplateValidationError as TemplateValidationErrorModule,
} from './src/template.js';
export { parseRate, rat, ratCmp, ratToString } from './src/rational.js';
