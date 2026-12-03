// Schema description for versioned service-bus messages.
//
// Supported node kinds:
//   scalar  { type: 'string'|'number'|'boolean', nullable?: boolean, enum?: unknown[] }
//   record  { type: 'record' | kind: 'record', fields: { name: Spec }, extensions?: { [num]: Spec } }
//   map     { type: 'map' | kind: 'map', value: Spec }   -- string-keyed map
//   oneof   { type: 'oneof' | kind: 'oneof', branches: { name: RecordSpec } }
//
// Numbered extension fields are plain numeric-keyed properties on a record
// (e.g. message[101]). They may optionally declare a schema by number;
// undeclared numbers are opaque and preserved verbatim by applyPatch.

import { PatchError, ERROR_CODES as C } from './errors.js';

const SCALAR_TYPES = new Set(['string', 'number', 'boolean']);

function normalizeSpec(spec, context = 'schema') {
  if (spec === null || typeof spec !== 'object' || Array.isArray(spec)) {
    throw new PatchError(C.SCHEMA_VIOLATION, `Invalid schema node at ${context}: expected an object`);
  }
  const kind = spec.kind || spec.type || (spec.fields && typeof spec.fields === 'object' ? 'record' : undefined);
  const nullable = spec.nullable === true;

  if (SCALAR_TYPES.has(kind)) {
    const node = { kind: 'scalar', type: kind, nullable };
    if (Array.isArray(spec.enum)) node.enum = spec.enum;
    return node;
  }

  if (kind === 'record') {
    if (!spec.fields || typeof spec.fields !== 'object') {
      throw new PatchError(C.SCHEMA_VIOLATION, `Record schema at ${context} requires a "fields" object`);
    }
    const fields = {};
    for (const [name, child] of Object.entries(spec.fields)) {
      fields[name] = normalizeSpec(child, `${context}.fields.${name}`);
    }
    const extensions = normalizeExtensions(spec.extensions, context);
    return { kind: 'record', fields, extensions, nullable };
  }

  if (kind === 'map') {
    if (!spec.value) {
      throw new PatchError(C.SCHEMA_VIOLATION, `Map schema at ${context} requires a "value" spec`);
    }
    return { kind: 'map', value: normalizeSpec(spec.value, `${context}.value`), nullable };
  }

  if (kind === 'oneof') {
    if (!spec.branches || typeof spec.branches !== 'object') {
      throw new PatchError(C.SCHEMA_VIOLATION, `Oneof schema at ${context} requires a "branches" object`);
    }
    const branches = {};
    for (const [name, branchSpec] of Object.entries(spec.branches)) {
      const normalized = normalizeSpec(branchSpec, `${context}.branches.${name}`);
      if (normalized.kind !== 'record') {
        throw new PatchError(
          C.SCHEMA_VIOLATION,
          `Oneof branch "${name}" at ${context} must be a record schema`,
        );
      }
      branches[name] = normalized;
    }
    return { kind: 'oneof', branches, nullable };
  }

  throw new PatchError(
    C.SCHEMA_VIOLATION,
    `Unknown schema kind ${JSON.stringify(kind)} at ${context} ` +
      '(expected string/number/boolean/record/map/oneof)',
  );
}

function normalizeExtensions(ext, context) {
  const out = new Map();
  if (ext === undefined || ext === null) return out;
  if (typeof ext !== 'object' || Array.isArray(ext)) {
    throw new PatchError(C.SCHEMA_VIOLATION, `extensions at ${context} must be an object keyed by field number`);
  }
  for (const [key, spec] of Object.entries(ext)) {
    const num = Number(key);
    if (!Number.isInteger(num) || num <= 0) {
      throw new PatchError(C.SCHEMA_VIOLATION, `Extension key ${JSON.stringify(key)} at ${context} must be a positive integer`);
    }
    out.set(num, normalizeSpec(spec, `${context}.extensions.${key}`));
  }
  return out;
}

/**
 * Build a normalized schema.
 * @param {{ name?: string, fields: Record<string, object>, extensions?: Record<string|number, object> }} definition
 */
export function defineSchema(definition) {
  if (!definition || typeof definition !== 'object' || Array.isArray(definition)) {
    throw new PatchError(C.SCHEMA_VIOLATION, 'defineSchema expects a schema definition object');
  }
  const root = normalizeSpec(
    { type: 'record', fields: definition.fields ?? {}, extensions: definition.extensions },
    definition.name ? `schema ${definition.name}` : 'schema',
  );
  return Object.freeze({
    name: definition.name ?? null,
    root,
    /** @returns {string} */
    describe() {
      return this.name ? `Schema<${this.name}>` : 'Schema';
    },
  });
}

/**
 * Resolve a canonical segment list against a schema node.
 * Returns the schema node at the addressed terminal.
 * Throws PATH_UNKNOWN / PATH_TOO_DEEP for unaddressable paths.
 *
 * @param {import('./path.js').Seg[]} segs
 * @param {object} node normalized schema node
 * @param {string} [rawPath]
 * @returns {object} terminal schema node
 */
export function resolvePath(segs, node, rawPath = '') {
  let current = node;
  for (let i = 0; i < segs.length; i += 1) {
    const seg = segs[i];
    if (current.kind === 'record') {
      if (seg.t === 'x') {
        // Numbered extensions are always addressable; an undeclared number
        // resolves to an opaque-any node.
        current = current.extensions.get(seg.n) ?? ANY_NODE;
        continue;
      }
      const field = current.fields[seg.n];
      if (!field) {
        throw new PatchError(
          C.PATH_UNKNOWN,
          `Path ${JSON.stringify(rawPath)}: ${JSON.stringify(seg.n)} is not a declared record field`,
          { path: rawPath, details: { segmentIndex: i, segment: seg } },
        );
      }
      current = field;
      continue;
    }
    if (current.kind === 'map') {
      if (seg.t === 'x') {
        throw new PatchError(C.PATH_UNKNOWN, `Path ${JSON.stringify(rawPath)}: extension segment cannot index a map`, {
          path: rawPath,
          details: { segmentIndex: i },
        });
      }
      current = current.value;
      continue;
    }
    if (current.kind === 'oneof') {
      if (seg.t === 'x' || !current.branches[seg.n]) {
        throw new PatchError(
          C.PATH_UNKNOWN,
          `Path ${JSON.stringify(rawPath)}: ${seg.t === 'n' ? JSON.stringify(seg.n) : '#' + seg.n} ` +
            `is not a branch of the oneof`,
          { path: rawPath, details: { segmentIndex: i } },
        );
      }
      current = current.branches[seg.n];
      continue;
    }
    // scalar terminal but more segments remain
    throw new PatchError(
      C.PATH_TOO_DEEP,
      `Path ${JSON.stringify(rawPath)}: cannot descend into scalar field at segment ${i}`,
      { path: rawPath, details: { segmentIndex: i } },
    );
  }
  return current;
}

const ANY_NODE = Object.freeze({ kind: 'any', nullable: true });

function isPlainObject(value) {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return false;
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

/**
 * Validate a patch-supplied value against a normalized schema node.
 * Returns the value (validation only; callers clone before storing).
 */
export function validateValue(node, value, rawPath = '$') {
  if (node === ANY_NODE || node.kind === 'any') return value;

  if (value === null) {
    if (node.nullable) return null;
    throw new PatchError(
      C.SCHEMA_VIOLATION,
      `Explicit null at ${JSON.stringify(rawPath)} is not allowed by schema (field is not nullable)`,
      { path: rawPath },
    );
  }
  if (value === undefined) {
    throw new PatchError(C.SCHEMA_VIOLATION, `Value at ${JSON.stringify(rawPath)} is undefined; use a missing values key for deletion`, {
      path: rawPath,
    });
  }

  switch (node.kind) {
    case 'scalar': {
      const ok =
        (node.type === 'string' && typeof value === 'string') ||
        (node.type === 'number' && typeof value === 'number' && Number.isFinite(value)) ||
        (node.type === 'boolean' && typeof value === 'boolean');
      if (!ok) {
        throw new PatchError(
          C.SCHEMA_VIOLATION,
          `Value at ${JSON.stringify(rawPath)} must be ${node.type}, got ${describe(value)}`,
          { path: rawPath, details: { expected: node.type, actual: typeof value } },
        );
      }
      if (node.enum && !node.enum.some((allowed) => Object.is(allowed, value))) {
        throw new PatchError(
          C.SCHEMA_VIOLATION,
          `Value at ${JSON.stringify(rawPath)} ${JSON.stringify(value)} is not one of ${node.enum.map(String).join(' | ')}`,
          { path: rawPath },
        );
      }
      return value;
    }
    case 'record': {
      if (!isPlainObject(value)) {
        throw new PatchError(C.SCHEMA_VIOLATION, `Value at ${JSON.stringify(rawPath)} must be a record object`, {
          path: rawPath,
        });
      }
      for (const [key, childValue] of Object.entries(value)) {
        if (/^\d+$/.test(key)) {
          const extNode = node.extensions.get(Number(key));
          if (extNode) validateValue(extNode, childValue, `${rawPath}.#${key}`);
          // undeclared numbered extension: opaque, accepted
        } else {
          const fieldNode = node.fields[key];
          if (!fieldNode) {
            throw new PatchError(
              C.SCHEMA_VIOLATION,
              `Value at ${JSON.stringify(rawPath)} contains unknown field ${JSON.stringify(key)}`,
              { path: rawPath, details: { field: key } },
            );
          }
          validateValue(fieldNode, childValue, `${rawPath}.${key}`);
        }
      }
      return value;
    }
    case 'map': {
      if (!isPlainObject(value)) {
        throw new PatchError(C.SCHEMA_VIOLATION, `Value at ${JSON.stringify(rawPath)} must be a map object`, {
          path: rawPath,
        });
      }
      for (const [key, childValue] of Object.entries(value)) {
        validateValue(node.value, childValue, `${rawPath}["${key}"]`);
      }
      return value;
    }
    case 'oneof': {
      if (!isPlainObject(value)) {
        throw new PatchError(C.SCHEMA_VIOLATION, `Value at ${JSON.stringify(rawPath)} must be a oneof branch object`, {
          path: rawPath,
        });
      }
      const branches = Object.keys(value);
      const known = branches.filter((b) => Object.hasOwn(node.branches, b));
      const unknown = branches.filter((b) => !Object.hasOwn(node.branches, b));
      if (unknown.length > 0) {
        throw new PatchError(
          C.SCHEMA_VIOLATION,
          `Oneof value at ${JSON.stringify(rawPath)} has unknown branch ${JSON.stringify(unknown[0])}`,
          { path: rawPath, details: { branch: unknown[0] } },
        );
      }
      if (known.length > 1) {
        throw new PatchError(
          C.SCHEMA_VIOLATION,
          `Oneof at ${JSON.stringify(rawPath)} may contain at most one branch, got ${known.join(', ')}`,
          { path: rawPath, details: { branches: known } },
        );
      }
      for (const branch of known) {
        validateValue(node.branches[branch], value[branch], `${rawPath}.${branch}`);
      }
      return value;
    }
    case 'any':
      return value;
    default:
      throw new PatchError(C.SCHEMA_VIOLATION, `Cannot validate against unknown node kind ${node.kind}`);
  }
}

function describe(value) {
  if (value === null) return 'null';
  if (Array.isArray(value)) return 'array';
  return typeof value;
}
