import { Repository } from './repository.js';
import { aggregateFromValues, stateToSummary } from './summary.js';

export { Repository, DEFAULT_CHUNK_SIZE, ORIENTATIONS } from './repository.js';
export {
  TIE_RULE,
  normalizeInteger,
  normalizeIntegers,
  aggregateFromValues,
  concatStates,
  emptyState,
  singletonState,
  compareCandidates,
  stateToSummary,
  summaryToDTO,
  summaryFromDTO,
  bruteForceSummary,
} from './summary.js';
export {
  verifyQueryProof,
  createQueryProof,
  rootDigestForParts,
  PROOF_FORMAT,
  ROOT_FORMAT,
  CHUNK_PROFILE_FORMAT,
} from './proof.js';
export { sha256Canonical, canonicalJSON } from './canonical.js';

/** Summarize a standalone integer sequence using the public tie rule. */
export function summarize(values) {
  return stateToSummary(aggregateFromValues(values));
}

/** Create a repository with the default local configuration. */
export function createRepository(options = {}) {
  return new Repository(options);
}
