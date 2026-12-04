// Citation proofreading engine.
//
// It decides whether an edited quotation can be traced word-by-word back to an
// authorized interview word stream under these rules:
//
//   * Every non-ellipsis segment must be a contiguous run from a single speaker.
//   * Ellipses ("...") may skip arbitrary original text between segments.
//   * Inside one unbroken segment, words must come from increasing adjacent
//     positions; authorization fragments may be stitched only where positions
//     are adjacent and both fragments authorize their own side.
//   * Across segments (i.e. across an ellipsis) original positions only need to
//     be strictly increasing; gaps are allowed, adjacency is not required.
//   * Each authorization bounds the longest contiguous run that may be taken
//     from it at once (maxConsecutive) and how many segment-fragments may draw
//     from it in total (maxUses).
//
// The engine returns the minimum-number-of-distinct-authorizations proof, and on
// failure reports the furthest quotation position that could not be continued.

import { parseQuoteSegments, SEGMENT_ELLIPSIS, SEGMENT_TEXT } from './parseQuote.mjs';

function assert(condition, message) {
  if (!condition) throw new TypeError(message);
}

function isPositiveInteger(value) {
  return Number.isInteger(value) && value > 0;
}

function isNonNegativeInteger(value) {
  return Number.isInteger(value) && value >= 0;
}

function validateInputs(stream, authorizations, normalized) {
  assert(Array.isArray(stream), 'stream must be an array of word objects');
  stream.forEach((entry, index) => {
    assert(entry && typeof entry === 'object', `stream[${index}] must be an object`);
    assert(typeof entry.word === 'string', `stream[${index}].word must be a string`);
    assert(typeof entry.speaker === 'string', `stream[${index}].speaker must be a string`);
    if (entry.session !== undefined) {
      assert(
        ['string', 'number'].includes(typeof entry.session),
        `stream[${index}].session must be a string or number`,
      );
    }
  });

  assert(Array.isArray(authorizations), 'authorizations must be an array');
  authorizations.forEach((auth, index) => {
    assert(auth && typeof auth === 'object', `authorization[${index}] must be an object`);
    assert(typeof auth.id === 'string', `authorization[${index}].id must be a unique string`);
    assert(isNonNegativeInteger(auth.start), `authorization[${index}].start must be >= 0`);
    assert(isNonNegativeInteger(auth.end), `authorization[${index}].end must be >= 0`);
    assert(auth.end >= auth.start, `authorization[${index}].end must be >= start`);
    assert(auth.end <= stream.length, `authorization[${index}] is outside the stream`);
    assert(
      isPositiveInteger(auth.maxConsecutive),
      `authorization[${index}].maxConsecutive must be a positive integer`,
    );
    assert(
      isPositiveInteger(auth.maxUses),
      `authorization[${index}].maxUses must be a positive integer`,
    );
    if (auth.speaker !== undefined) {
      assert(
        typeof auth.speaker === 'string',
        `authorization[${index}].speaker must be a string when present`,
      );
      // A speaker-scoped authorization may only cover that speaker's words.
      for (let pos = auth.start; pos < auth.end; pos += 1) {
        assert(
          stream[pos].speaker === auth.speaker,
          `authorization[${index}] speaker "${auth.speaker}" does not match stream[${pos}].speaker`,
        );
      }
    }
  });
  const ids = new Set(authorizations.map((a) => a.id));
  assert(ids.size === authorizations.length, 'authorization ids must be unique');

  normalized.forEach((segment, index) => {
    if (segment.type === SEGMENT_TEXT) {
      assert(Array.isArray(segment.words), `segment[${index}] must carry words`);
      assert(
        typeof segment.speaker === 'string',
        `segment[${index}].speaker must be a string identifying the quoted speaker`,
      );
    }
  });
}

// All authorizations covering each stream position.
function buildCoverage(authorizations, streamLength) {
  const coverage = Array.from({ length: streamLength }, () => []);
  for (const auth of authorizations) {
    for (let pos = auth.start; pos < auth.end; pos += 1) coverage[pos].push(auth);
  }
  return coverage;
}

// Starting stream positions of every contiguous run matching a segment.
function matchingRuns(segment, stream) {
  const words = segment.words;
  const runs = [];
  for (let start = 0; start + words.length <= stream.length; start += 1) {
    let ok = true;
    for (let k = 0; k < words.length; k += 1) {
      const entry = stream[start + k];
      if (entry.word !== words[k] || entry.speaker !== segment.speaker) {
        ok = false;
        break;
      }
    }
    if (ok) runs.push(start);
  }
  return runs;
}

// Longest same-speaker contiguous prefix of a segment present at/after minPosition.
function longestPrefixLength(segment, stream, minPosition) {
  const words = segment.words;
  let best = 0;
  for (let start = minPosition; start < stream.length; start += 1) {
    if (stream[start].speaker !== segment.speaker) continue;
    let length = 0;
    while (
      length < words.length &&
      start + length < stream.length &&
      stream[start + length].speaker === segment.speaker &&
      stream[start + length].word === words[length]
    ) {
      length += 1;
    }
    if (length > best) best = length;
  }
  return best;
}

function planKey(plan) {
  return plan.map((block) => `${block.authId}@${block.streamStart}:${block.length}`).join('|');
}

// Enumerate feasible ways to cover a matched run with authorization fragments.
// A fragment is a contiguous block drawn from one authorization; switching
// authorizations can only happen between adjacent positions (which is exactly
// what advancing block-by-block over the run enforces).
function enumeratePlans(start, runLength, coverage) {
  const plans = [];
  const blocks = [];

  function visit(offset) {
    if (offset === runLength) {
      plans.push(blocks.map((block) => ({ ...block })));
      return;
    }
    const position = start + offset;

    for (const auth of coverage[position]) {
      const maxLen = Math.min(auth.maxConsecutive, auth.end - position, runLength - offset);
      // Longer blocks first, but every feasible partition is still enumerated.
      for (let blockLength = maxLen; blockLength >= 1; blockLength -= 1) {
        let covered = true;
        for (let p = position; p < position + blockLength; p += 1) {
          if (!coverage[p].some((candidate) => candidate.id === auth.id)) {
            covered = false;
            break;
          }
        }
        if (!covered) continue;
        blocks.push({
          authId: auth.id,
          streamStart: position,
          streamEnd: position + blockLength,
          length: blockLength,
        });
        visit(offset + blockLength);
        blocks.pop();
      }
    }
  }

  visit(0);

  plans.sort((a, b) => {
    const distinctA = new Set(a.map((block) => block.authId)).size;
    const distinctB = new Set(b.map((block) => block.authId)).size;
    if (distinctA !== distinctB) return distinctA - distinctB;
    // Prefer fewer, longer fragments (fewer authorization consumptions).
    if (a.length !== b.length) return a.length - b.length;
    const keyA = planKey(a);
    const keyB = planKey(b);
    return keyA < keyB ? -1 : keyA > keyB ? 1 : 0;
  });
  return plans;
}

function countWordsBefore(normalized, uptoIndex) {
  let total = 0;
  for (let i = 0; i < uptoIndex && i < normalized.length; i += 1) {
    if (normalized[i].type === SEGMENT_TEXT) total += normalized[i].words.length;
  }
  return total;
}

/**
 * Verify an edited quotation against authorized interview word streams.
 *
 * @param {object} input
 * @param {Array<{word:string, speaker:string, session?:string|number}>} input.stream
 * @param {Array<{id:string, start:number, end:number, maxConsecutive:number,
 *                 maxUses:number, speaker?:string}>} input.authorizations
 * @param {Array} input.quote flat word array (single segment) or structured
 *   segments: [{type:'text', speaker, words:[...]}, {type:'ellipsis'}, ...]
 * @returns {object} verification result
 */
export function verifyCitation({ stream, authorizations, quote, speaker } = {}) {
  const normalized = parseQuoteSegments(quote);

  // A flat quote has no per-segment speaker; attach the top-level speaker.
  if (speaker !== undefined) {
    for (const segment of normalized) {
      if (segment.type === SEGMENT_TEXT && segment.speaker === undefined) {
        segment.speaker = speaker;
      }
    }
  }

  validateInputs(stream, authorizations, normalized);

  const emptyIndex = normalized.findIndex(
    (segment) => segment.type === SEGMENT_TEXT && segment.words.length === 0,
  );
  if (emptyIndex !== -1) {
    return {
      ok: false,
      reason: 'empty-segment',
      furthest: {
        quoteWordIndex: countWordsBefore(normalized, emptyIndex),
        segmentIndex: emptyIndex,
        offsetInSegment: 0,
        expectedWord: null,
      },
      reasons: ['empty-segment'],
      candidates: [],
      authorizationsUsed: [],
    };
  }

  const textSegments = normalized.filter((segment) => segment.type === SEGMENT_TEXT);
  if (textSegments.length === 0) {
    // No words to prove: ellipsis-only input still surfaces its markers.
    return {
      ok: true,
      candidates: normalized.map((segment, index) =>
        segment.type === SEGMENT_ELLIPSIS
          ? { segmentIndex: index, type: SEGMENT_ELLIPSIS, words: [], evidence: [] }
          : { segmentIndex: index, type: SEGMENT_TEXT, words: [], evidence: [] },
      ),
      authorizationsUsed: [],
      distinctAuthorizationCount: 0,
      totalUses: 0,
    };
  }

  const authById = new Map(authorizations.map((auth) => [auth.id, auth]));
  const coverage = buildCoverage(authorizations, stream.length);

  // One candidate record per text segment: every matched run + feasible plans.
  const segmentCandidates = textSegments.map((segment) => {
    const runs = matchingRuns(segment, stream);
    const candidates = [];
    for (const runStart of runs) {
      const plans = enumeratePlans(runStart, segment.words.length, coverage);
      if (plans.length > 0) {
        candidates.push({ runStart, length: segment.words.length, plans });
      }
    }
    return { segment, runs, candidates };
  });

  const uses = new Map();
  const chosen = new Array(segmentCandidates.length).fill(null);

  let best = null;
  let bestUses = new Map();
  let bestDistinct = Infinity;
  const reasons = new Set();
  let furthest = {
    quoteWordIndex: -1,
    segmentIndex: -1,
    offsetInSegment: 0,
    expectedWord: textSegments[0].words[0] ?? null,
    reason: 'no-matching-run',
  };

  function planFits(plan) {
    const touched = new Set();
    for (const block of plan) {
      if (touched.has(block.authId)) continue; // one segment counts once per auth
      touched.add(block.authId);
      const limit = authById.get(block.authId).maxUses;
      if ((uses.get(block.authId) ?? 0) + 1 > limit) return false;
    }
    return true;
  }

  function applyPlan(plan, delta) {
    const touched = new Set();
    for (const block of plan) {
      if (touched.has(block.authId)) continue;
      touched.add(block.authId);
      const next = (uses.get(block.authId) ?? 0) + delta;
      if (next === 0) uses.delete(block.authId);
      else uses.set(block.authId, next);
    }
  }

  function tieBefore(current) {
    if (best === null) return true;
    for (let i = 0; i < current.length; i += 1) {
      const left = current[i];
      const right = best[i];
      if (left.runStart !== right.runStart) return left.runStart < right.runStart;
      // Fewer, longer fragments win over fragmented same-auth partitions.
      if (left.blocks.length !== right.blocks.length) {
        return left.blocks.length < right.blocks.length;
      }
      const keyA = planKey(left.blocks);
      const keyB = planKey(right.blocks);
      if (keyA !== keyB) return keyA < keyB;
    }
    return false;
  }

  function recordDeadEnd(segmentIdx, minPosition) {
    const segment = segmentCandidates[segmentIdx].segment;
    const normalizedIndex = normalized.indexOf(segment);
    const baseWordIndex = countWordsBefore(normalized, normalizedIndex);
    const { runs, candidates } = segmentCandidates[segmentIdx];

    // Runs: raw same-speaker contiguous matches in the stream (any position).
    const eligibleRuns = runs.filter((runStart) => runStart >= minPosition);
    // Candidates: runs for which at least one authorization partition exists.
    const eligibleCandidates = candidates.filter(
      (candidate) => candidate.runStart >= minPosition,
    );

    let reason;
    let offset = 0;
    let expectedWord = segment.words[0] ?? null;

    if (eligibleCandidates.length > 0) {
      // Partitions exist but every one is blocked by runtime maxUses quotas.
      reason = 'authorization-limit';
    } else if (eligibleRuns.length > 0) {
      // The words genuinely occur at/after the required position, but no
      // authorization covers the full run -> not authorized.
      reason = 'not-authorized';
      const prefix = longestPrefixLength(segment, stream, minPosition);
      offset = prefix;
      expectedWord = segment.words[prefix] ?? null;
    } else if (runs.length > 0) {
      // Matches exist in the stream but all sit before the current position, so
      // strict-increasing order cannot be maintained.
      reason = 'position-order';
    } else {
      // No contiguous same-speaker match anywhere.
      const prefix = longestPrefixLength(segment, stream, minPosition);
      offset = prefix;
      expectedWord = segment.words[prefix] ?? null;
      reason = prefix > 0 ? 'not-authorized' : 'no-matching-run';
    }

    reasons.add(reason);
    const entry = {
      quoteWordIndex: baseWordIndex + offset,
      segmentIndex: normalizedIndex,
      offsetInSegment: offset,
      expectedWord,
      reason,
    };
    if (entry.quoteWordIndex > furthest.quoteWordIndex) furthest = entry;
  }

  function dfs(segmentIdx, previousRunEnd) {
    if (bestDistinct === 0) return true; // cannot beat the theoretical minimum

    if (segmentIdx === segmentCandidates.length) {
      const distinct = uses.size;
      if (distinct < bestDistinct || (distinct === bestDistinct && tieBefore(chosen))) {
        bestDistinct = distinct;
        // Snapshot counts now: the working `uses` map is rolled back as DFS
        // unwinds and would be empty by the time we build the result.
        bestUses = new Map(uses);
        best = chosen.map((candidate) => ({
          runStart: candidate.runStart,
          length: candidate.length,
          blocks: candidate.blocks.map((block) => ({ ...block })),
        }));
      }
      return true;
    }

    const { candidates } = segmentCandidates[segmentIdx];
    const eligible = candidates.filter((candidate) => candidate.runStart >= previousRunEnd);

    if (eligible.length === 0) {
      recordDeadEnd(segmentIdx, previousRunEnd);
      return false;
    }

    // Earlier runs and fewer-authorization plans first => deterministic and
    // quick-to-good-bound, while exhaustive backtracking still covers every
    // alternative (so repeated words can fall back to another occurrence).
    const ordered = eligible
      .map((candidate) => ({
        candidate,
        plans: candidate.plans.slice().sort((a, b) => {
          const da = new Set(a.map((block) => block.authId)).size;
          const db = new Set(b.map((block) => block.authId)).size;
          if (da !== db) return da - db;
          if (a.length !== b.length) return a.length - b.length;
          const keyA = planKey(a);
          const keyB = planKey(b);
          return keyA < keyB ? -1 : keyA > keyB ? 1 : 0;
        }),
      }))
      .sort((a, b) => a.candidate.runStart - b.candidate.runStart);

    let reachedLeaf = false;
    for (const { candidate, plans } of ordered) {
      for (const plan of plans) {
        const planAuths = new Set(plan.map((block) => block.authId));
        const added = [...planAuths].filter((id) => !uses.has(id)).length;
        const projectedDistinct = uses.size + added;
        // Cannot beat the current best on authorization count. Equal-count
        // branches are still explored so the deterministic tie-break can pick
        // the earliest/most-aggregated proof.
        if (projectedDistinct > bestDistinct) continue;
        if (!planFits(plan)) {
          reasons.add('authorization-limit');
          continue;
        }
        applyPlan(plan, 1);
        chosen[segmentIdx] = {
          runStart: candidate.runStart,
          length: candidate.length,
          blocks: plan,
        };
        if (dfs(segmentIdx + 1, candidate.runStart + candidate.length)) {
          reachedLeaf = true;
        }
        chosen[segmentIdx] = null;
        applyPlan(plan, -1);
      }
    }

    if (!reachedLeaf) {
      // Every branch from this segment failed deeper; record this segment's own
      // dead end so the furthest-position / reason reporting stays accurate.
      recordDeadEnd(segmentIdx, previousRunEnd);
    }
    return reachedLeaf;
  }

  dfs(0, 0);

  if (best === null) {
    return {
      ok: false,
      reason: furthest.reason,
      furthest: {
        quoteWordIndex: furthest.quoteWordIndex,
        segmentIndex: furthest.segmentIndex,
        offsetInSegment: furthest.offsetInSegment,
        expectedWord: furthest.expectedWord,
      },
      reasons: [...reasons],
      candidates: [],
      authorizationsUsed: [],
    };
  }

  return buildSuccessResult(best, normalized, stream, bestUses, bestDistinct);
}

function buildSuccessResult(best, normalized, stream, uses, distinct) {
  const candidates = [];
  let textCursor = 0;

  for (let i = 0; i < normalized.length; i += 1) {
    const segment = normalized[i];
    if (segment.type === SEGMENT_ELLIPSIS) {
      candidates.push({ segmentIndex: i, type: SEGMENT_ELLIPSIS, words: [], evidence: [] });
      continue;
    }

    const choice = best[textCursor];
    const evidence = [];
    for (let p = choice.runStart; p < choice.runStart + choice.length; p += 1) {
      const entry = stream[p];
      const block = choice.blocks.find((b) => p >= b.streamStart && p < b.streamEnd);
      evidence.push({
        quoteWord: entry.word,
        speaker: entry.speaker,
        session: entry.session ?? null,
        streamPosition: p,
        authorizationId: block.authId,
      });
    }
    const authorizationIds = [];
    for (const block of choice.blocks) {
      if (!authorizationIds.includes(block.authId)) authorizationIds.push(block.authId);
    }

    candidates.push({
      segmentIndex: i,
      type: SEGMENT_TEXT,
      speaker: segment.speaker,
      words: segment.words.slice(),
      streamStart: choice.runStart,
      streamEnd: choice.runStart + choice.length,
      authorizations: authorizationIds,
      blocks: choice.blocks.map((block) => ({ ...block })),
      evidence,
    });
    textCursor += 1;
  }

  const authorizationsUsed = [...uses.entries()]
    .map(([id, count]) => ({ id, uses: count }))
    .sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));

  return {
    ok: true,
    candidates,
    authorizationsUsed,
    distinctAuthorizationCount: distinct,
    totalUses: authorizationsUsed.reduce((sum, entry) => sum + entry.uses, 0),
  };
}
