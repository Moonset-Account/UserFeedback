// Vocabulary-switch planner for a streaming inference gateway.
//
// Model of the problem (see README for the full contract):
//   * `input` is the byte stream received so far; the text is still unfinished.
//   * `consumedIds` are the embedding ids the model has ALREADY consumed under
//     the old tokenizer. Their vocabulary symbols concatenate to a fixed byte
//     prefix `[0, k)`; `k` is the current consumed/tail boundary.
//   * `suffixCandidates` is a finite set of possible future suffixes that the
//     caller wants the new tokenizer to be checked against.
//
// A seamless switch at the current boundary k requires BOTH:
//   1. ID agreement: the new tokenizer encodes the consumed prefix `B[0,k)` to
//      exactly `consumedIds`;
//   2. Boundary stability: no merge of the new tokenizer straddles offset k for
//      the current input or for any candidate suffix appended afterwards.
//
// When either condition fails the switch must replay: roll back to the largest
// (closest to k) old consumed-token edge b < k at which the retained consumed
// id prefix is reproduced by the new vocabulary AND boundary b is stable for
// every candidate. That edge gives the SHORTEST fallback length k - b. Edge
// b = 0 (replay all consumed bytes) is always a feasible last resort.
//
// Independently, `earliestSafeBoundary` scans offsets [k, B.length] left to
// right for the earliest boundary that is safe under the candidate set.

import { toBytes, bytesToText, deepEqualSeq } from './bytes.js';
import { analyzeSuffixCandidates, findEarliestSafeBoundary } from './safety.js';

export class SwitchError extends Error {
  /**
   * @param {string} code
   * @param {string} message
   */
  constructor(code, message) {
    super(message);
    this.name = 'SwitchError';
    this.code = code;
  }
}

function requireTokenizer(tokenizer, label) {
  if (
    tokenizer === null ||
    typeof tokenizer !== 'object' ||
    typeof tokenizer.encodeDetailed !== 'function' ||
    typeof tokenizer.bytesOfId !== 'function' ||
    !Array.isArray(tokenizer.rules)
  ) {
    throw new SwitchError('INVALID_TOKENIZER', `${label} must be a MergeTokenizer instance`);
  }
}

/**
 * Resolve the consumed byte boundary k from the consumed id sequence using
 * the old vocabulary's id -> symbol map, and validate that the id symbols
 * reconstruct the input prefix.
 *
 * @param {number[]} consumedIds
 * @param {import('./tokenizer.js').MergeTokenizer} oldTokenizer
 * @param {number[]} inputBytes
 * @param {number|undefined} explicitConsumedBytes
 * @returns {{ k:number, edges:number[], edgeIdCounts:number[] }}
 */
function resolveConsumedBoundary(consumedIds, oldTokenizer, inputBytes, explicitConsumedBytes) {
  if (!Array.isArray(consumedIds)) {
    throw new SwitchError('INVALID_CONSUMED_IDS', 'consumedIds must be an array of embedding ids');
  }

  /** @type {number[]} */
  const reconstructed = [];
  /** @type {number[]} */
  const edges = [0];
  let k = 0;
  consumedIds.forEach((id, index) => {
    const symbol = oldTokenizer.bytesOfId(id);
    if (symbol === null) {
      throw new SwitchError(
        'UNKNOWN_CONSUMED_ID',
        `consumedIds[${index}]=${String(id)} is not a row in the old vocabulary`,
      );
    }
    reconstructed.push(...symbol);
    k += symbol.length;
    edges.push(k);
  });

  if (explicitConsumedBytes !== undefined) {
    if (
      !Number.isInteger(explicitConsumedBytes) ||
      explicitConsumedBytes < 0 ||
      explicitConsumedBytes > inputBytes.length
    ) {
      throw new SwitchError(
        'INVALID_CONSUMED_BYTES',
        `consumedBytes must be an integer in [0, ${inputBytes.length}], got ${String(explicitConsumedBytes)}`,
      );
    }
    if (explicitConsumedBytes !== k) {
      throw new SwitchError(
        'CONSUMED_BOUNDARY_MISMATCH',
        `consumedBytes=${explicitConsumedBytes} but the consumed ids span ${k} bytes`,
      );
    }
  }

  if (k > inputBytes.length) {
    throw new SwitchError(
      'CONSUMED_PREFIX_OUT_OF_RANGE',
      `consumed ids span ${k} bytes but input only has ${inputBytes.length} bytes`,
    );
  }

  for (let i = 0; i < k; i += 1) {
    if (reconstructed[i] !== inputBytes[i]) {
      throw new SwitchError(
        'CONSUMED_PREFIX_MISMATCH',
        `old-vocabulary symbols of consumedIds do not reconstruct input byte ${i}: ` +
          `expected ${String(inputBytes[i])}, got ${String(reconstructed[i])}`,
      );
    }
  }

  return { k, edges };
}

/**
 * Summarize id-sequence compatibility.
 * @param {number[]} expected
 * @param {{ids: Array<number|null>, missing: Array<{index:number, bytes:number[]}>}} detailed
 */
function compareIds(expected, detailed) {
  const actual = detailed.ids.map((id) => (id === null ? null : id));
  const match =
    detailed.missing.length === 0 &&
    actual.length === expected.length &&
    expected.every((id, i) => Object.is(id, actual[i]));

  let firstMismatch = null;
  const length = Math.max(expected.length, actual.length);
  for (let i = 0; i < length; i += 1) {
    if (!Object.is(expected[i], actual[i])) {
      firstMismatch = {
        index: i,
        expected: expected[i] === undefined ? null : expected[i],
        actual: actual[i] === undefined ? null : actual[i],
      };
      break;
    }
  }
  return { match, expected: expected.slice(), actual, firstMismatch, missing: detailed.missing };
}

/**
 * Pick the diagnostic suffix that makes boundary `boundary` unsafe.
 * Candidate offenders are reported in caller order; if no candidate offends
 * but the base input does, the already-received tail after the boundary is
 * reported as a `current-tail` offender.
 */
function selectOffendingSuffix(analysis, inputBytes, boundary) {
  const candidateOffender = analysis.checks.find(
    (check) => check.kind === 'candidate' && check.crossed,
  );
  if (candidateOffender) {
    return {
      source: 'candidate',
      index: candidateOffender.index,
      bytes: candidateOffender.suffixBytes.slice(),
      text: candidateOffender.suffixText,
      crossing: candidateOffender.crossing,
    };
  }
  const baseOffender = analysis.checks.find((check) => check.kind === 'base' && check.crossed);
  if (baseOffender) {
    return {
      source: 'current-tail',
      index: null,
      bytes: inputBytes.slice(boundary),
      text: bytesToText(inputBytes.slice(boundary)),
      crossing: baseOffender.crossing,
    };
  }
  return null;
}

/**
 * Plan a vocabulary switch for one unfinished input.
 *
 * @param {object} request
 * @param {string|Array<number>|Uint8Array} request.input bytes received so far
 * @param {import('./tokenizer.js').MergeTokenizer} request.oldTokenizer
 * @param {import('./tokenizer.js').MergeTokenizer} request.newTokenizer
 * @param {number[]} request.consumedIds ids already consumed by the model (old vocab)
 * @param {number} [request.consumedBytes] explicit consumed boundary; must agree with id spans
 * @param {Array<string|Array<number>|Uint8Array>} [request.suffixCandidates] finite future suffix set
 * @param {number} [request.forwardScanMax] upper offset for the earliest-safe scan (default input length)
 * @returns {SwitchPlan}
 */
export function planVocabSwitch(request) {
  if (request === null || typeof request !== 'object') {
    throw new SwitchError('INVALID_REQUEST', 'planVocabSwitch requires a request object');
  }
  const {
    input,
    oldTokenizer,
    newTokenizer,
    consumedIds,
    consumedBytes,
    suffixCandidates = [],
    forwardScanMax,
  } = request;

  requireTokenizer(oldTokenizer, 'oldTokenizer');
  requireTokenizer(newTokenizer, 'newTokenizer');
  if (!Array.isArray(suffixCandidates)) {
    throw new SwitchError('INVALID_SUFFIX_CANDIDATES', 'suffixCandidates must be an array');
  }

  const inputBytes = toBytes(input);
  const { k, edges } = resolveConsumedBoundary(consumedIds, oldTokenizer, inputBytes, consumedBytes);

  // ---- Condition 1: new vocab reproduces the consumed id sequence ----------
  const consumedPrefix = inputBytes.slice(0, k);
  const idCompatibility = compareIds(consumedIds, newTokenizer.encodeDetailed(consumedPrefix));

  // ---- Condition 2: stability of the current boundary k --------------------
  const currentSafety = analyzeSuffixCandidates({
    input: inputBytes,
    rules: newTokenizer.rules,
    boundary: k,
    suffixCandidates,
  });
  const currentUnsafeSuffix = selectOffendingSuffix(currentSafety, inputBytes, k);

  const seamless = idCompatibility.match && currentSafety.safe;

  // ---- Earliest safe boundary scanning forward from the current boundary ---
  const scanMax =
    Number.isInteger(forwardScanMax) && forwardScanMax >= k
      ? Math.min(forwardScanMax, inputBytes.length)
      : inputBytes.length;
  const earliestSafe = findEarliestSafeBoundary({
    input: inputBytes,
    rules: newTokenizer.rules,
    suffixCandidates,
    minBoundary: k,
    maxBoundary: scanMax,
  });

  /** @type {SwitchPlan} */
  const plan = {
    ok: true,
    mode: seamless ? 'seamless' : 'replay',
    requiresReplay: !seamless,
    inputByteLength: inputBytes.length,
    currentBoundary: k,
    consumedIds: consumedIds.slice(),
    idCompatibility,
    currentBoundarySafety: {
      boundary: k,
      safe: currentSafety.safe,
      checks: currentSafety.checks,
      offenders: currentSafety.offenders,
      offendingSuffix: currentUnsafeSuffix,
    },
    earliestSafeBoundary: earliestSafe
      ? {
          boundary: earliestSafe.boundary,
          safe: true,
          checks: earliestSafe.checks,
          offenders: earliestSafe.offenders,
        }
      : null,
    boundary: k,
    fallbackLength: 0,
    replay: null,
    continuation: null,
    warnings: [],
  };

  if (seamless) {
    const tailEncoding = newTokenizer.encodeDetailed(inputBytes.slice(k));
    if (tailEncoding.missing.length > 0) {
      plan.warnings.push(
        `new vocabulary has no id for ${tailEncoding.missing.length} tail symbol(s)`,
      );
    }
    plan.continuation = {
      boundary: k,
      confirmedConsumedIds: consumedIds.slice(),
      newTailIds: tailEncoding.ids.filter((id) => id !== null),
      newTailMissing: tailEncoding.missing,
    };
    return plan;
  }

  // ---- Replay search: largest old consumed-token edge b < k that is both
  //      id-prefix compatible and boundary-stable for every candidate. ----
  /** @type {Array<object>} */
  const edgeEvaluations = [];
  /** @type {object|null} */
  let chosen = null;

  // edges[m] is the byte offset after consuming consumedIds[0..m-1].
  // Walk from the edge closest to k down to 0 so the first feasible edge is
  // the one with the shortest fallback length.
  for (let m = consumedIds.length; m >= 0; m -= 1) {
    const b = edges[m];
    if (b > k) continue; // edges are monotonic; defensive
    if (b === k && m === consumedIds.length) {
      // The current boundary was already evaluated above and failed.
      continue;
    }

    const retainedIds = consumedIds.slice(0, m);
    const prefixEncoding = newTokenizer.encodeDetailed(inputBytes.slice(0, b));
    const prefixMatch = compareIds(retainedIds, prefixEncoding).match;

    const safety = analyzeSuffixCandidates({
      input: inputBytes,
      rules: newTokenizer.rules,
      boundary: b,
      suffixCandidates,
    });

    const replayEncoding = newTokenizer.encodeDetailed(inputBytes.slice(b));
    const embeddable = replayEncoding.missing.length === 0;

    const feasible = prefixMatch && safety.safe && embeddable;
    const evaluation = {
      edgeIndex: m,
      boundary: b,
      retainedIdCount: m,
      retainedIds,
      prefixIdMatch: prefixMatch,
      boundarySafe: safety.safe,
      embeddable,
      feasible,
      safety,
      replayEncoding,
    };
    edgeEvaluations.push(evaluation);
    if (chosen === null && feasible) chosen = evaluation;
  }

  if (chosen === null) {
    // b = 0 with an empty retained prefix is always id-compatible and a
    // boundary at offset 0 can never be crossed; reaching here means the
    // full-input replay region lacks vocabulary ids. Report the full replay
    // anyway with a warning instead of fabricating a plan.
    const fullEncoding = newTokenizer.encodeDetailed(inputBytes);
    chosen = {
      edgeIndex: 0,
      boundary: 0,
      retainedIdCount: 0,
      retainedIds: [],
      prefixIdMatch: true,
      boundarySafe: true,
      embeddable: fullEncoding.missing.length === 0,
      feasible: false,
      safety: null,
      replayEncoding: fullEncoding,
    };
    plan.warnings.push(
      'no fully embeddable rollback edge found; returning full replay with missing vocabulary symbols',
    );
  }

  const fallbackLength = k - chosen.boundary;
  plan.boundary = chosen.boundary;
  plan.fallbackLength = fallbackLength;
  plan.replay = {
    boundary: chosen.boundary,
    fallbackLength,
    shortest: true,
    retainedIds: chosen.retainedIds.slice(),
    rolledBackConsumedIds: consumedIds.slice(chosen.retainedIdCount),
    replayIds: chosen.replayEncoding.ids.filter((id) => id !== null),
    replayMissing: chosen.replayEncoding.missing,
    edgeEvaluations: edgeEvaluations.map((e) => ({
      edgeIndex: e.edgeIndex,
      boundary: e.boundary,
      retainedIdCount: e.retainedIdCount,
      prefixIdMatch: e.prefixIdMatch,
      boundarySafe: e.boundarySafe,
      embeddable: e.embeddable,
      feasible: e.feasible,
      offendingSuffix: selectOffendingSuffix(e.safety, inputBytes, e.boundary),
    })),
    offendingSuffix: currentUnsafeSuffix,
  };
  plan.continuation = {
    boundary: chosen.boundary,
    retainedConsumedIds: chosen.retainedIds.slice(),
    replayOrTailIds: chosen.replayEncoding.ids.filter((id) => id !== null),
    replayMissing: chosen.replayEncoding.missing,
  };

  if (!idCompatibility.match) {
    plan.warnings.push(
      'new vocabulary id sequence on the consumed prefix does not match consumedIds',
    );
  }
  if (!currentSafety.safe) {
    plan.warnings.push('current consumed boundary is crossed by a merge for at least one suffix');
  }

  return plan;
}

export { deepEqualSeq };
