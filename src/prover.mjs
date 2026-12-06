// Honest prover / transcript generator for the sum-check protocol.
//
// Statement:  C = sum_{b in {0,1}^n} P(b_1,...,b_n) in F_p.
//
// Round i (1-based, variable v_i in agreed order), with previous challenges
// r_1..r_{i-1} fixed, the prover sends
//
//   g_i(X) = sum_{b_{i+1},...,b_n in {0,1}}
//              P(r_1,...,r_{i-1}, X, b_{i+1},...,b_n)
//
// computed exactly by enumerating the remaining Boolean assignments and
// symbolically evaluating the +/* AST into a univariate coefficient array.
// The verifier-facing invariant g_i(0)+g_i(1) = C_{i-1} holds by regrouping
// the Boolean cube. The new claim is C_i = g_i(r_i); after the last round
// C_n = P(r_1,...,r_n), which the final anchor checks directly.

import { createSpec, SpecError, TRANSCRIPT_FORMAT, TRANSCRIPT_VERSION } from './spec.mjs';
import { evalExpression, symbolicUnivariate } from './expression.mjs';
import {
  evalPoly,
  mod,
  normalizePoly,
  polyAdd,
  polyDegree,
} from './field.mjs';
import { createSeededChallengeSource } from './challenges.mjs';

// Deterministic default seed so that `generateTranscript(spec)` is fully
// replayable without any external randomness. Callers may pass a fresh seed
// (e.g. randomSeed()), fixed challenges, or a custom challenge source.
const DEFAULT_SEED = 'finite-field-sumcheck-default-seed-v1';

// The enumeration prover is intended for the agreed *small* parameter regime.
// Guard against accidental 2^n blow-ups while keeping the library dependency
// free and the mathematics transparent.
const MAX_ENUMERATED_TAIL = 22;

export class ProverError extends Error {
  constructor(message, code = 'PROVER_ERROR') {
    super(message);
    this.name = 'ProverError';
    this.code = code;
  }
}

/**
 * Compute the true claimed sum C = Σ_{b∈{0,1}^n} P(b) mod p by exhaustive
 * enumeration of the Boolean cube (the trusted reference computation).
 */
export function computeClaim(specInput) {
  const spec = createSpec(specInput);
  const { prime: p, variables, expression } = spec;
  const n = variables.length;
  if (n > MAX_ENUMERATED_TAIL) {
    throw new ProverError(
      `computeClaim enumerates 2^${n} assignments; limit is ${2 ** MAX_ENUMERATED_TAIL}`,
      'TOO_MANY_VARIABLES',
    );
  }
  const env = {};
  let sum = 0;
  const assignments = 1 << n;
  for (let mask = 0; mask < assignments; mask += 1) {
    for (let j = 0; j < n; j += 1) {
      env[variables[j]] = (mask >> j) & 1;
    }
    sum = (sum + evalExpression(expression, env, p)) % p;
  }
  return sum;
}

/**
 * Build the round-i univariate polynomial g_i(X) (0-based `roundIndex`) as a
 * canonical ascending coefficient array over F_p. `previousChallenges` must
 * contain exactly roundIndex field elements for the earlier variables.
 */
export function computeRoundPolynomial(specInput, roundIndex, previousChallenges = []) {
  const spec = createSpec(specInput);
  const { prime: p, variables, expression } = spec;
  const i = roundIndex;
  if (!Number.isInteger(i) || i < 0 || i >= variables.length) {
    throw new RangeError(`roundIndex must be in [0, ${variables.length - 1}]`);
  }
  const prev = previousChallenges ?? [];
  if (prev.length !== i) {
    throw new RangeError(`round ${i + 1} expects ${i} previous challenges, got ${prev.length}`);
  }

  const target = variables[i];
  const later = variables.slice(i + 1);
  if (later.length > MAX_ENUMERATED_TAIL) {
    throw new ProverError(
      `round ${i + 1} would enumerate 2^${later.length} tail assignments; limit exceeded`,
      'TOO_MANY_VARIABLES',
    );
  }

  let acc = [0]; // zero polynomial
  const tailAssignments = 1 << later.length;
  const env = {};
  for (let j = 0; j < i; j += 1) {
    env[variables[j]] = mod(prev[j], p);
  }
  for (let mask = 0; mask < tailAssignments; mask += 1) {
    for (let k = 0; k < later.length; k += 1) {
      env[later[k]] = (mask >> k) & 1;
    }
    const piece = symbolicUnivariate(expression, target, env, p);
    acc = polyAdd(acc, piece, p);
  }
  return normalizePoly(acc, p);
}

function resolveChallengeSource(spec, options, n) {
  const p = spec.prime;
  if (Array.isArray(options.challenges)) {
    if (options.challenges.length !== n) {
      throw new ProverError(
        `options.challenges has ${options.challenges.length} entries but spec has ${n} variables`,
        'BAD_CHALLENGES',
      );
    }
    const fixed = options.challenges.map((c) => {
      if (typeof c !== 'number' || !Number.isSafeInteger(c)) {
        throw new ProverError('challenges must be safe integers', 'BAD_CHALLENGES');
      }
      return mod(c, p);
    });
    return {
      source: (i) => fixed[i],
      policy: { type: 'fixed', challenges: fixed },
    };
  }
  if (typeof options.challengeSource === 'function') {
    return {
      source: (i) => {
        const value = options.challengeSource(i, {
          roundIndex: i,
          round: i + 1,
          spec,
          claim: options.claim === undefined ? undefined : mod(options.claim, p),
        });
        if (typeof value !== 'number' || !Number.isSafeInteger(value)) {
          throw new ProverError('custom challengeSource must return a safe integer', 'BAD_CHALLENGE');
        }
        return mod(value, p);
      },
      policy: { type: 'custom-source' },
    };
  }
  const seed = options.seed === undefined ? DEFAULT_SEED : String(options.seed);
  const stream = createSeededChallengeSource({
    prime: p,
    seed,
    specHash: spec.specHash,
  });
  return {
    source: (i) => stream(i),
    policy: { type: 'seeded', algorithm: 'sha256-field-v1', seed },
  };
}

/**
 * Run the full honest protocol and return an ordered, JSON-serializable
 * transcript.
 *
 * Options:
 *   claim            : override the initial claimed sum (default: the exact
 *                      reference sum). Overriding is intended for negative
 *                      fixtures; the recorded endpoint check then fails and
 *                      verification rejects at the first bad step.
 *   seed             : deterministic seed for the hash challenge stream
 *                      (default: a fixed library seed => reproducible output).
 *   challenges       : explicit per-round challenge vector (tests / fixtures).
 *   challengeSource  : function (roundIndex, context) => field integer.
 */
export function generateTranscript(specInput, options = {}) {
  const spec = createSpec(specInput);
  const p = spec.prime;
  const n = spec.variables.length;

  const claim = options.claim === undefined ? computeClaim(spec) : mod(options.claim, p);
  const { source: challengeAt, policy: challengePolicy } = resolveChallengeSource(spec, options, n);

  // The canonical ordered step log. `seq` is both recorded and equal to the
  // array index in a well-formed transcript; the verifier enforces this.
  const steps = [];
  let seq = 0;
  steps.push({ kind: 'claim', seq, claim });
  seq = 1;

  const challenges = [];
  const rounds = [];
  let currentClaim = claim;

  for (let i = 0; i < n; i += 1) {
    const round = i + 1;
    const variable = spec.variables[i];
    const degreeBound = spec.degreeBounds[i];

    const coefficients = computeRoundPolynomial(spec, i, challenges);
    const degree = polyDegree(coefficients);
    if (degree > degreeBound) {
      throw new ProverError(
        `round ${round} polynomial in ${variable} has degree ${degree} but the agreed bound is ${degreeBound}; the public expression exceeds the agreed per-variable degree cap`,
        'DEGREE_BOUND_EXCEEDED',
      );
    }

    const endpoint0 = evalPoly(coefficients, 0, p);
    const endpoint1 = evalPoly(coefficients, 1, p);
    const endpointSum = mod(endpoint0 + endpoint1, p);
    const endpointOk = endpointSum === currentClaim;

    const polynomialStep = {
      kind: 'polynomial',
      seq,
      round,
      variable,
      degreeBound,
      coefficients,
    };
    seq += 1;
    const endpointCheckStep = {
      kind: 'endpoint-check',
      seq,
      round,
      endpoint0,
      endpoint1,
      endpointSum,
      expectedClaim: currentClaim,
      ok: endpointOk,
    };
    seq += 1;
    steps.push(polynomialStep, endpointCheckStep);

    const challenge = challengeAt(i);
    if (!Number.isInteger(challenge) || challenge < 0 || challenge >= p) {
      throw new ProverError(`challenge for round ${round} is not a canonical F_p element`, 'BAD_CHALLENGE');
    }
    challenges.push(challenge);
    const challengeStep = { kind: 'challenge', seq, round, value: challenge };
    seq += 1;

    const claimAfter = evalPoly(coefficients, challenge, p);
    const claimUpdateStep = { kind: 'claim-update', seq, round, claim: claimAfter };
    seq += 1;
    steps.push(challengeStep, claimUpdateStep);

    rounds.push({
      round,
      variable,
      degreeBound,
      polynomial: coefficients,
      endpoint: {
        endpoint0,
        endpoint1,
        endpointSum,
        expectedClaim: currentClaim,
        ok: endpointOk,
      },
      challenge,
      claimBefore: currentClaim,
      claimAfter,
    });

    currentClaim = claimAfter;
  }

  // Final anchor: directly substitute the full challenge vector into the
  // original public expression (not merely into the last round polynomial).
  const finalEnv = {};
  spec.variables.forEach((name, i) => {
    finalEnv[name] = challenges[i] ?? 0;
  });
  const expressionValue = evalExpression(spec.expression, finalEnv, p);
  const anchorOk = expressionValue === currentClaim;

  const finalAnchorStep = {
    kind: 'final-anchor',
    seq,
    round: n,
    challenges: [...challenges],
    expressionValue,
    claim: currentClaim,
    ok: anchorOk,
  };
  steps.push(finalAnchorStep);
  seq += 1;

  return {
    format: TRANSCRIPT_FORMAT,
    version: TRANSCRIPT_VERSION,
    spec,
    claim,
    challengePolicy,
    steps,
    // Convenience view; verification is defined solely by `steps`.
    rounds,
  };
}

export { SpecError };
