// index.mjs — public entry point of the batch adjudication library.

export {
  BatchAdjudicator,
  AdjudicationError,
  adjudicate,
} from './adjudicator.mjs';

export { allocate, canAllocate, canAllocateGroup } from './solver.mjs';
