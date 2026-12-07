// Public API for the adaptive binary-prefix enumeration planner.
//
// Quick start:
//
//   import { planEnumeration } from './src/index.js';
//   const plan = planEnumeration({
//     addresses: ['000', '001', '010', '100'],
//     minDevices: 1,
//     maxDevices: 2,
//   });
//   console.log(plan.optimalWorstCost);
//   console.log(plan.slowest.rounds);

export {
  PLANNER_API_VERSION,
  solveEnumeration,
  planEnumeration,
} from './planner.js';

export {
  PlannerError,
  MAX_ADDRESSES,
  normalizeAddresses,
  normalizeBounds,
  buildPrefixContext,
  observationForMask,
  filterBeliefByObservation,
  enumerateLegalMasks,
  maskToAddresses,
  popcount32,
} from './prefix.js';

export {
  createTrieDistanceCost,
  createSuffixResendCost,
  createFlatRoundCost,
  normalizeCost,
  sharedBitCount,
  trieDistance,
  describeCostModel,
} from './cost.js';

export {
  walkInstance,
  evaluateTreeOnMasks,
  verifySolved,
  classifyTermination,
  publicTrace,
} from './simulate.js';

export {
  buildSequentialTree,
  evaluateSequentialBaseline,
} from './baselines.js';
