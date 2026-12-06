// The agreed public specification of a sum-check instance:
//   - prime          : the small prime p defining F_p
//   - variables      : the agreed variable order [v_1, ..., v_n]
//   - degreeBounds   : per-variable upper degree d_i (a single number applies
//                      to every variable; an array gives one bound per variable)
//   - expression     : the public polynomial built only from + and *
//
// createSpec validates the agreement, canonicalizes it and computes a
// specHash that binds every transcript to exactly this agreement.

import { hashCanonical } from './canonical.mjs';
import { isPrime } from './field.mjs';
import { normalizeExpression } from './expression.mjs';

export const TRANSCRIPT_FORMAT = 'finite-field-sumcheck-transcript';
export const TRANSCRIPT_VERSION = 1;
export const SPEC_FORMAT = 'finite-field-sumcheck-spec-v1';

const NAME_RE = /^[A-Za-z_$][A-Za-z0-9_$]*$/;

export class SpecError extends Error {
  constructor(message, code = 'SPEC_INVALID') {
    super(message);
    this.name = 'SpecError';
    this.code = code;
  }
}

/**
 * Validate and normalize a raw spec. Accepts an already-normalized spec too
 * (normalization is idempotent and yields the same specHash).
 */
export function createSpec(input) {
  if (!input || typeof input !== 'object' || Array.isArray(input)) {
    throw new SpecError('spec must be a plain object');
  }
  const { prime, variables, degreeBounds, expression } = input;

  if (!Number.isInteger(prime) || prime < 2) {
    throw new SpecError('spec.prime must be an integer >= 2');
  }
  if (!isPrime(prime)) {
    throw new SpecError(`spec.prime=${prime} is not a prime number`);
  }

  if (!Array.isArray(variables)) {
    throw new SpecError('spec.variables must be an array of variable names');
  }
  for (const name of variables) {
    if (typeof name !== 'string' || !NAME_RE.test(name)) {
      throw new SpecError(
        `variable name ${JSON.stringify(name)} must match ${String(NAME_RE)}`,
      );
    }
  }
  if (new Set(variables).size !== variables.length) {
    throw new SpecError('spec.variables must contain unique names');
  }

  let bounds;
  if (typeof degreeBounds === 'number') {
    if (!Number.isInteger(degreeBounds) || degreeBounds < 0) {
      throw new SpecError('spec.degreeBounds as a number must be an integer >= 0');
    }
    bounds = variables.map(() => degreeBounds);
  } else if (Array.isArray(degreeBounds)) {
    if (degreeBounds.length !== variables.length) {
      throw new SpecError(
        `spec.degreeBounds length ${degreeBounds.length} does not match variables length ${variables.length}`,
      );
    }
    bounds = degreeBounds.map((d) => {
      if (!Number.isInteger(d) || d < 0) {
        throw new SpecError('every degree bound must be an integer >= 0');
      }
      return d;
    });
  } else {
    throw new SpecError('spec.degreeBounds must be a number or an array of numbers');
  }

  const normalizedExpression = normalizeExpression(expression, variables, prime);

  const core = {
    format: SPEC_FORMAT,
    prime,
    variables: [...variables],
    degreeBounds: bounds,
    expression: normalizedExpression,
  };
  const specHash = hashCanonical(core);

  return { ...core, specHash };
}

/** Convenience: number of variables (rounds). */
export function variableCount(spec) {
  return spec.variables.length;
}
