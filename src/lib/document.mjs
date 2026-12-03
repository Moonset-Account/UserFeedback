// A Document bundles one text representation (a tree or a plain string)
// together with its linearized segments, the normalization folding and the
// sealed document digest. Both sealing and locating build this same object.

import { buildFolding, foldedRangeToOriginal } from './folding.mjs';
import { linearizeTree, segmentsForOrigRange } from './tree.mjs';
import { computeDigest } from './digest.mjs';

/**
 * @typedef {import('./tree.mjs').TextNode} TextNode
 */

/**
 * Build a document from a text tree or a plain string.
 *
 * @param {TextNode|TextNode[]|string} input
 * @param {object} [options]
 * @param {string} [options.digestAlgorithm]
 * @returns {object}
 */
export function buildDocument(input, options = {}) {
  const isString = typeof input === 'string';
  const linear = isString
    ? linearizeTree({ text: input })
    : linearizeTree(input);
  const folding = buildFolding(linear.text);
  const digest = computeDigest(folding.foldedText, {
    algorithm: options.digestAlgorithm,
  });

  return {
    sourceType: isString ? 'string' : 'tree',
    originalText: linear.text,
    segments: linear.segments,
    pathIndex: linear.pathIndex,
    folding,
    foldedText: folding.foldedText,
    foldedCodePoints: folding.foldedCodePoints,
    digest,
  };
}

/**
 * Frame a folded-text range inside the document's tree, node by node.
 *
 * @param {object} doc result of buildDocument
 * @param {number} foldedStart
 * @param {number} foldedEnd
 * @returns {Array<object>}
 */
export function frameFoldedRange(doc, foldedStart, foldedEnd) {
  const { origStart, origEnd } = foldedRangeToOriginal(
    doc.folding,
    foldedStart,
    foldedEnd,
  );
  return {
    origStart,
    origEnd,
    segments: segmentsForOrigRange(doc.segments, origStart, origEnd),
  };
}
