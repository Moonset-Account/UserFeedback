// Citation locating.
//
// Input: a sealed citation record and the text representation currently in
// front of the reviewer (a tree in another chunking of the same version, or
// an edited later version).
//
// Strategy:
//   same digest -> same version: verify against the sealed normalized offsets.
//   different digest -> later version:
//     1. find every exact (normalized) occurrence of the full quote;
//     2. score each by the count of continuously matching context code
//        points on both sides; list all tied positions when ambiguous;
//     3. if no quote survives, infer gaps from directly adjacent context
//        matches and report them as missing facts for manual review.

import { buildDocument, frameFoldedRange } from './document.mjs';
import { sameDigest } from './digest.mjs';
import { toCodePoints } from './unicode.mjs';

/**
 * All start offsets where `needle` occurs in `haystack` (code-point arrays).
 *
 * @param {string[]} haystack
 * @param {string[]} needle
 * @returns {number[]}
 */
function indexAll(haystack, needle) {
  const hits = [];
  if (needle.length === 0) return hits;
  const limit = haystack.length - needle.length;
  outer: for (let i = 0; i <= limit; i += 1) {
    for (let j = 0; j < needle.length; j += 1) {
      if (haystack[i + j] !== needle[j]) continue outer;
    }
    hits.push(i);
  }
  return hits;
}

/**
 * Count continuously matching code points immediately before `boundary`,
 * compared against the end of the sealed left context.
 *
 * @param {string[]} target
 * @param {number} boundary
 * @param {string[]} context
 * @returns {number}
 */
function scoreLeft(target, boundary, context) {
  let score = 0;
  const max = Math.min(boundary, context.length);
  while (
    score < max &&
    target[boundary - 1 - score] === context[context.length - 1 - score]
  ) {
    score += 1;
  }
  return score;
}

/**
 * Count continuously matching code points immediately after `boundary`,
 * compared against the start of the sealed right context.
 *
 * @param {string[]} target
 * @param {number} boundary
 * @param {string[]} context
 * @returns {number}
 */
function scoreRight(target, boundary, context) {
  let score = 0;
  const max = Math.min(target.length - boundary, context.length);
  while (score < max && target[boundary + score] === context[score]) {
    score += 1;
  }
  return score;
}

/**
 * Build the public match object at a folded-text range of the target doc.
 */
function buildMatch(doc, status, foldedStart, foldedEnd, scoring, citation) {
  const framed = frameFoldedRange(doc, foldedStart, foldedEnd);
  return {
    status, // 'confirmed' | 'ambiguous'
    foldedStart,
    foldedEnd,
    quoteText: doc.foldedCodePoints.slice(foldedStart, foldedEnd).join(''),
    leftContext: doc.foldedCodePoints
      .slice(
        Math.max(0, foldedStart - citation.context.lengthPerSide),
        foldedStart,
      )
      .join(''),
    rightContext: doc.foldedCodePoints
      .slice(
        foldedEnd,
        Math.min(
          doc.foldedCodePoints.length,
          foldedEnd + citation.context.lengthPerSide,
        ),
      )
      .join(''),
    scoring,
    originalRange: { start: framed.origStart, end: framed.origEnd },
    segments: framed.segments,
  };
}

/**
 * Locate a sealed citation inside a target document.
 *
 * @param {object} citation sealed record from createCitation
 * @param {import('./tree.mjs').TextNode|import('./tree.mjs').TextNode[]|string} target
 * @param {object} [options]
 * @param {number} [options.maxGap=0] maximum folded code points allowed
 *        between left and right context when the quote was deleted
 * @param {string} [options.digestAlgorithm]
 * @returns {object}
 */
export function locateCitation(citation, target, options = {}) {
  const maxGap = Math.max(0, options.maxGap ?? 0);
  const doc = buildDocument(target, {
    digestAlgorithm: options.digestAlgorithm,
  });

  const targetCps = doc.foldedCodePoints;
  const quoteCps = toCodePoints(citation.quote.text);
  const leftCps = toCodePoints(citation.context.left);
  const rightCps = toCodePoints(citation.context.right);

  const envelope = {
    version: 1,
    locatedAt: new Date().toISOString(),
    digestUsed: citation.documentDigest,
    targetDigest: doc.digest,
    versionRelation: sameDigest(citation.documentDigest, doc.digest)
      ? 'same-version'
      : 'cross-version',
    quote: citation.quote.text,
    normalization: 'NFC + whitespace-fold',
    offsetUnit: 'code_point',
    confirmed: [],
    candidates: [],
    missing: [],
  };

  // ---- Same version: verify against the sealed normalized position. ----
  if (envelope.versionRelation === 'same-version') {
    const s = citation.offsets.normalizedStart;
    const e = citation.offsets.normalizedEnd;
    const slice = targetCps.slice(s, e).join('');
    if (slice === citation.quote.text) {
      envelope.confirmed.push(
        buildMatch(doc, 'confirmed', s, e, { basis: 'sealed-offsets' }, citation),
      );
      return envelope;
    }
    // Same digest but the sealed range does not match: fall through to
    // content-based search rather than asserting an impossible position.
  }

  // ---- Cross version: every exact full-quote occurrence. ----
  const occurrences = indexAll(targetCps, quoteCps);

  if (occurrences.length > 0) {
    const scored = occurrences.map((start) => {
      const end = start + quoteCps.length;
      const leftScore = scoreLeft(targetCps, start, leftCps);
      const rightScore = scoreRight(targetCps, end, rightCps);
      return {
        start,
        end,
        leftScore,
        rightScore,
        contextScore: leftScore + rightScore,
      };
    });

    const best = Math.max(...scored.map((x) => x.contextScore));
    const tied = scored.filter((x) => x.contextScore === best);

    for (const item of tied) {
      // A unique best occurrence is corroborated; any tie needs a human.
      const status = tied.length === 1 ? 'confirmed' : 'ambiguous';
      const bucket = status === 'confirmed' ? 'confirmed' : 'candidates';
      envelope[bucket].push(
        buildMatch(doc, status, item.start, item.end, {
          basis: 'full-quote',
          leftContextMatched: item.leftScore,
          rightContextMatched: item.rightScore,
          contextScore: item.contextScore,
          tieCount: tied.length,
        }, citation),
      );
    }
    return envelope;
  }

  // ---- Quote deleted/edited: infer the gap from both side contexts. ----
  // Anchor on every exact occurrence of the full sealed left context. The
  // right context is then sought within maxGap folded code points after it,
  // which tolerates the remnant characters left by an edit. Whitespace
  // folding may also drop the leading space of the sealed right context or
  // leave one folded separator in the gap, so both forms are tried. The gap
  // runs from the end of the left context to the start of the right match.
  const gapRecords = [];
  if (leftCps.length > 0 && rightCps.length > 0) {
    for (const leftStart of indexAll(targetCps, leftCps)) {
      const afterLeft = leftStart + leftCps.length;

      let best = null;
      for (let skip = 0; skip <= maxGap; skip += 1) {
        const rightAt = afterLeft + skip;
        if (rightAt > targetCps.length) break;

        const direct = scoreRight(targetCps, rightAt, rightCps);
        const droppedLeading =
          rightCps[0] === ' ' && rightCps.length > 1
            ? scoreRight(targetCps, rightAt, rightCps.slice(1))
            : 0;
        const matched = Math.max(direct, droppedLeading);
        if (matched > 0 && (best === null || matched > best.rightMatched)) {
          best = { rightAt, rightMatched: matched };
        }
      }
      if (best === null) continue;

      gapRecords.push({
        gapStart: afterLeft,
        gapEnd: best.rightAt,
        leftMatched: leftCps.length,
        rightMatched: best.rightMatched,
        contextScore: leftCps.length + best.rightMatched,
      });
    }
  }

  // Dedupe identical inferred ranges (each record already encodes its gap).
  const seen = new Set();
  const accepted = [];
  for (const gap of gapRecords) {
    const key = `${gap.gapStart}:${gap.gapEnd}`;
    if (seen.has(key)) continue;
    seen.add(key);
    accepted.push({ ...gap, gapSize: gap.gapEnd - gap.gapStart });
  }

  if (accepted.length > 0) {
    const best = Math.max(...accepted.map((x) => x.contextScore));
    const tied = accepted.filter((x) => x.contextScore === best);
    for (const item of tied) {
      envelope.missing.push({
        status: 'context-only-gap',
        reason:
          'full quote not present; position inferred from the matching left and right contexts',
        foldedStart: item.gapStart,
        foldedEnd: item.gapEnd,
        gapSize: item.gapSize,
        scoring: {
          basis: 'context-only',
          leftContextMatched: item.leftMatched,
          rightContextMatched: item.rightMatched,
          contextScore: item.contextScore,
          tieCount: tied.length,
        },
        framed: frameFoldedRange(doc, item.gapStart, item.gapEnd),
        digestUsed: citation.documentDigest,
      });
    }
    return envelope;
  }

  envelope.missing.push({
    status: 'missing',
    reason:
      'neither the full quote nor a directly adjacent matching left/right context pair is present',
    digestUsed: citation.documentDigest,
  });
  return envelope;
}
