// Patch composition and synthesis.
//
// composePatches(first, second, schema?)
//   Static composition: returns a single valid patch C such that applying C
//   once is equivalent to applying `first` then `second` for the ordinary
//   path-operation algebra (scalars, nested records, string maps, numbered
//   extensions). Overlapping addresses across the two patches are folded with
//   the same schema-aware walk used by applyPatch, so ancestor/descendant
//   overlaps collapse correctly (later writes win; deletes subsume writes).
//
//   Oneof branch switching is stateful by nature: a branch write clears the
//   sibling branch that is currently active. When two patches interleave
//   branch activation in ways that depend on the exact old branch / ordering,
//   the spec allows keeping the two-step flow. For an exact, base-bound
//   composition use composePatchesForBase(first, second, base, schema), which
//   replays both patches on the known base and synthesizes an exact mask patch
//   with diffMessages.

import { PatchError, ERROR_CODES as C } from './errors.js';
import { canonicalKey, encodePath, isPrefix, parsePath } from './path.js';
import { applyPatch, applyRelativeOp, normalizePatch } from './apply.js';
import { resolvePath } from './schema.js';

/** @typedef {{ segs: Seg[], kind: 'set', value: unknown } | { segs: Seg[], kind: 'del' }} Op */

function patchToOps(patch) {
  const { mask, values, parsed } = normalizePatch(patch);
  return mask.map((raw, i) => {
    const segs = parsed[i];
    if (Object.hasOwn(values, raw)) return { segs, kind: 'set', value: values[raw] };
    return { segs, kind: 'del' };
  });
}

function sameOp(a, b) {
  return canonicalKey(a.segs) === canonicalKey(b.segs);
}

/** Combine two ops at the SAME canonical address; the later op wins. */
function combineSame(earlier, later) {
  if (later.kind === 'del') return { segs: later.segs, kind: 'del' };
  return { segs: later.segs, kind: 'set', value: later.value };
}

/** Generic (schema-less) relative merge into a plain value tree. */
function genericRelative(rootValue, relSegs, op) {
  let root = rootValue !== undefined && rootValue !== null && typeof rootValue === 'object' ? rootValue : {};
  let node = root;
  for (let i = 0; i < relSegs.length; i += 1) {
    const seg = relSegs[i];
    const key = seg.t === 'x' ? String(seg.n) : seg.n;
    const last = i === relSegs.length - 1;
    if (last) {
      if (op.kind === 'del') delete node[key];
      else Object.defineProperty(node, key, {
        value: op.value,
        writable: true,
        enumerable: true,
        configurable: true,
      });
    } else {
      if (node[key] === undefined || node[key] === null || typeof node[key] !== 'object') {
        const child = {};
        Object.defineProperty(node, key, { value: child, writable: true, enumerable: true, configurable: true });
        node = child;
      } else {
        node = node[key];
      }
    }
  }
  return root;
}

/**
 * Fold a later descendant op into an existing ancestor terminal entry.
 * Mutates `entry` and returns nothing; the caller repositions the entry.
 */
function foldDescendant(entry, incoming, schema) {
  const rel = incoming.segs.slice(entry.segs.length);

  if (entry.kind === 'del') {
    if (incoming.kind === 'del') {
      // Delete of an already-deleted subtree: ancestor delete dominates.
      return;
    }
    // Delete ancestor then set a descendant: net effect is a freshly built
    // subtree rooted at the ancestor address.
    if (schema) {
      const sn = resolvePath(entry.segs, schema.root, encodePath(entry.segs));
      entry.value = applyRelativeOp(undefined, sn, rel, incoming);
    } else {
      entry.value = genericRelative(undefined, rel, incoming);
    }
    entry.kind = 'set';
    return;
  }

  // entry is SET with a concrete ancestor value.
  const baseValue = structuredClone(entry.value);
  let merged;
  if (schema) {
    const sn = resolvePath(entry.segs, schema.root, encodePath(entry.segs));
    merged = applyRelativeOp(baseValue, sn, rel, incoming);
  } else {
    merged = genericRelative(baseValue, rel, incoming);
  }
  entry.value = merged;
}

/**
 * Compose two patches statically.
 * @param {object} first patch applied first
 * @param {object} second patch applied second
 * @param {{ root: object }} [schema] optional schema (recommended for oneof/map folding)
 * @returns {{ mask: string[], values: Record<string, unknown> }}
 */
export function composePatches(first, second, schema) {
  if (!first || typeof first !== 'object') {
    throw new PatchError(C.COMPOSE_INVALID_PATCH, 'composePatches: first patch must be an object');
  }
  if (!second || typeof second !== 'object') {
    throw new PatchError(C.COMPOSE_INVALID_PATCH, 'composePatches: second patch must be an object');
  }

  const ops = [...patchToOps(first), ...patchToOps(second)];
  /** @type {Op[]} */
  const out = [];

  for (const op of ops) {
    let sameIdx = -1;
    let ancestorIdx = -1;
    const descendantIdxs = [];

    for (let k = 0; k < out.length; k += 1) {
      const existing = out[k];
      if (sameOp(existing, op)) {
        sameIdx = k;
      } else if (isPrefix(existing.segs, op.segs)) {
        ancestorIdx = k; // existing ancestor terminal, new op is deeper
      } else if (isPrefix(op.segs, existing.segs)) {
        descendantIdxs.push(k); // new op is an ancestor of existing terminals
      }
    }

    if (sameIdx !== -1) {
      const merged = combineSame(out[sameIdx], op);
      out.splice(sameIdx, 1);
      out.push(merged); // latest event timing wins ordering
      continue;
    }

    if (ancestorIdx !== -1) {
      const entry = out[ancestorIdx];
      foldDescendant(entry, op, schema);
      // The folded entry now carries the newest operation's effect; move it
      // to the end so replay ordering matches the original sequence as closely
      // as the conflict-free mask allows.
      out.splice(ancestorIdx, 1);
      out.push(entry);
      continue;
    }

    if (descendantIdxs.length > 0) {
      // New ancestor op (later) replaces every earlier descendant terminal.
      const remove = new Set(descendantIdxs);
      const kept = out.filter((_, k) => !remove.has(k));
      kept.push({ segs: op.segs, kind: op.kind, value: op.value });
      out.length = 0;
      out.push(...kept);
      continue;
    }

    out.push({ segs: op.segs, kind: op.kind, value: op.value });
  }

  const mask = out.map((op) => encodePath(op.segs));
  /** @type {Record<string, unknown>} */
  const values = {};
  for (const op of out) {
    if (op.kind === 'set') values[encodePath(op.segs)] = structuredClone(op.value);
  }
  return { mask, values };
}

function deepEqualJson(a, b) {
  if (Object.is(a, b)) return true;
  if (a === null || b === null || typeof a !== 'object' || typeof b !== 'object') return false;
  if (Array.isArray(a) || Array.isArray(b)) {
    if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false;
    return a.every((item, i) => deepEqualJson(item, b[i]));
  }
  const ak = Object.keys(a);
  const bk = Object.keys(b);
  if (ak.length !== bk.length) return false;
  const bSet = new Set(bk);
  return ak.every((k) => bSet.has(k) && deepEqualJson(a[k], b[k]));
}

function presence(v) {
  if (v === undefined) return 'absent';
  if (v === null) return 'null';
  return 'value';
}

/**
 * Schema-guided structural diff between two messages. Produces a valid mask
 * patch (leaf-only paths, no parent/child pairs) whose application to
 * `before` yields `after` exactly.
 *
 * @param {object} before
 * @param {object} after
 * @param {{ root: object }} schema
 * @returns {{ mask: string[], values: Record<string, unknown> }}
 */
export function diffMessages(before, after, schema) {
  if (!schema || !schema.root) {
    throw new PatchError(C.SCHEMA_VIOLATION, 'diffMessages requires a schema');
  }
  /** @type {Op[]} */
  const ops = [];

  const pushSet = (segs, value) => ops.push({ segs, kind: 'set', value });
  const pushDel = (segs) => ops.push({ segs, kind: 'del' });

  const diffNode = (b, a, sn, segs) => {
    const pb = presence(b);
    const pa = presence(a);
    if (pb !== pa) {
      if (pa === 'absent') pushDel(segs);
      else pushSet(segs, a); // includes explicit null
      return;
    }
    if (pb === 'null') return;
    if (sn.kind === 'any') {
      if (!deepEqualJson(b, a)) pushSet(segs, a);
      return;
    }
    if (typeof b !== 'object' || typeof a !== 'object') {
      if (!deepEqualJson(b, a)) pushSet(segs, a);
      return;
    }

    if (sn.kind === 'record') {
      const keySet = new Set(Object.keys(sn.fields));
      for (const k of Object.keys(b)) if (/^\d+$/.test(k)) keySet.add(k);
      for (const k of Object.keys(a)) if (/^\d+$/.test(k)) keySet.add(k);
      for (const key of keySet) {
        const isExt = /^\d+$/.test(key);
        const seg = isExt ? { t: 'x', n: Number(key) } : { t: 'n', n: key };
        if (!isExt && !Object.hasOwn(sn.fields, key)) continue; // unknown named fields are not schema-addressed
        const childSn = isExt ? sn.extensions.get(seg.n) ?? { kind: 'any', nullable: true } : sn.fields[key];
        diffNode(b[key], a[key], childSn, [...segs, seg]);
      }
      return;
    }

    if (sn.kind === 'map') {
      const keySet = new Set([...Object.keys(b), ...Object.keys(a)]);
      for (const key of keySet) {
        diffNode(b[key], a[key], sn.value, [...segs, { t: 'n', n: key }]);
      }
      return;
    }

    if (sn.kind === 'oneof') {
      // The branch structure is compared as one unit; a switch is synthesized
      // as a single op at the oneof address (exact old-branch clearing).
      if (!deepEqualJson(b, a)) pushSet(segs, structuredClone(a));
      return;
    }

    if (!deepEqualJson(b, a)) pushSet(segs, a);
  };

  diffNode(before ?? {}, after ?? {}, schema.root, []);

  const mask = ops.map((op) => encodePath(op.segs));
  const values = {};
  for (const op of ops) {
    if (op.kind === 'set') values[encodePath(op.segs)] = structuredClone(op.value);
  }
  return { mask, values };
}

/**
 * Base-aware exact composition: replay `first` then `second` on `base` and
 * synthesize one patch that transforms `base` directly into the final message.
 * This is the supported two-step-aware path for branch-switch interleavings
 * that require seeing the old branch.
 */
export function composePatchesForBase(first, second, base, schema) {
  const mid = applyPatch(base, first, schema);
  const finalMessage = applyPatch(mid, second, schema);
  return diffMessages(base, finalMessage, schema);
}

// Re-exported for tests/tooling that want to validate path spelling.
export { parsePath };
