// Public API for the vocabulary-switch module.
//
//   import {
//     MergeTokenizer,
//     planVocabSwitch,
//     mergeSymbols,
//     tokenizeSpans,
//     findCrossing,
//     isBoundarySafe,
//     analyzeSuffixCandidates,
//     findEarliestSafeBoundary,
//     SwitchError,
//   } from './index.js';

export {
  toBytes,
  bytesKey,
  pairKey,
  bytesToText,
  deepEqualSeq,
} from './src/bytes.js';

export {
  normalizeRule,
  normalizeRules,
  tokenizeSpans,
  mergeSymbols,
  findCrossing,
  isBoundarySafe,
} from './src/merge.js';

export { MergeTokenizer } from './src/tokenizer.js';

export {
  analyzeSuffixCandidates,
  findEarliestSafeBoundary,
} from './src/safety.js';

export { planVocabSwitch, SwitchError } from './src/switch.js';
