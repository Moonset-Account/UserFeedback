// Public API of migration-replay.
//
// Main entry:
//   import { createMigrationReplay } from 'migration-replay';
//   const session = createMigrationReplay({ interval, operations, received });
//   const result = session.read(7);
//
// The fine-grained pure helpers are also exported for direct use.

export { MigrationReplay, createMigrationReplay } from './migration.js';

export {
  replayOperations,
  normalizeOperation,
  ReplayView,
} from './replay.js';

export {
  compareKeysDefault,
  compareVersionsDefault,
  maxByCompare,
  minByCompare,
} from './compare.js';

export {
  keyInHalfOpenRange,
  intersectHalfOpenRanges,
  buildTopology,
  routeKeyToSide,
  isCrossBoundaryDelete,
  splitDeleteRange,
  splitDeleteOperation,
} from './keys.js';

export {
  parseVersionRange,
  normalizeLogRanges,
  normalizeCoverageMap,
  missingIntervals,
  contiguousPrefixEnd,
  assessReadiness,
  evaluateTarget,
} from './coverage.js';
