/**
 * Public entry point for the telemetry recurrence engine.
 * Re-exports the core API plus a few conventional aliases.
 */
export {
  ENGINE_VERSION,
  asBigInt,
  mod,
  gcdBig,
  modInverse,
  ArithmeticProgression,
  AP,
  composeAffine,
  affinePower,
  powerAffine,
  applyAffine,
  solveAffineCongruence,
  canonicalizeAPs,
  TelemetryEngine,
  createOperator,
} from './telemetry-engine.mjs';

export { default } from './telemetry-engine.mjs';

// Conventional aliases for callers that prefer other naming.
export { TelemetryEngine as SegmentRecurrenceEngine } from './telemetry-engine.mjs';
export { TelemetryEngine as RecurrenceEngine } from './telemetry-engine.mjs';
export { TelemetryEngine as ExecutionEngine } from './telemetry-engine.mjs';
export { TelemetryEngine as TelemetryOperator } from './telemetry-engine.mjs';
