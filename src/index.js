// Public API for the multicast-tree fragmenter.
export {
  FragmenterError,
  DEFAULT_HEADER_SIZE,
  DEFAULT_ALIGNMENT,
  DEFAULT_ALIGNMENT_BASE,
  normalizeRequest,
  partitionCount,
  boundariesFromMask,
  maskFromBoundaries,
  alignmentPadding,
  buildMaskInfo,
  maskFeasible,
  edgeWireBytes,
  edgeCost,
  buildEdgePlan,
  buildUniformBaseline,
  computeUniformBaseline,
} from './model.js';
export {
  solveMulticastTree,
  fragmentMulticastTree,
  optimizeMulticastTree,
  default as solve,
} from './solver.js';
export { solveBruteForce } from './reference.js';

import { solveMulticastTree } from './solver.js';
export default solveMulticastTree;
