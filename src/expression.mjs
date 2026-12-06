// The public polynomial is represented as a small expression AST built only
// from addition and multiplication over F_p, plus field constants and named
// variables. This module provides:
//   - E.const / E.var / E.add / E.mul  : constructors
//   - normalizeExpression              : validate + canonicalize a spec AST
//   - evalExpression                   : evaluate at a variable environment
//   - symbolicUnivariate               : partially evaluate everything except
//                                        one target variable into a univariate
//                                        coefficient array (the prover's round
//                                        polynomial building block).

import { addMod, mod, polyAdd, polyMul, normalizePoly } from './field.mjs';

export const NODE_KINDS = Object.freeze(['const', 'var', 'add', 'mul']);

/** Expression builders. All values are plain JSON-safe objects. */
export const E = {
  /** Field constant; any safe integer (including negatives) is reduced mod p. */
  const: (value) => {
    if (typeof value !== 'number' || !Number.isSafeInteger(value)) {
      throw new TypeError('E.const requires a safe integer');
    }
    return { kind: 'const', value };
  },
  /** Named variable; the name must be one of the agreed variable order. */
  var: (name) => {
    if (typeof name !== 'string' || name.length === 0) {
      throw new TypeError('E.var requires a non-empty name string');
    }
    return { kind: 'var', name };
  },
  /** Sum of one or more expressions. */
  add: (...args) => ({ kind: 'add', args: assertArgs(args, 'add') }),
  /** Product of one or more expressions. */
  mul: (...args) => ({ kind: 'mul', args: assertArgs(args, 'mul') }),
};

function assertArgs(args, kind) {
  if (args.length < 1) {
    throw new TypeError(`E.${kind} requires at least one argument`);
  }
  for (const a of args) {
    if (!a || typeof a !== 'object' || typeof a.kind !== 'string') {
      throw new TypeError(`E.${kind} arguments must be expression nodes`);
    }
  }
  return args;
}

export class ExpressionError extends Error {
  constructor(message) {
    super(message);
    this.name = 'ExpressionError';
    this.code = 'EXPRESSION_INVALID';
  }
}

/**
 * Validate an AST against the agreed variable list and return a canonical
 * copy whose constants are reduced to [0, p-1].
 */
export function normalizeExpression(node, variables, p, path = '$') {
  if (!node || typeof node !== 'object' || Array.isArray(node)) {
    throw new ExpressionError(`${path}: expression node must be an object`);
  }
  switch (node.kind) {
    case 'const': {
      const v = node.value;
      if (typeof v !== 'number' || !Number.isSafeInteger(v)) {
        throw new ExpressionError(`${path}: const.value must be a safe integer`);
      }
      return { kind: 'const', value: mod(v, p) };
    }
    case 'var': {
      if (typeof node.name !== 'string' || !variables.includes(node.name)) {
        throw new ExpressionError(
          `${path}: unknown variable ${JSON.stringify(node.name)}; agreed order is ${JSON.stringify(variables)}`,
        );
      }
      return { kind: 'var', name: node.name };
    }
    case 'add':
    case 'mul': {
      if (!Array.isArray(node.args) || node.args.length < 1) {
        throw new ExpressionError(`${path}: ${node.kind}.args must be a non-empty array`);
      }
      return {
        kind: node.kind,
        args: node.args.map((child, i) =>
          normalizeExpression(child, variables, p, `${path}.args[${i}]`),
        ),
      };
    }
    default:
      throw new ExpressionError(`${path}: unknown expression kind ${JSON.stringify(node.kind)}`);
  }
}

/** Evaluate a normalized (or raw) AST under `env` (name -> residue integer). */
export function evalExpression(node, env, p) {
  switch (node.kind) {
    case 'const':
      return mod(node.value, p);
    case 'var': {
      if (!Object.prototype.hasOwnProperty.call(env, node.name)) {
        throw new ExpressionError(`variable ${node.name} has no value in environment`);
      }
      return mod(env[node.name], p);
    }
    case 'add':
      return node.args.reduce(
        (acc, child) => addMod(acc, evalExpression(child, env, p), p),
        0,
      );
    case 'mul':
      return node.args.reduce(
        (acc, child) =>
          Number((BigInt(acc) * BigInt(evalExpression(child, env, p))) % BigInt(p)),
        1,
      );
    default:
      throw new ExpressionError(`unknown expression kind ${JSON.stringify(node.kind)}`);
  }
}

/**
 * Symbolically evaluate the AST as a univariate polynomial in `target`.
 * Every other variable must already be bound in `env` to a field element
 * (earlier rounds' challenges or a later Boolean assignment). Returns a
 * canonical ascending coefficient array over F_p.
 */
export function symbolicUnivariate(node, target, env, p) {
  switch (node.kind) {
    case 'const':
      return normalizePoly([mod(node.value, p)], p);
    case 'var': {
      if (node.name === target) {
        return normalizePoly([0, 1], p); // X
      }
      if (!Object.prototype.hasOwnProperty.call(env, node.name)) {
        throw new ExpressionError(`variable ${node.name} is unbound while symbolizing ${target}`);
      }
      return normalizePoly([mod(env[node.name], p)], p);
    }
    case 'add':
      return node.args
        .map((child) => symbolicUnivariate(child, target, env, p))
        .reduce((acc, poly) => polyAdd(acc, poly, p), [0]);
    case 'mul':
      return node.args
        .map((child) => symbolicUnivariate(child, target, env, p))
        .reduce((acc, poly) => polyMul(acc, poly, p), [1]);
    default:
      throw new ExpressionError(`unknown expression kind ${JSON.stringify(node.kind)}`);
  }
}
