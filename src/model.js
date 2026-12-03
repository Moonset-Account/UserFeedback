// Pure document model: fold an operation log into the deterministic tree,
// visibility state and rendered text. This function has no mutable state and
// no dependence on arrival order, which is what makes every replica converge.

import { compareOpId, makeCharId, ROOT_ANCHOR } from './order.js';

export const INSERT_KIND = 'insert';
export const DELETE_KIND = 'delete';
export const UNDO_KIND = 'undo';
export const REDO_KIND = 'redo';
export const META_KINDS = new Set([UNDO_KIND, REDO_KIND]);
export const BUSINESS_KINDS = new Set([INSERT_KIND, DELETE_KIND]);

/**
 * Resolve the current undo/redo intent for every referenced original op.
 *
 * Both undo and redo are numbered meta-operations that reference the original
 * business operation. For a given target, the meta-operation with the largest
 * sequence number of its author is the latest intent:
 *   - latest meta is `undo` -> the original operation's effect is suppressed
 *   - latest meta is `redo` (or no meta exists) -> the effect is active
 *
 * Sequence numbers are per-author monotonic, so this also gives the correct
 * answer when meta-operations are delivered out of order.
 */
export function resolveIntent(ops) {
  const metasByTarget = new Map();
  for (const op of ops) {
    if (op.kind !== UNDO_KIND && op.kind !== REDO_KIND) continue;
    let list = metasByTarget.get(op.target);
    if (!list) {
      list = [];
      metasByTarget.set(op.target, list);
    }
    list.push(op);
  }

  const intent = new Map(); // targetOpId -> 'undo' | 'redo'
  for (const [target, metas] of metasByTarget) {
    let latest = null;
    for (const meta of metas) {
      if (latest === null || meta.seq > latest.seq) latest = meta;
    }
    if (latest) intent.set(target, latest.kind);
  }
  return intent;
}

/**
 * Build the rendered model from a complete (or partial) op log.
 *
 * Tree rules (see README for the full specification):
 *  - Every inserted code point is a character node with stable id
 *    `<insertOpId>#<index>`.
 *  - An insert op's parent anchor is `op.anchor` (a char id) or the virtual
 *    ROOT anchor (null). All characters of one insert form an index-ordered
 *    block under that same anchor.
 *  - Children of every anchor are sorted by
 *    `(compareOpId(node.opId), node.index)` and expanded depth-first
 *    (pre-order: emit the anchor node itself, then its child subtrees).
 *  - A node whose insertion is currently undone is not emitted, but its
 *    descendant subtrees are still walked, so content anchored to an undone
 *    insertion keeps its position.
 *  - A character is hidden when any currently-active delete op targets it.
 *    Deletion effects are composed per delete operation: undoing one delete
 *    only removes that delete's coverage.
 */
export function buildModel(ops) {
  const nodes = new Map(); // charId -> node
  const buckets = new Map(); // parentKey (charId | ROOT_ANCHOR) -> node[]
  const deleteSources = new Map(); // charId -> deleteOpId[]

  for (const op of ops) {
    if (op.kind === INSERT_KIND) {
      const chars = Array.from(op.text); // code-point safe (emoji etc.)
      for (let index = 0; index < chars.length; index += 1) {
        const id = makeCharId(op.id, index);
        const node = {
          id,
          opId: op.id,
          author: op.author,
          seq: op.seq,
          index,
          value: chars[index],
          parent: op.anchor ?? ROOT_ANCHOR,
        };
        nodes.set(id, node);
        let bucket = buckets.get(node.parent);
        if (!bucket) {
          bucket = [];
          buckets.set(node.parent, bucket);
        }
        bucket.push(node);
      }
    } else if (op.kind === DELETE_KIND) {
      for (const target of op.targets) {
        let sources = deleteSources.get(target);
        if (!sources) {
          sources = [];
          deleteSources.set(target, sources);
        }
        sources.push(op.id);
      }
    }
  }

  // Deterministic sibling order at every anchor.
  for (const bucket of buckets.values()) {
    bucket.sort((a, b) => compareOpId(a.opId, b.opId) || a.index - b.index);
  }

  const intent = resolveIntent(ops);
  const isActive = (opId) => intent.get(opId) !== UNDO_KIND;

  const visibility = new Map(); // charId -> boolean
  const visible = []; // ordered visible characters with 1-based `no`
  let ordinal = 0;

  const walk = (parentKey) => {
    const bucket = buckets.get(parentKey);
    if (!bucket) return;
    for (const node of bucket) {
      let isVisible = isActive(node.opId);

      if (isVisible) {
        const deleters = deleteSources.get(node.id);
        if (deleters) {
          for (const deleteOpId of deleters) {
            if (isActive(deleteOpId)) {
              isVisible = false;
              break;
            }
          }
        }
      }

      visibility.set(node.id, isVisible);
      if (isVisible) {
        ordinal += 1;
        visible.push({
          no: ordinal, // visible character number (1-based position in text)
          id: node.id, // stable character number
          opId: node.opId,
          author: node.author,
          index: node.index,
          value: node.value,
        });
      }

      // Always descend: invisible anchors must not orphan their descendants.
      walk(node.id);
    }
  };

  walk(ROOT_ANCHOR);

  return {
    nodes,
    buckets,
    visibility,
    visible,
    text: visible.map((entry) => entry.value).join(''),
    intent,
    deleteSources,
  };
}
