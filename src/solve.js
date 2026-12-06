// Replacement planning solver.
//
// Pipeline for one request:
//   1. Normalize the tokenized body, the original line-end targets, the name
//      occurrence sets and the public candidate pseudonyms.
//   2. Enumerate EVERY injective assignment of candidates to names (each name
//      gets one pseudonym used at all of its occurrences; distinct names get
//      distinct pseudonyms).
//   3. For each assignment, substitute the body and run the contextual greedy
//      layout, then check that the laid line-end token indices equal the
//      original manuscript line ends for EVERY line (last line included) and
//      that every line is within the measure.
//   4. Among feasible assignments pick the minimum total replacement
//      character count (occurrence-weighted by default; mapping-weighted
//      available via options.costMode). Ties resolve by lexicographic
//      candidate-index tuple, so the result is deterministic.
//   5. Attach per-line width credentials and a manifest.

import { createHash } from 'node:crypto';
import { codePoints, normalizeMetrics, stableStringify } from './metrics.js';
import { layoutLines, lineEndIndices, normalizeBody } from './layout.js';
import { buildManifest, verifyLineReceipt } from './credentials.js';

export const PLAN_VERSION = 1;

export class NoFeasiblePlanError extends Error {
  constructor(result) {
    super(
      'No assignment of distinct candidate pseudonyms reproduces every original line end ' +
        '(including the last line) within the given line width and break rules.',
    );
    this.name = 'NoFeasiblePlanError';
    this.result = result;
  }
}

function countCodePoints(s) {
  return codePoints(s).length;
}

/**
 * Resolve the required original line ends.
 *
 * `originalLineEnds` is an array of INCLUSIVE, zero-based body token indices:
 * the last logical token of each original manuscript line. The final entry must
 * be the last body token (the last line is checked explicitly).
 *
 * Alternatively `originalLines` may be given as an array of token-index arrays;
 * the last index of each line is used.
 */
export function normalizeTargets(request, tokenCount) {
  let ends;
  if (request.originalLineEnds != null) {
    if (!Array.isArray(request.originalLineEnds)) {
      throw new TypeError('originalLineEnds must be an array of integer token indices');
    }
    ends = request.originalLineEnds.map((entry, i) => {
      const n = Number(entry);
      if (!Number.isInteger(n)) {
        throw new Error(`originalLineEnds[${i}] = ${JSON.stringify(entry)} is not an integer`);
      }
      return n;
    });
  } else if (Array.isArray(request.originalLines)) {
    ends = request.originalLines.map((line, i) => {
      if (!Array.isArray(line) || line.length === 0) {
        throw new Error(`originalLines[${i}] must be a non-empty array of token indices`);
      }
      const n = Number(line[line.length - 1]);
      if (!Number.isInteger(n)) {
        throw new Error(`originalLines[${i}] last entry must be an integer token index`);
      }
      return n;
    });
  } else {
    throw new Error('Provide `originalLineEnds` (inclusive token indices) or `originalLines`.');
  }

  if (ends.length === 0) throw new Error('The original manuscript has no lines.');
  for (let i = 0; i < ends.length; i += 1) {
    if (ends[i] < 0 || ends[i] >= tokenCount) {
      throw new Error(
        `original line end #${i} = ${ends[i]} is outside the body token range [0, ${tokenCount - 1}]`,
      );
    }
    if (i > 0 && ends[i] <= ends[i - 1]) {
      throw new Error(
        `originalLineEnds must be strictly increasing; entries #${i - 1} and #${i} are ${ends[i - 1]} and ${ends[i]}`,
      );
    }
  }
  if (ends[ends.length - 1] !== tokenCount - 1) {
    throw new Error(
      `The last original line must end at the final token index ${tokenCount - 1}; ` +
        `got ${ends[ends.length - 1]}. The last line is checked too.`,
    );
  }
  return ends;
}

/** Resolve each proper name's occurrence token indices. */
export function normalizeNames(names, tokens) {
  if (!Array.isArray(names) || names.length === 0) {
    throw new TypeError('names must be a non-empty array of { id, text, occurrences? }');
  }
  const seenIds = new Set();
  const claimed = new Map();
  return names.map((spec, j) => {
    if (spec == null || typeof spec !== 'object') {
      throw new TypeError(`names[${j}] must be an object`);
    }
    const id = spec.id == null ? `name-${j}` : String(spec.id);
    if (seenIds.has(id)) throw new Error(`Duplicate proper-name id ${JSON.stringify(id)}`);
    seenIds.add(id);
    const text = spec.text == null ? null : String(spec.text);

    let occurrences;
    if (Array.isArray(spec.occurrences)) {
      occurrences = spec.occurrences.map((entry, k) => {
        const n = Number(entry);
        if (!Number.isInteger(n)) {
          throw new Error(`names[${j}].occurrences[${k}] = ${JSON.stringify(entry)} is not an integer`);
        }
        if (n < 0 || n >= tokens.length) {
          throw new Error(`name ${id}: occurrence index ${n} is outside [0, ${tokens.length - 1}]`);
        }
        if (text != null && tokens[n].text !== text) {
          throw new Error(
            `name ${id}: occurrence #${n} has surface text ${JSON.stringify(tokens[n].text)} ` +
              `but name text is ${JSON.stringify(text)}`,
          );
        }
        return n;
      });
    } else {
      occurrences = tokens
        .map((_, i) => i)
        .filter((i) => tokens[i].nameId === id || (text != null && tokens[i].text === text));
    }

    if (occurrences.length === 0) {
      throw new Error(`Proper name ${JSON.stringify(id)} (text=${JSON.stringify(text)}) has no occurrences in the body`);
    }
    occurrences = [...new Set(occurrences)].sort((a, b) => a - b);

    for (const oi of occurrences) {
      if (claimed.has(oi)) {
        throw new Error(
          `Body token #${oi} is an occurrence of both name ${JSON.stringify(claimed.get(oi))} and ${JSON.stringify(id)}`,
        );
      }
      claimed.set(oi, id);
    }
    return { id, text, occurrences };
  });
}

/** Normalize the public candidate pseudonym pool. */
export function normalizeCandidates(candidates, nameCount) {
  if (!Array.isArray(candidates) || candidates.length === 0) {
    throw new TypeError('candidates must be a non-empty array of pseudonym strings');
  }
  const list = candidates.map((c, i) => {
    if (typeof c !== 'string') {
      throw new TypeError(`candidates[${i}] must be a string`);
    }
    if (c.length === 0) throw new Error(`candidates[${i}] is empty`);
    if (/\s/u.test(c)) {
      throw new Error(
        `Candidate pseudonym ${JSON.stringify(c)} contains whitespace; a pseudonym replaces one logical word and must be a single token`,
      );
    }
    return c;
  });
  const distinct = new Set(list).size;
  if (distinct < nameCount) {
    throw new Error(
      `Need at least ${nameCount} distinct candidate pseudonyms for ${nameCount} names; received ${distinct} distinct strings`,
    );
  }
  return list;
}

function normalizeLayoutRules(request) {
  const rules = request.layout ?? request.breakRules ?? {};
  if (rules == null || typeof rules !== 'object') {
    throw new TypeError('layout rules must be an object with lineWidth');
  }
  const lineWidth = Number(rules.lineWidth);
  if (!Number.isFinite(lineWidth) || lineWidth <= 0) {
    throw new Error('layout.lineWidth must be a positive number in metric units');
  }
  const longWordPolicy = rules.longWordPolicy ?? 'overflow';
  if (longWordPolicy !== 'overflow' && longWordPolicy !== 'throw') {
    throw new Error(`Unsupported longWordPolicy ${JSON.stringify(longWordPolicy)}`);
  }
  return {
    lineWidth,
    longWordPolicy,
    breakBetween: typeof rules.breakBetween === 'function' ? rules.breakBetween : undefined,
  };
}

/** Enumerate all injective assignments: yield candidate-index tuples of length k. */
export function* enumerateAssignments(nameCount, candidateCount) {
  const used = new Array(candidateCount).fill(false);
  const assignment = new Array(nameCount);
  function* recurse(depth) {
    if (depth === nameCount) {
      yield assignment.slice();
      return;
    }
    for (let c = 0; c < candidateCount; c += 1) {
      if (used[c]) continue;
      used[c] = true;
      assignment[depth] = c;
      yield* recurse(depth + 1);
      used[c] = false;
    }
  }
  yield* recurse(0);
}

function compareSchemes(a, b, costMode) {
  const ca = costMode === 'mapping' ? a.mappingCost : a.cost;
  const cb = costMode === 'mapping' ? b.mappingCost : b.cost;
  if (ca !== cb) return ca - cb;
  for (let j = 0; j < a.assignment.length; j += 1) {
    if (a.assignment[j] !== b.assignment[j]) return a.assignment[j] - b.assignment[j];
  }
  return 0;
}

function evaluateAssignment(assignment, ctx) {
  const { tokens, names, candidates, metrics, rules, targets, costMode } = ctx;
  const rendered = tokens.map((t) => t.text);
  const pseudonyms = assignment.map((ci) => candidates[ci]);

  names.forEach((name, j) => {
    const p = pseudonyms[j];
    for (const oi of name.occurrences) rendered[oi] = p;
  });

  const receipts = layoutLines(tokens, rendered, metrics, rules);
  const ends = lineEndIndices(receipts);
  const alignmentMatches = targets.reduce((acc, target, i) => acc + (ends[i] === target ? 1 : 0), 0);
  const aligned = ends.length === targets.length && ends.every((e, i) => e === targets[i]);
  const allFit = receipts.every((r) => r.fits);

  const cost = names.reduce(
    (sum, name, j) => sum + name.occurrences.length * countCodePoints(pseudonyms[j]),
    0,
  );
  const mappingCost = names.reduce(
    (sum, _name, j) => sum + countCodePoints(pseudonyms[j]),
    0,
  );

  return {
    assignment: assignment.slice(),
    pseudonyms,
    rendered,
    receipts,
    ends,
    aligned,
    allFit,
    alignmentMatches,
    feasible: aligned && allFit,
    cost,
    mappingCost,
    costMode,
  };
}

function buildAlignment(targets, receipts, tokens, rendered) {
  return targets.map((targetEnd, lineIndex) => {
    const receipt = receipts[lineIndex];
    const laidEnd = receipt ? receipt.tokenIndices[receipt.tokenIndices.length - 1] : null;
    const targetToken = tokens[targetEnd];
    const laidToken = laidEnd == null ? null : tokens[laidEnd];
    return {
      lineIndex,
      originalEndTokenIndex: targetEnd,
      originalEndTokenId: targetToken ? targetToken.id : null,
      originalEndSurface: targetToken ? targetToken.text : null,
      laidEndTokenIndex: laidEnd,
      laidEndTokenId: laidToken ? laidToken.id : null,
      laidEndSurface: laidEnd == null ? null : rendered[laidEnd],
      laidLineTokenIndices: receipt ? [...receipt.tokenIndices] : null,
      sameLogicalWord: laidEnd === targetEnd,
      fits: receipt ? receipt.fits : false,
      width: receipt ? receipt.width : null,
      slack: receipt ? receipt.slack : null,
    };
  });
}

function schemeSummary(ev) {
  return {
    assignment: ev.assignment.slice(),
    pseudonyms: ev.pseudonyms.slice(),
    lineEnds: ev.ends.slice(),
    aligned: ev.aligned,
    allLinesFit: ev.allFit,
    feasible: ev.feasible,
    alignmentMatches: ev.alignmentMatches,
    cost: ev.cost,
    mappingCost: ev.mappingCost,
    lineWidths: ev.receipts.map((r) => r.width),
  };
}

function buildDiagnostics(evaluations, targets, maxItems) {
  const ranked = evaluations
    .map(schemeSummary)
    .sort((a, b) => {
      if (b.alignmentMatches !== a.alignmentMatches) return b.alignmentMatches - a.alignmentMatches;
      if (a.allLinesFit !== b.allLinesFit) return a.allLinesFit ? -1 : 1;
      return compareSchemes(
        { assignment: a.assignment, cost: a.cost, mappingCost: a.mappingCost },
        { assignment: b.assignment, cost: b.cost, mappingCost: b.mappingCost },
        'occurrences',
      );
    })
    .slice(0, maxItems);
  return {
    message:
      'No assignment satisfies all original line ends. Inspect `closestSchemes` (ordered by ' +
      'number of matching line ends) and relax lineWidth, candidates or break rules.',
    targetLineEnds: [...targets],
    closestSchemes: ranked,
  };
}

/**
 * Plan the stand-in typesetting. Never throws for an infeasible problem; the
 * returned `ok` flag reports feasibility. Invalid input throws TypeError/Error.
 */
export function planSubstitution(request = {}) {
  if (request == null || typeof request !== 'object') {
    throw new TypeError('planSubstitution requires a request object');
  }
  const options = request.options ?? {};
  const costMode = options.costMode === 'mapping' ? 'mapping' : 'occurrences';
  const maxAlternatives = Number.isInteger(options.maxAlternatives) ? options.maxAlternatives : 50;
  const maxEnumerations = Number.isFinite(options.maxEnumerations) ? options.maxEnumerations : Infinity;

  const tokens = normalizeBody(request.body);
  if (tokens.length === 0) throw new Error('body must contain at least one token');
  const metrics = normalizeMetrics(request.metrics);
  const rules = normalizeLayoutRules(request);
  const targets = normalizeTargets(request, tokens.length);
  const names = normalizeNames(request.names, tokens);
  const candidates = normalizeCandidates(request.candidates, names.length);

  const tokenOwner = new Map();
  for (const name of names) {
    for (const oi of name.occurrences) tokenOwner.set(oi, name.id);
  }

  const ctx = { tokens, names, candidates, metrics, rules, targets, costMode };

  const evaluations = [];
  let assignmentsEvaluated = 0;
  for (const assignment of enumerateAssignments(names.length, candidates.length)) {
    assignmentsEvaluated += 1;
    if (assignmentsEvaluated > maxEnumerations) {
      throw new Error(
        `Enumeration exceeded options.maxEnumerations=${maxEnumerations}; reduce the candidate pool or name count`,
      );
    }
    evaluations.push(evaluateAssignment(assignment, ctx));
  }

  const feasibleSchemes = evaluations
    .filter((ev) => ev.feasible)
    .sort((a, b) => compareSchemes(a, b, costMode));

  const best = feasibleSchemes[0] ?? null;

  const search = {
    objective:
      costMode === 'mapping'
        ? 'sum of pseudonym character counts (one per name)'
        : 'total replacement characters across all occurrences',
    costMode,
    tieBreak: 'lexicographic order of candidate-index tuples',
    assignmentsEvaluated,
    feasibleAssignmentCount: feasibleSchemes.length,
    candidatePermutationCount: assignmentsEvaluated,
  };

  if (!best) {
    return {
      ok: false,
      version: PLAN_VERSION,
      input: {
        tokenCount: tokens.length,
        nameCount: names.length,
        candidateCount: candidates.length,
        lineWidth: rules.lineWidth,
        targetLineEnds: targets,
      },
      assignment: [],
      body: tokens.map((t, i) => ({
        index: i,
        id: t.id,
        originalText: t.text,
        renderedText: t.text,
        replaced: false,
        nameId: tokenOwner.get(i) ?? null,
      })),
      fictionalText: null,
      lines: [],
      alignment: buildAlignment(targets, [], tokens, tokens.map((t) => t.text)),
      manifest: null,
      cost: null,
      alternatives: [],
      search,
      diagnostics: buildDiagnostics(evaluations, targets, Math.max(1, maxAlternatives)),
    };
  }

  const assignmentView = names.map((name, j) => {
    const pseudonym = best.pseudonyms[j];
    const chars = countCodePoints(pseudonym);
    return {
      nameId: name.id,
      nameText: name.text,
      candidateIndex: best.assignment[j],
      pseudonym,
      pseudonymCharacters: chars,
      occurrences: name.occurrences.slice(),
      occurrenceCount: name.occurrences.length,
      replacementCharacters: name.occurrences.length * chars,
    };
  });

  const bodyView = tokens.map((t, i) => ({
    index: i,
    id: t.id,
    originalText: t.text,
    renderedText: best.rendered[i],
    replaced: best.rendered[i] !== t.text,
    nameId: tokenOwner.get(i) ?? null,
  }));

  const alignment = buildAlignment(targets, best.receipts, tokens, best.rendered);
  const manifest = buildManifest(best.receipts);
  const fictionalText = best.receipts.map((r) => r.rendered).join('\n');

  return {
    ok: true,
    version: PLAN_VERSION,
    input: {
      tokenCount: tokens.length,
      nameCount: names.length,
      candidateCount: candidates.length,
      lineWidth: rules.lineWidth,
      longWordPolicy: rules.longWordPolicy,
      targetLineEnds: targets,
    },
    cost: {
      objective: search.objective,
      costMode,
      totalReplacementChars: best.cost,
      mappingReplacementChars: best.mappingCost,
      selectedCost: costMode === 'mapping' ? best.mappingCost : best.cost,
      byName: assignmentView.map((a) => ({
        nameId: a.nameId,
        pseudonym: a.pseudonym,
        occurrenceCount: a.occurrenceCount,
        pseudonymCharacters: a.pseudonymCharacters,
        replacementCharacters: a.replacementCharacters,
      })),
    },
    assignment: assignmentView,
    body: bodyView,
    fictionalText,
    lines: best.receipts,
    alignment,
    manifest,
    alternatives: feasibleSchemes.slice(1, Math.max(1, maxAlternatives) + 1).map(schemeSummary),
    search,
    diagnostics: [],
  };
}

/** Run planSubstitution and throw NoFeasiblePlanError when no scheme works. */
export function requireFeasiblePlan(request) {
  const result = planSubstitution(request);
  if (!result.ok) throw new NoFeasiblePlanError(result);
  return result;
}

/** Verify every line credential and the manifest digest of a returned plan. */
export function verifyPlanCredentials(plan, metrics) {
  if (!plan || !Array.isArray(plan.lines)) {
    throw new TypeError('verifyPlanCredentials expects a plan result');
  }
  const lineChecks = plan.lines.map((receipt) => verifyLineReceipt(receipt, metrics));
  const manifestPayload = {
    v: 1,
    kind: 'standin-line-manifest',
    lineCount: plan.lines.length,
    lines: plan.lines.map((r) => ({
      lineIndex: r.lineIndex,
      tokenIndices: [...r.tokenIndices],
      width: r.width,
      fits: r.fits,
      digest: r.credential.digest,
    })),
  };
  const canonical = stableStringify(manifestPayload);
  const manifestDigest = createHash('sha256').update(canonical, 'utf8').digest('hex');
  const manifestOk = plan.manifest?.digest === manifestDigest;
  const allLinesOk = lineChecks.every((c) => c.ok);
  return { ok: allLinesOk && manifestOk, manifestOk, allLinesOk, lineChecks };
}
