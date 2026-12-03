// Patch application engine.
//
// applyPatch(base, patch, schema) -> newMessage (pure; inputs are never mutated)
//
// Patch shape:
//   { mask: string[], values?: Record<pathString, unknown> }
// A mask path whose exact string is absent from `values` is a DELETE.
// An own `values[path] === null` is an explicit null and is stored iff the
// schema at that address permits null.
//
// Structural rules (whole-patch rejection):
//   - path syntax / mask shape errors
//   - exact duplicate mask strings
//   - canonical address collision after escaping (KEY_COLLISION)
//   - ancestor/descendant paths listed together (PARENT_CHILD)
//   - paths not addressable in the schema, or schema value violations
//
// Oneof semantics (branch-keyed representation):
//   message.choice = { text: { ... } }  // exactly one branch key active
// A set reaching into branch B (at the branch root or below) activates B and
// clears every sibling branch in the same oneof node. Operations execute in
// mask order, so two branches addressed by one patch resolve last-write-wins.

import { PatchError, ERROR_CODES as C } from './errors.js';
import { analyzeMask } from './path.js';
import { resolvePath, validateValue } from './schema.js';

function isPlainObject(value) {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return false;
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function setOwn(target, key, value) {
  // defineProperty (rather than assignment) so adversarial keys such as
  // "__proto__" become ordinary own data properties.
  Object.defineProperty(target, key, {
    value,
    writable: true,
    enumerable: true,
    configurable: true,
  });
}

function deleteOwn(target, key) {
  delete target[key];
}

function segmentKey(seg) {
  return seg.t === 'x' ? String(seg.n) : seg.n;
}

function childSchema(sn, seg) {
  if (sn.kind === 'record') {
    if (seg.t === 'x') return sn.extensions.get(seg.n) ?? { kind: 'any', nullable: true };
    return sn.fields[seg.n];
  }
  if (sn.kind === 'map') return sn.value;
  if (sn.kind === 'oneof') return sn.branches[seg.n];
  return null;
}

function activateOneof(oneofNode, oneofSchema, activeBranch) {
  for (const branch of Object.keys(oneofSchema.branches)) {
    if (branch !== activeBranch && Object.hasOwn(oneofNode, branch)) {
      deleteOwn(oneofNode, branch);
    }
  }
}

/**
 * Assign the final leaf value. `sn` is the schema of the container node.
 */
function assignLeaf(node, sn, seg, value) {
  const key = segmentKey(seg);
  if (sn.kind === 'oneof') {
    // Setting the whole branch record (or a value at the branch segment).
    setOwn(node, key, value);
    activateOneof(node, sn, seg.n);
    return;
  }
  setOwn(node, key, value);
}

/**
 * Recursive set walk. `sn` is the schema of `node`; `segs` is non-empty and
 * is relative to `node`.
 */
function setAt(node, sn, segs, value, rawPath) {
  const seg = segs[0];
  const rest = segs.slice(1);

  if (rest.length === 0) {
    assignLeaf(node, sn, seg, value);
    return;
  }

  const childSn = childSchema(sn, seg);
  if (!childSn) {
    throw new PatchError(C.PATH_TOO_DEEP, `Path ${JSON.stringify(rawPath)} cannot descend here`, { path: rawPath });
  }
  const key = segmentKey(seg);
  let child = node[key];
  if (child === undefined || child === null) {
    child = {};
    setOwn(node, key, child);
  } else if (!isPlainObject(child)) {
    throw new PatchError(
      C.SCHEMA_VIOLATION,
      `Path ${JSON.stringify(rawPath)}: existing value at ${JSON.stringify(key)} is not a container object`,
      { path: rawPath },
    );
  }
  setAt(child, childSn, rest, value, rawPath);

  if (sn.kind === 'oneof') {
    activateOneof(node, sn, seg.n);
  }
}

function deleteLeaf(node, sn, seg) {
  const key = segmentKey(seg);
  deleteOwn(node, key);
}

function deleteAt(node, sn, segs, rawPath) {
  const seg = segs[0];
  const rest = segs.slice(1);
  const key = segmentKey(seg);

  if (rest.length === 0) {
    deleteLeaf(node, sn, seg);
    return;
  }

  const childSn = childSchema(sn, seg);
  if (!childSn) return;
  const child = node[key];
  if (child === undefined || child === null) return; // already absent: delete is idempotent
  if (!isPlainObject(child)) {
    // Intermediate is a scalar: the deeper path cannot exist; treat the
    // deletion as a no-op rather than throwing for an idempotent delete.
    return;
  }
  deleteAt(child, childSn, rest, rawPath);
}

/**
 * Validate and normalize the patch envelope and mask.
 * @returns {{ mask: string[], values: Record<string, unknown>, parsed: Seg[][] }}
 */
export function normalizePatch(patch) {
  if (!isPlainObject(patch)) {
    throw new PatchError(C.PATCH_NOT_OBJECT, 'Patch must be a plain object { mask, values? }');
  }
  const { mask, values } = patch;
  const { parsed } = analyzeMask(mask);

  let valueMap = {};
  if (values !== undefined) {
    if (!isPlainObject(values)) {
      throw new PatchError(C.VALUES_NOT_OBJECT, 'Patch "values" must be a plain object keyed by mask path');
    }
    valueMap = values;
    const maskSet = new Set(mask);
    for (const key of Object.keys(valueMap)) {
      if (!maskSet.has(key)) {
        throw new PatchError(
          C.VALUE_WITHOUT_MASK,
          `values key ${JSON.stringify(key)} is not listed in patch mask`,
          { path: key },
        );
      }
    }
  }
  return { mask, values: valueMap, parsed };
}

/**
 * Apply a patch to a base message and return a new message.
 *
 * @param {object} base current message (must be a plain record object or null/undefined)
 * @param {{ mask: string[], values?: Record<string, unknown> }} patch
 * @param {{ root: object }} schema result of defineSchema(...)
 * @returns {object} updated message
 */
export function applyPatch(base, patch, schema) {
  if (!schema || !schema.root) {
    throw new PatchError(C.SCHEMA_VIOLATION, 'applyPatch requires a schema created by defineSchema');
  }
  const { mask, values, parsed } = normalizePatch(patch);

  if (base !== undefined && base !== null && !isPlainObject(base)) {
    throw new PatchError(C.BASE_INVALID, 'Base message must be a plain record object (or null/undefined)');
  }

  // Schema-addressability pre-check for every masked path so that a bad path
  // fails before any result is produced.
  const terminalNodes = new Array(mask.length);
  for (let i = 0; i < mask.length; i += 1) {
    terminalNodes[i] = resolvePath(parsed[i], schema.root, mask[i]);
  }

  // Pure: work on a deep clone; the caller's base and patch are never mutated.
  const root = structuredClone(base === undefined || base === null ? {} : base);

  for (let i = 0; i < mask.length; i += 1) {
    const rawPath = mask[i];
    const segs = parsed[i];
    const hasValue = Object.hasOwn(values, rawPath);

    if (!hasValue) {
      deleteAt(root, schema.root, segs, rawPath);
      continue;
    }

    const rawValue = values[rawPath];
    const value = validateValue(terminalNodes[i], rawValue, rawPath);
    const clonedValue = structuredClone(value);
    setAt(root, schema.root, segs, clonedValue, rawPath);
  }

  return root;
}

/**
 * Run one relative operation on an already-materialized container value.
 * Used by the patch composer to fold cross-patch overlaps with the exact same
 * oneof/escape semantics as ordinary application.
 *
 * @param {object|undefined} rootValue value at the ancestor schema node
 * @param {object} sn normalized schema node at that ancestor address
 * @param {Seg[]} relSegs segments relative to the ancestor
 * @param {{ kind: 'set', value?: unknown } | { kind: 'del' }} op
 * @returns {object} the (possibly new) container value
 */
export function applyRelativeOp(rootValue, sn, relSegs, op) {
  let root = rootValue;
  if (root === undefined || root === null) root = {};
  if (!isPlainObject(root)) {
    // Folding starts from a concrete patch value which is always an object at
    // a container address; defensive normalization otherwise.
    root = {};
  }
  if (op.kind === 'del') {
    deleteAt(root, sn, relSegs, '$compose');
  } else {
    setAt(root, sn, relSegs, structuredClone(op.value), '$compose');
  }
  return root;
}
