// Citation sealing.
//
// At sealing time the reviewer selects original characters in the archived
// document. We record:
//   - the document digest (of the NFC + whitespace-folded full text),
//   - the selection's normalized start/end offsets in the folded text,
//   - the exact folded quote and both side contexts (also folded),
//   - the node segments that frame the original characters, so the
//     selection remains auditable even if later trees are chunked differently.

import { buildDocument, frameFoldedRange } from './document.mjs';
import {
  expandOriginalRangeToGroups,
  originalBoundaryToFolded,
} from './folding.mjs';

/**
 * Normalize the caller's selection into original-text code-point offsets.
 *
 * Supported selections:
 *   { start, end }                      plain linear string offsets
 *   { path, start, end }                range within one tree node
 *   { startPath, startNodeOffset, endPath, endNodeOffset }
 *                                       range spanning nodes
 *
 * @returns {{origStart:number, origEnd:number}}
 */
function resolveSelection(doc, selection) {
  const { pathIndex } = doc;

  const locate = (path, nodeOffset) => {
    const key = path.join('.');
    const span = pathIndex.get(key);
    if (!span) {
      throw new Error(`citation selection references unknown node path: ${key}`);
    }
    const within = Math.max(0, Math.min(nodeOffset, span.end - span.start));
    return span.start + within;
  };

  let origStart;
  let origEnd;

  if (Array.isArray(selection.startPath)) {
    origStart = locate(selection.startPath, selection.startNodeOffset ?? 0);
    origEnd = locate(selection.endPath, selection.endNodeOffset ?? 0);
  } else if (Array.isArray(selection.path)) {
    origStart = locate(selection.path, selection.start ?? 0);
    origEnd = locate(selection.path, selection.end ?? 0);
  } else {
    origStart = selection.start ?? 0;
    origEnd = selection.end ?? 0;
  }

  if (origEnd < origStart) [origStart, origEnd] = [origEnd, origStart];
  return { origStart, origEnd };
}

/**
 * Seal a citation from a document (tree or string) and a character selection.
 *
 * @param {import('./tree.mjs').TextNode|import('./tree.mjs').TextNode[]|string} source
 * @param {object} selection see resolveSelection
 * @param {object} [options]
 * @param {number} [options.contextLength=32] folded code points kept per side
 * @param {string} [options.digestAlgorithm]
 * @param {string} [options.note] reviewer note stored verbatim
 * @returns {object} sealed citation record
 */
export function createCitation(source, selection, options = {}) {
  const contextLength = options.contextLength ?? 32;
  const doc = buildDocument(source, {
    digestAlgorithm: options.digestAlgorithm,
  });

  const resolved = resolveSelection(doc, selection);
  const expanded = expandOriginalRangeToGroups(
    doc.folding,
    resolved.origStart,
    resolved.origEnd,
  );

  const foldedStart = originalBoundaryToFolded(
    doc.folding,
    expanded.origStart,
    'start',
  );
  const foldedEnd = originalBoundaryToFolded(
    doc.folding,
    expanded.origEnd,
    'end',
  );

  const cps = doc.foldedCodePoints;
  const quote = cps.slice(foldedStart, foldedEnd).join('');
  const leftContext = cps
    .slice(Math.max(0, foldedStart - contextLength), foldedStart)
    .join('');
  const rightContext = cps
    .slice(foldedEnd, Math.min(cps.length, foldedEnd + contextLength))
    .join('');

  const framed = frameFoldedRange(doc, foldedStart, foldedEnd);

  return {
    version: 1,
    sealedAt: new Date().toISOString(),
    note: options.note ?? null,
    documentDigest: doc.digest,
    offsets: {
      normalizedStart: foldedStart,
      normalizedEnd: foldedEnd,
      originalStart: expanded.origStart,
      originalEnd: expanded.origEnd,
      offsetUnit: 'code_point',
      normalization: 'NFC + whitespace-fold',
    },
    quote: {
      text: quote,
      length: Array.from(quote).length,
    },
    context: {
      left: leftContext,
      right: rightContext,
      lengthPerSide: contextLength,
    },
    sealedSegments: framed.segments,
  };
}
