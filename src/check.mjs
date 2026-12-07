// Publication gate.
//
// The same secret type name shares one concrete choice across every record.
// We enumerate every joint assignment of secret choices, compute the public
// observations each assignment produces, and keep the assignments consistent
// with the union of all published layouts. A new release is blocked when it
// would shrink some secret's remaining possibilities to a single choice.

import { createLayoutEngine, exprKey } from './layout.mjs';
import { buildObservationMap, observationMatches } from './observe.mjs';

// ---------------------------------------------------------------------------
// Validation helpers
// ---------------------------------------------------------------------------

function isTypeExpr(v) {
  return typeof v === 'string' || (v !== null && typeof v === 'object' && typeof v.kind === 'string');
}

function* referencedNames(expr) {
  if (typeof expr === 'string') {
    yield expr;
    return;
  }
  if (expr.kind === 'array') {
    yield* referencedNames(expr.element);
  } else if (expr.kind === 'record') {
    for (const f of expr.fields || []) yield* referencedNames(f.type);
  } else if (expr.kind === 'union') {
    for (const m of expr.members || []) yield* referencedNames(m.type);
  }
  // basic expressions reference nothing
}

/** Label used in reports for one concrete candidate choice. */
export function candidateLabel(choice) {
  if (typeof choice === 'string') return choice;
  if (typeof choice.name === 'string') return choice.name;
  return exprKey(choice);
}

function normalizeCandidates(secretName, rawCandidates, lookup) {
  if (!Array.isArray(rawCandidates) || rawCandidates.length === 0) {
    throw new TypeError(`secret ${secretName} needs a non-empty candidates array`);
  }
  const seenKeys = new Set();
  const seenLabels = new Set();
  const out = [];
  let anonymous = 0;
  for (const raw of rawCandidates) {
    if (!isTypeExpr(raw)) {
      throw new TypeError(`secret ${secretName}: candidate must be a type expression`);
    }
    // Keep the original expression as the choice, but key structurally so a
    // named reference and an inline expression of the same shape coincide.
    const resolved = typeof raw === 'string' ? lookup(raw) : raw;
    const key = exprKey(resolved);
    if (seenKeys.has(key)) continue; // structurally identical candidate
    seenKeys.add(key);
    // Named candidates report under their registry name; anonymous ones fall
    // back to an explicit name field or a structural key.
    let label = typeof raw === 'string' ? raw : candidateLabel(raw);
    while (seenLabels.has(label)) {
      anonymous += 1;
      label = `${label}#${anonymous}`;
    }
    seenLabels.add(label);
    out.push({ choice: raw, label, key });
  }
  return out;
}

/**
 * Structural validation: well-formed expressions, resolvable names, unique
 * candidate labels and (when supplied) a truth assignment over real choices.
 */
export function validateSchema({ registry = {}, secrets = {}, truth = null }) {
  const knownNames = new Set([...Object.keys(registry), ...Object.keys(secrets)]);
  const checkExpr = (expr, where) => {
    if (typeof expr === 'string') {
      if (!knownNames.has(expr)) {
        throw new ReferenceError(`${where}: unknown type name ${expr}`);
      }
      return;
    }
    if (expr.kind === 'array') {
      if (!isTypeExpr(expr.element)) throw new TypeError(`${where}: array element missing`);
      checkExpr(expr.element, where);
    } else if (expr.kind === 'record') {
      const names = new Set();
      for (const f of expr.fields || []) {
        if (typeof f.name !== 'string' || names.has(f.name)) {
          throw new TypeError(`${where}: bad or duplicate field name ${f.name}`);
        }
        names.add(f.name);
        checkExpr(f.type, `${where}.${f.name}`);
      }
    } else if (expr.kind === 'union') {
      const names = new Set();
      for (const m of expr.members || []) {
        if (typeof m.name !== 'string' || names.has(m.name)) {
          throw new TypeError(`${where}: bad or duplicate member name ${m.name}`);
        }
        names.add(m.name);
        checkExpr(m.type, `${where}.${m.name}`);
      }
    } else if (expr.kind === 'basic') {
      // size/alignment validated when the layout is built
    } else {
      throw new TypeError(`${where}: unsupported expression ${JSON.stringify(expr && expr.kind)}`);
    }
  };

  for (const [name, expr] of Object.entries(registry)) checkExpr(expr, `registry.${name}`);

  const normalized = {};
  const lookup = (name) => {
    if (Object.hasOwn(registry, name)) return registry[name];
    if (Object.hasOwn(secrets, name)) return name; // a secret referring to another secret
    throw new ReferenceError(`unknown type name ${name}`);
  };
  for (const [name, spec] of Object.entries(secrets)) {
    const candidates = normalizeCandidates(name, spec.candidates, lookup);
    for (const { choice } of candidates) checkExpr(choice, `secret.${name}`);
    normalized[name] = candidates;
  }

  // Re-walk everything now that secrets count as known names too.
  for (const [name, expr] of Object.entries(registry)) {
    for (const ref of referencedNames(expr)) {
      if (!knownNames.has(ref)) throw new ReferenceError(`registry.${name}: unknown type name ${ref}`);
    }
  }
  for (const [name, candidates] of Object.entries(normalized)) {
    for (const { choice } of candidates) {
      for (const ref of referencedNames(choice)) {
        if (!knownNames.has(ref)) throw new ReferenceError(`secret.${name}: unknown type name ${ref}`);
      }
    }
  }

  let normalizedTruth = null;
  if (truth !== null && truth !== undefined) {
    normalizedTruth = {};
    for (const name of Object.keys(normalized)) {
      if (!Object.hasOwn(truth, name)) {
        throw new TypeError(`truth assignment is missing secret ${name}`);
      }
      const truthExpr = truth[name];
      const key = exprKey(typeof truthExpr === 'string' ? lookup(truthExpr) : truthExpr);
      const match = normalized[name].find((c) => c.key === key);
      if (!match) throw new TypeError(`truth for ${name} is not one of its candidates`);
      normalizedTruth[name] = match;
    }
  }
  return { registry, secrets: normalized, truth: normalizedTruth, knownNames };
}

// ---------------------------------------------------------------------------
// Assignment enumeration and lazy evaluation
// ---------------------------------------------------------------------------

function enumerateAssignments(normalizedSecrets) {
  const names = Object.keys(normalizedSecrets).sort();
  const all = [];
  const current = {};
  const walk = (i) => {
    if (i === names.length) {
      all.push({ ...current });
      return;
    }
    const name = names[i];
    for (const candidate of normalizedSecrets[name]) {
      current[name] = candidate;
      walk(i + 1);
    }
  };
  walk(0);
  return { names, assignments: all };
}

function assignmentKey(names, picked) {
  return names.map((n) => `${n}=${picked[n].label}`).join('|');
}

/**
 * Build a cached evaluator. Each joint assignment is built at most once; its
 * observation map is only computed on first demand.
 */
function createEvaluator(registry, normalizedSecrets, recordNames) {
  const { names, assignments } = enumerateAssignments(normalizedSecrets);
  const cache = new Map();

  const evaluate = (picked) => {
    const key = assignmentKey(names, picked);
    const hit = cache.get(key);
    if (hit) return hit;

    const exprAssignment = {};
    const labelAssignment = {};
    for (const n of names) {
      exprAssignment[n] = picked[n].choice;
      labelAssignment[n] = picked[n].label;
    }
    const engine = createLayoutEngine(registry, exprAssignment);
    const observations = buildObservationMap(engine, recordNames);
    const entry = { picked, labels: labelAssignment, observations, engine };
    cache.set(key, entry);
    return entry;
  };

  return { names, assignments, evaluate };
}

function satisfiesAll(evaluated, published) {
  for (const pub of published) {
    const actual = evaluated.observations.get(pub.record);
    if (!actual || !observationMatches(actual, pub)) return false;
  }
  return true;
}

/** All joint assignments whose public observations match every release so far. */
export function findFeasibleAssignments({ registry, secrets, recordNames, published }) {
  const { secrets: normalized } = validateSchema({ registry, secrets });
  const evaluator = createEvaluator(registry, normalized, recordNames);
  const feasible = [];
  for (const picked of evaluator.assignments) {
    const evaluated = evaluator.evaluate(picked);
    if (satisfiesAll(evaluated, published)) feasible.push(evaluated);
  }
  return { evaluator, feasible, secretNames: evaluator.names };
}

// ---------------------------------------------------------------------------
// Truth-derived publications and input normalization
// ---------------------------------------------------------------------------

/** Build the observation list that real firmware would publish for records. */
export function deriveObservations({ registry, secrets, truth = null, records }) {
  const { secrets: normalized, truth: normalizedTruth } = validateSchema({ registry, secrets, truth });
  const exprAssignment = {};
  for (const [name, candidate] of Object.entries(normalizedTruth || {})) {
    exprAssignment[name] = candidate.choice;
  }
  const engine = createLayoutEngine(registry, exprAssignment);
  return buildObservationMap(engine, records);
}

function normalizeReleaseList(release) {
  return (release || []).map((entry) =>
    typeof entry === 'string'
      ? { record: entry }
      : { record: entry.record, size: entry.size, offsets: entry.offsets },
  );
}

function ensureRecords(knownNames, published, release) {
  for (const item of [...published, ...release]) {
    if (!knownNames.has(item.record)) {
      throw new ReferenceError(`unknown record referenced by publication: ${item.record}`);
    }
    if (!Array.isArray(item.offsets)) {
      throw new TypeError(`published layout for ${item.record} needs an offsets array`);
    }
  }
  return [...new Set([...published.map((p) => p.record), ...release.map((r) => r.record)])].sort();
}

// ---------------------------------------------------------------------------
// Excluding observation sets ("witnesses")
// ---------------------------------------------------------------------------

function atomsOf(releaseList) {
  const atoms = [];
  for (const item of releaseList) {
    atoms.push({ record: item.record, kind: 'size' });
    for (const off of item.offsets) {
      atoms.push({ record: item.record, kind: 'offset', path: off.path });
    }
  }
  return atoms;
}

function atomValue(evaluated, atom) {
  const obs = evaluated.observations.get(atom.record);
  if (!obs) return { missing: true };
  if (atom.kind === 'size') return { value: obs.size };
  const found = obs.offsets.find((o) => o.path === atom.path);
  return found ? { value: found.offset } : { missing: true };
}

function atomHolds(evaluated, atom, actual) {
  const v = atomValue(evaluated, atom);
  if (actual.missing) return v.missing === true;
  return !v.missing && v.value === actual.value;
}

function describeAtom(actualObservationMap, atom, actual) {
  const base = { record: atom.record, kind: atom.kind };
  if (atom.kind === 'offset') base.path = atom.path;
  if (!actual.missing) base.value = actual.value;
  return base;
}

function* combinations(list, size) {
  const n = list.length;
  const idx = Array.from({ length: size }, (_, i) => i);
  while (true) {
    yield idx.map((i) => list[i]);
    let k = size - 1;
    while (k >= 0 && idx[k] === n - size + k) k -= 1;
    if (k < 0) return;
    idx[k] += 1;
    for (let j = k + 1; j < size; j += 1) idx[j] = idx[j - 1] + 1;
  }
}

/**
 * Find a minimal subset of the new release's observations that rules out
 * every assignment in `altFeasible` (the surviving assignments using one of
 * the secret's alternative choices).
 */
function findWitness({ altFeasible, releaseObservations, actualMap }) {
  const atoms = atomsOf(releaseObservations);
  const actualValues = atoms.map((atom) => atomValue(
    { observations: actualMap },
    atom,
  ));

  const excludes = (subset, subsetIdx) =>
    altFeasible.every((evaluated) =>
      subset.some((atom, j) => !atomHolds(evaluated, atom, actualValues[subsetIdx[j]])),
    );

  // Smallest subsets first; the synthetic cases stay well below brute-force
  // limits, and a greedy reduction is the fallback for larger observation sets.
  for (let size = 1; size <= atoms.length; size += 1) {
    for (const subset of combinations(atoms, size)) {
      const subsetIdx = subset.map((atom) => atoms.indexOf(atom));
      if (excludes(subset, subsetIdx)) {
        return subset.map((atom, j) =>
          describeAtom(actualMap, atom, actualValues[subsetIdx[j]]),
        );
      }
    }
  }

  // Fallback (theoretically unreachable): greedy shrink of the whole set.
  let working = atoms.map((atom, i) => ({ atom, i }));
  let changed = true;
  while (changed) {
    changed = false;
    for (let k = 0; k < working.length; k += 1) {
      const trial = working.filter((_, j) => j !== k);
      const subset = trial.map((t) => t.atom);
      const subsetIdx = trial.map((t) => t.i);
      if (excludes(subset, subsetIdx)) {
        working = trial;
        changed = true;
        break;
      }
    }
  }
  return working.map(({ atom, i }) => describeAtom(actualMap, atom, actualValues[i]));
}

// ---------------------------------------------------------------------------
// Main entry point
// ---------------------------------------------------------------------------

/**
 * Decide whether `release` may be published on top of `published`.
 *
 * Inputs
 *   registry   named record/union/basic/array type expressions
 *   secrets    { name: { candidates: [typeExpr, ...] } }
 *   published  [{ record, size, offsets: [{ path, offset }] }]
 *   release    same shape, or plain record names when `truth` is supplied
 *   truth      optional real assignment; required to expand plain-name releases
 *
 * Result
 *   { status, possibleChoices, previouslyPossibleChoices, determined,
 *     feasibleAssignmentCount, infeasible? , reasons? }
 */
export function releaseCheck({ registry = {}, secrets = {}, published = [], release = [], truth = null }) {
  const normalized = validateSchema({ registry, secrets, truth });
  const releaseList = normalizeReleaseList(release);

  // Expand plain-name / truth-flagged releases using the real assignment.
  const expandedRelease = [];
  if (releaseList.some((r) => !Object.hasOwn(r, 'size'))) {
    const hasSecrets = Object.keys(normalized.secrets).length > 0;
    if (hasSecrets && !normalized.truth) {
      throw new TypeError('truth assignment is required when release entries are record names');
    }
    const needNames = releaseList
      .filter((r) => r.size === undefined)
      .map((r) => r.record);
    const derived = deriveObservations({
      registry,
      secrets,
      truth,
      records: [...new Set(needNames)],
    });
    for (const item of releaseList) {
      expandedRelease.push(item.size === undefined ? derived.get(item.record) : item);
    }
  } else {
    expandedRelease.push(...releaseList);
  }

  const recordNames = ensureRecords(normalized.knownNames, published, expandedRelease);

  const evaluator = createEvaluator(registry, normalized.secrets, recordNames);

  const evaluatePicked = (picked) => evaluator.evaluate(picked);
  const priorFeasible = evaluator.assignments
    .map(evaluatePicked)
    .filter((evaluated) => satisfiesAll(evaluated, published));

  if (priorFeasible.length === 0) {
    return {
      status: 'impossible',
      reasons: ['no secret assignment is consistent with the already published layouts'],
      possibleChoices: Object.fromEntries(
        Object.keys(normalized.secrets).map((n) => [n, []]),
      ),
      previouslyPossibleChoices: Object.fromEntries(
        Object.keys(normalized.secrets).map((n) => [n, []]),
      ),
      determined: [],
      feasibleAssignmentCount: 0,
    };
  }

  const combinedFeasible = priorFeasible.filter((evaluated) =>
    satisfiesAll(evaluated, expandedRelease),
  );

  const choiceSet = (feasible, secretName) => [
    ...new Set(feasible.map((e) => e.labels[secretName])),
  ].sort();

  const previouslyPossibleChoices = Object.fromEntries(
    Object.keys(normalized.secrets).map((n) => [n, choiceSet(priorFeasible, n)]),
  );
  const possibleChoices = Object.fromEntries(
    Object.keys(normalized.secrets).map((n) => [
      n,
      combinedFeasible.length === 0 ? [] : choiceSet(combinedFeasible, n),
    ]),
  );

  if (combinedFeasible.length === 0) {
    return {
      status: 'impossible',
      reasons: ['the new layout contradicts the already published layouts; no joint assignment survives the union'],
      possibleChoices,
      previouslyPossibleChoices,
      determined: [],
      feasibleAssignmentCount: 0,
    };
  }

  const determined = [];
  for (const secretName of Object.keys(normalized.secrets).sort()) {
    const before = previouslyPossibleChoices[secretName];
    const after = possibleChoices[secretName];
    if (before.length > 1 && after.length === 1) {
      const choice = after[0];
      const actualEvaluation = combinedFeasible.find(
        (e) => e.labels[secretName] === choice,
      );
      const altFeasible = priorFeasible.filter(
        (e) => e.labels[secretName] !== choice,
      );
      const witnesses = [];
      for (const alt of before.filter((label) => label !== choice)) {
        const altOnly = altFeasible.filter((e) => e.labels[secretName] === alt);
        const observations = findWitness({
          altFeasible: altOnly,
          releaseObservations: expandedRelease,
          actualMap: actualEvaluation.observations,
        });
        witnesses.push({ excludes: alt, observations });
      }
      determined.push({ secret: secretName, choice, witnesses });
    }
  }

  return {
    status: determined.length > 0 ? 'blocked' : 'allowed',
    possibleChoices,
    previouslyPossibleChoices,
    determined,
    feasibleAssignmentCount: combinedFeasible.length,
  };
}
