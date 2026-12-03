// Normalization pipeline:
//   original code points
//     -> NFC-equivalent "starter groups" (a starter plus its combining marks,
//        or a whole Hangul jamo run)
//     -> continuous Unicode whitespace folded into a single U+0020
//
// The folding keeps full bidirectional offset maps, all expressed in
// code-point offsets relative to either the original text or the folded text.

import { toCodePoints, isMark, isWhitespace, isHangulJamo } from './unicode.mjs';

/**
 * Split original code points into NFC groups. Each group is an array of
 * original code-point indices; normalizing the group's characters with NFC
 * yields exactly the folded code points attributed to that group (a group
 * therefore never merges with its neighbors under NFC).
 *
 * @param {string[]} cps
 * @returns {number[][]}
 */
export function splitStarterGroups(cps) {
  const groups = [];
  let current = [];
  let jamoRun = false;

  const pushCurrent = () => {
    if (current.length > 0) {
      groups.push(current);
      current = [];
    }
  };

  for (let i = 0; i < cps.length; i += 1) {
    const ch = cps[i];

    if (isHangulJamo(ch)) {
      // A jamo run composes as one unit; non-jamo chars end the run.
      if (!jamoRun) {
        pushCurrent();
        jamoRun = true;
      }
      current.push(i);
      continue;
    }

    if (jamoRun) {
      pushCurrent();
      jamoRun = false;
    }

    if (isMark(ch)) {
      // Marks attach to the preceding starter; a leading mark (no starter
      // yet) starts its own group and stays intact.
      if (current.length === 0) {
        current.push(i);
        pushCurrent();
      } else {
        current.push(i);
      }
    } else {
      pushCurrent();
      current = [i];
    }
  }

  pushCurrent();
  return groups;
}

/**
 * Build the folded document plus offset maps.
 *
 * @param {string} originalText
 * @returns {{
 *   foldedText: string,
 *   originalCodePoints: string[],
 *   foldedCodePoints: string[],
 *   groups: Array<{origStart:number, origEnd:number, foldedStart:number, foldedEnd:number, whitespace:boolean}>,
 *   origIndexToFoldedGroup: number[],
 *   foldedIndexToGroup: number[],
 *   originalLength: number,
 *   foldedLength: number
 * }}
 */
export function buildFolding(originalText) {
  const originalCodePoints = toCodePoints(originalText);
  const starterGroups = splitStarterGroups(originalCodePoints);

  // Merge adjacent groups that are each made entirely of whitespace, so a
  // continuous whitespace run spanning multiple starter groups (the common
  // case) folds to a single space.
  const mergedGroups = [];
  for (const group of starterGroups) {
    const isWs = group.every((i) => isWhitespace(originalCodePoints[i]));
    const prev = mergedGroups[mergedGroups.length - 1];
    if (isWs && prev && prev._whitespace) {
      prev.indices.push(...group);
    } else {
      mergedGroups.push({ indices: group, _whitespace: isWs });
    }
  }

  const groups = [];
  const foldedCodePoints = [];
  const origIndexToFoldedGroup = new Array(originalCodePoints.length).fill(-1);
  const foldedIndexToGroup = [];

  for (const merged of mergedGroups) {
    const indices = merged.indices;
    const origStart = indices[0];
    const origEnd = indices[indices.length - 1] + 1;
    const raw = indices.map((i) => originalCodePoints[i]).join('');

    if (merged._whitespace) {
      // Whole whitespace run -> one ASCII space.
      const foldedStart = foldedCodePoints.length;
      foldedCodePoints.push(' ');
      const foldedEnd = foldedCodePoints.length;
      const groupIndex = groups.length;
      groups.push({ origStart, origEnd, foldedStart, foldedEnd, whitespace: true });
      foldedIndexToGroup.push(groupIndex);
      for (const i of indices) {
        origIndexToFoldedGroup[i] = groupIndex;
      }
    } else {
      const nfc = Array.from(raw.normalize('NFC'));
      const foldedStart = foldedCodePoints.length;
      for (const ch of nfc) {
        foldedCodePoints.push(ch);
        foldedIndexToGroup.push(groups.length);
      }
      const foldedEnd = foldedCodePoints.length;
      const groupIndex = groups.length;
      groups.push({ origStart, origEnd, foldedStart, foldedEnd, whitespace: false });
      for (const i of indices) {
        origIndexToFoldedGroup[i] = groupIndex;
      }
    }
  }

  return {
    foldedText: foldedCodePoints.join(''),
    originalCodePoints,
    foldedCodePoints,
    groups,
    origIndexToFoldedGroup,
    foldedIndexToGroup,
    originalLength: originalCodePoints.length,
    foldedLength: foldedCodePoints.length,
  };
}

/**
 * Convert an original-text boundary (code-point offset) to a folded-text
 * boundary. Boundaries landing inside a normalization group are expanded
 * outward so selections never split a grapheme / jamo cluster.
 *
 * @param {ReturnType<typeof buildFolding>} folding
 * @param {number} origBoundary
 * @param {'start'|'end'} edge
 * @returns {number}
 */
export function originalBoundaryToFolded(folding, origBoundary, edge) {
  const { groups, origIndexToFoldedGroup, originalLength } = folding;
  if (origBoundary <= 0) return 0;
  if (origBoundary >= originalLength) return folding.foldedLength;

  const groupIndex = origIndexToFoldedGroup[origBoundary];
  if (groupIndex < 0) return folding.foldedLength;
  const group = groups[groupIndex];

  if (origBoundary === group.origStart) return group.foldedStart;
  if (origBoundary === group.origEnd) return group.foldedEnd;
  // Boundary cuts through a group: expand outward by edge direction.
  return edge === 'start' ? group.foldedStart : group.foldedEnd;
}

/**
 * Expand an original-text range so its boundaries never split a group.
 *
 * @param {ReturnType<typeof buildFolding>} folding
 * @param {number} origStart
 * @param {number} origEnd
 * @returns {{origStart:number, origEnd:number}}
 */
export function expandOriginalRangeToGroups(folding, origStart, origEnd) {
  const { groups, origIndexToFoldedGroup, originalLength } = folding;
  let start = Math.max(0, Math.min(origStart, originalLength));
  let end = Math.max(0, Math.min(origEnd, originalLength));
  if (end < start) [start, end] = [end, start];
  if (start === end) return { origStart: start, origEnd: end };

  const startGroup = groups[origIndexToFoldedGroup[start]];
  if (startGroup && start !== startGroup.origStart) {
    start = startGroup.origStart;
  }
  const endIndex = end - 1;
  const endGroup = groups[origIndexToFoldedGroup[endIndex]];
  if (endGroup && end !== endGroup.origEnd) {
    end = endGroup.origEnd;
  }
  return { origStart: start, origEnd: end };
}

/**
 * Map a folded-text range back to an original-text range covering every
 * group the folded range touches.
 *
 * @param {ReturnType<typeof buildFolding>} folding
 * @param {number} foldedStart
 * @param {number} foldedEnd
 * @returns {{origStart:number, origEnd:number}}
 */
export function foldedRangeToOriginal(folding, foldedStart, foldedEnd) {
  const { groups, foldedLength, originalLength } = folding;
  const start = Math.max(0, Math.min(foldedStart, foldedLength));
  const end = Math.max(0, Math.min(foldedEnd, foldedLength));
  if (start >= end) {
    // Zero-width position: map onto the boundary at that point.
    if (start === 0) return { origStart: 0, origEnd: 0 };
    const g = groups[folding.foldedIndexToGroup[start - 1]];
    return { origStart: g ? g.origEnd : originalLength, origEnd: g ? g.origEnd : originalLength };
  }
  const firstGroup = groups[folding.foldedIndexToGroup[start]];
  const lastGroup = groups[folding.foldedIndexToGroup[end - 1]];
  return {
    origStart: firstGroup.origStart,
    origEnd: lastGroup.origEnd,
  };
}
