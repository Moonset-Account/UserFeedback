// Public API of the independent citation locating library.

export { buildFolding } from './lib/folding.mjs';
export { buildDocument } from './lib/document.mjs';
export { linearizeTree, segmentsForOrigRange } from './lib/tree.mjs';
export { createCitation } from './lib/citation.mjs';
export { locateCitation } from './lib/locator.mjs';
export { computeDigest, sameDigest, DEFAULT_DIGEST_ALGORITHM } from './lib/digest.mjs';
export {
  toCodePoints,
  isMark,
  isWhitespace,
  isHangulJamo,
} from './lib/unicode.mjs';
