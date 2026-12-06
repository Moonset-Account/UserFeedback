// Public API of the stand-in typesetting library.
//
// Main entry:
//   import { planSubstitution, verifyPlanCredentials } from 'standin-typesetter';
//
// See README.md for the full request/result contract and worked examples.

export {
  METRIC_SCHEMA_VERSION,
  canonNumber,
  codePoints,
  stableStringify,
  normalizeMetrics,
  charAdvance,
  measureText,
  metricsFingerprint,
} from './metrics.js';

export {
  normalizeBody,
  composeLine,
  measureIndices,
  layoutLines,
  lineEndIndices,
} from './layout.js';

export {
  buildLineReceipt,
  verifyLineReceipt,
  buildManifest,
} from './credentials.js';

export {
  PLAN_VERSION,
  NoFeasiblePlanError,
  normalizeTargets,
  normalizeNames,
  normalizeCandidates,
  enumerateAssignments,
  planSubstitution,
  requireFeasiblePlan,
  verifyPlanCredentials,
} from './solve.js';
