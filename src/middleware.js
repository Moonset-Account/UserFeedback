// SequenceMiddleware: the stateful intake + authoring layer on top of the
// pure model in ./model.js.
//
// Responsibilities:
//   - minting numbered operations for the local author;
//   - validating every ingested operation (defensive checks);
//   - buffering out-of-order operations until their dependencies exist
//     (anchor characters / referenced original operations);
//   - idempotent duplicate handling;
//   - querying the deterministic rendered document.

import {
  ROOT_ANCHOR,
  isValidAuthor,
  makeOpId,
  parseOpId,
} from './order.js';
import {
  buildModel,
  BUSINESS_KINDS,
  DELETE_KIND,
  INSERT_KIND,
  META_KINDS,
  REDO_KIND,
  UNDO_KIND,
} from './model.js';

const SNAPSHOT_FORMAT = 'collab-sequence-middleware/v1';

function stableStringify(value) {
  if (value === null || typeof value !== 'object') return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map(stableStringify).join(',')}]`;
  const keys = Object.keys(value).sort();
  return `{${keys.map((k) => `${JSON.stringify(k)}:${stableStringify(value[k])}`).join(',')}}`;
}

/**
 * Validate and canonicalize a wire operation. Returns a fresh plain object so
 * callers cannot mutate stored state afterwards.
 */
export function normalizeOp(input) {
  if (input === null || typeof input !== 'object' || Array.isArray(input)) {
    throw new TypeError('operation must be a plain object');
  }
  const { kind } = input;
  if (kind !== INSERT_KIND && kind !== DELETE_KIND && kind !== UNDO_KIND && kind !== REDO_KIND) {
    throw new Error(`invalid operation kind: ${String(kind)}`);
  }

  const { id } = input;
  if (typeof id !== 'string' || id.length === 0) {
    throw new TypeError('operation id must be a non-empty string');
  }
  let parsed;
  try {
    parsed = parseOpId(id);
  } catch (err) {
    throw new Error(`invalid operation id "${id}": ${err.message}`);
  }

  if (!isValidAuthor(input.author)) {
    throw new TypeError(`operation author must match [A-Za-z0-9_-]{1,32}: ${String(input.author)}`);
  }
  if (input.author !== parsed.author) {
    throw new Error(`operation id "${id}" author "${parsed.author}" does not match op.author "${input.author}"`);
  }
  if (!Number.isInteger(input.seq) || input.seq <= 0 || input.seq !== parsed.seq) {
    throw new Error(`operation seq must be a positive integer equal to the sequence in id "${id}"`);
  }

  if (kind === INSERT_KIND) {
    const anchor = input.anchor === undefined ? ROOT_ANCHOR : input.anchor;
    if (anchor !== ROOT_ANCHOR && (typeof anchor !== 'string' || anchor.length === 0)) {
      throw new TypeError('insert.anchor must be a stable character id string or null');
    }
    if (typeof input.text !== 'string' || input.text.length === 0) {
      throw new TypeError('insert.text must be a non-empty string');
    }
    return { kind, id, author: input.author, seq: input.seq, anchor, text: input.text };
  }

  if (kind === DELETE_KIND) {
    if (!Array.isArray(input.targets) || input.targets.length === 0) {
      throw new TypeError('delete.targets must be a non-empty array of stable character ids');
    }
    const targets = [];
    for (const target of input.targets) {
      if (typeof target !== 'string' || target.length === 0) {
        throw new TypeError('every delete target must be a stable character id string');
      }
      if (!targets.includes(target)) targets.push(target);
    }
    return { kind, id, author: input.author, seq: input.seq, targets };
  }

  // undo / redo reference the original business operation.
  if (typeof input.target !== 'string' || input.target.length === 0) {
    throw new TypeError(`${kind}.target must be the original operation id string`);
  }
  return { kind, id, author: input.author, seq: input.seq, target: input.target };
}

export class SequenceMiddleware {
  /**
   * @param {{ author?: string }} [options]
   *   author: this replica's own client id. Required for minting operations
   *   (defaults to "local"). Each editing client must use a unique author id.
   */
  constructor(options = {}) {
    const author = options.author ?? 'local';
    if (!isValidAuthor(author)) {
      throw new TypeError(`invalid author id: ${String(author)} (expected [A-Za-z0-9_-]{1,32})`);
    }
    this.author = author;
    this._seq = 0; // highest sequence minted by THIS replica
    /** @type {Map<string, object>} applied operations keyed by op id */
    this._ops = new Map();
    /** @type {Map<string, object>} waiting for dependencies */
    this._pending = new Map();
    /** @type {Set<string>} stable char ids created by applied inserts */
    this._knownChars = new Set();
  }

  // ------------------------------------------------------------------
  // Local authoring
  // ------------------------------------------------------------------

  /**
   * Insert text at a parent anchor.
   *
   * Forms:
   *   insert('Hello')                 -> root anchor (top level)
   *   insert('!', charId)            -> after the anchored character
   *   insert({ text: '!', anchor: charId })
   *
   * Returns the minted insert operation (a detached clone).
   */
  insert(...args) {
    let text;
    let anchor;
    if (
      args.length === 1 &&
      args[0] !== null &&
      typeof args[0] === 'object' &&
      !Array.isArray(args[0])
    ) {
      const spec = args[0];
      text = spec.text;
      anchor = spec.anchor === undefined ? ROOT_ANCHOR : spec.anchor;
    } else {
      text = args[0];
      anchor = args[1] === undefined ? ROOT_ANCHOR : args[1];
    }

    if (typeof text !== 'string' || text.length === 0) {
      throw new TypeError('insert(text, anchor?): text must be a non-empty string');
    }
    if (anchor !== ROOT_ANCHOR && typeof anchor !== 'string') {
      throw new TypeError('insert: anchor must be a stable character id or null');
    }
    if (anchor !== ROOT_ANCHOR && !this._knownChars.has(anchor)) {
      throw new Error(`insert: unknown parent anchor character "${anchor}"`);
    }

    const seq = (this._seq += 1);
    const op = {
      kind: INSERT_KIND,
      id: makeOpId(this.author, seq),
      author: this.author,
      seq,
      anchor,
      text,
    };
    this._acceptLocal(op);
    return structuredClone(op);
  }

  /** Insert text immediately after the given stable character. */
  insertAfter(charId, text) {
    return this.insert(text, charId);
  }

  /**
   * Convenience for typing at the visible end of the document: anchor on the
   * last visible character (or the root when the document is empty).
   */
  append(text) {
    const model = this.render();
    const anchor = model.visible.length > 0 ? model.visible[model.visible.length - 1].id : ROOT_ANCHOR;
    return this.insert(text, anchor);
  }

  /**
   * Delete one or more concrete characters by stable char id.
   * Accepts a single id or an array of ids. Returns the delete operation.
   * Multiple authors may delete the same character; each delete is an
   * independent effect.
   */
  delete(targets) {
    const list = Array.isArray(targets) ? targets : [targets];
    if (list.length === 0) {
      throw new TypeError('delete(targets): at least one stable character id is required');
    }
    const ids = [];
    for (const target of list) {
      if (typeof target !== 'string' || target.length === 0) {
        throw new TypeError('delete: every target must be a stable character id string');
      }
      if (!this._knownChars.has(target)) {
        throw new Error(`delete: unknown target character "${target}"`);
      }
      if (!ids.includes(target)) ids.push(target);
    }

    const seq = (this._seq += 1);
    const op = {
      kind: DELETE_KIND,
      id: makeOpId(this.author, seq),
      author: this.author,
      seq,
      targets: ids,
    };
    this._acceptLocal(op);
    return structuredClone(op);
  }

  /**
   * Undo one of THIS author's original insert/delete operations. The undo is
   * itself a numbered operation that references the original op.
   */
  undo(targetOpId) {
    return this._makeMeta(UNDO_KIND, targetOpId);
  }

  /**
   * Restore an operation previously undone by THIS author. The redo is itself
   * a numbered operation referencing the original op (not the undo op).
   * The author's highest-seq undo/redo intent for the target wins.
   */
  redo(targetOpId) {
    return this._makeMeta(REDO_KIND, targetOpId);
  }

  _makeMeta(kind, targetOpId) {
    if (typeof targetOpId !== 'string' || targetOpId.length === 0) {
      throw new TypeError(`${kind}(targetOpId): target operation id must be a string`);
    }
    const target = this._ops.get(targetOpId);
    if (!target) {
      throw new Error(`${kind}: unknown referenced operation "${targetOpId}"`);
    }
    if (!BUSINESS_KINDS.has(target.kind)) {
      throw new Error(`${kind}: referenced operation "${targetOpId}" has kind "${target.kind}", expected insert/delete`);
    }
    if (target.author !== this.author) {
      throw new Error(
        `${kind}: author "${this.author}" may only ${kind} their own operation; ` +
          `"${targetOpId}" was created by "${target.author}"`,
      );
    }

    const seq = (this._seq += 1);
    const op = {
      kind,
      id: makeOpId(this.author, seq),
      author: this.author,
      seq,
      target: targetOpId,
    };
    this._acceptLocal(op);
    return structuredClone(op);
  }

  _acceptLocal(op) {
    // Locally minted operations have already passed the same validation and
    // dependency checks; route through applyOp so intake semantics stay uniform.
    const result = this.applyOp(op);
    if (result.status === 'buffered') {
      // Defensive: local ops always reference known state.
      throw new Error(`internal error: local op ${op.id} was buffered (missing ${result.missing.join(', ')})`);
    }
    return result;
  }

  // ------------------------------------------------------------------
  // Replication intake (out-of-order safe)
  // ------------------------------------------------------------------

  /**
   * Ingest a remote (or local) operation.
   *
   * Returns:
   *   { status: 'applied',  id, drained }  -> now part of the log
   *   { status: 'buffered', id, missing }  -> dependencies not ready, parked
   *   { status: 'duplicate', id }           -> identical op already known
   *
   * Buffered operations are retried automatically whenever a new operation is
   * ingested; call {@link flush} to retry explicitly.
   */
  applyOp(input) {
    const op = normalizeOp(input);

    const known = this._ops.get(op.id) ?? this._pending.get(op.id);
    if (known) {
      if (stableStringify(known) === stableStringify(op)) {
        return { status: 'duplicate', id: op.id };
      }
      throw new Error(`applyOp: conflicting payload for operation id "${op.id}"`);
    }

    const missing = this._missingDependencies(op);
    if (missing.length > 0) {
      this._pending.set(op.id, op);
      return { status: 'buffered', id: op.id, missing };
    }

    this._ingest(op);
    const drained = this._drainPending();
    return { status: 'applied', id: op.id, drained };
  }

  /** Retry all buffered operations; returns how many became applicable. */
  flush() {
    return this._drainPending();
  }

  getPendingCount() {
    return this._pending.size;
  }

  getPendingIds() {
    return [...this._pending.keys()];
  }

  _missingDependencies(op) {
    const missing = [];
    if (op.kind === INSERT_KIND) {
      if (op.anchor !== ROOT_ANCHOR && !this._knownChars.has(op.anchor)) {
        missing.push(`anchor-char:${op.anchor}`);
      }
    } else if (op.kind === DELETE_KIND) {
      for (const target of op.targets) {
        if (!this._knownChars.has(target)) missing.push(`target-char:${target}`);
      }
    } else {
      const target = this._ops.get(op.target);
      if (!target) {
        missing.push(`target-op:${op.target}`);
      } else if (!BUSINESS_KINDS.has(target.kind)) {
        missing.push(`target-kind:${op.target}`);
      }
    }
    return missing;
  }

  _ingest(op) {
    if (META_KINDS.has(op.kind)) {
      const target = this._ops.get(op.target);
      if (!target) {
        throw new Error(`cannot ingest ${op.id}: referenced operation ${op.target} is absent`);
      }
      if (target.author !== op.author) {
        throw new Error(
          `cannot ingest ${op.id}: ${op.kind} author "${op.author}" does not match target author "${target.author}"`,
        );
      }
    }

    this._ops.set(op.id, op);
    if (op.kind === INSERT_KIND) {
      const chars = Array.from(op.text);
      for (let index = 0; index < chars.length; index += 1) {
        this._knownChars.add(`${op.id}#${index}`);
      }
    }
  }

  _drainPending() {
    let drained = 0;
    let progress = true;
    while (progress) {
      progress = false;
      // Snapshot the ids: _ingest does not touch the pending map, and a pass
      // may unblock several chains at once; repeat until fixed point.
      for (const id of [...this._pending.keys()]) {
        const op = this._pending.get(id);
        if (!op) continue;
        if (this._missingDependencies(op).length > 0) continue;
        this._pending.delete(id);
        this._ingest(op);
        drained += 1;
        progress = true;
      }
    }
    return drained;
  }

  // ------------------------------------------------------------------
  // Queries / serialization
  // ------------------------------------------------------------------

  /** Deterministic render of the current op log. */
  render() {
    return buildModel([...this._ops.values()]);
  }

  /** Current visible text (characters joined in DFS order). */
  getText() {
    return this.render().text;
  }

  /**
   * Visible characters in rendered order.
   * Each entry: { no, id, opId, author, index, value }
   *  - `no` is the 1-based visible character number (same on every replica);
   *  - `id` is the immutable stable character number.
   */
  getVisibleChars() {
    return this.render().visible.map((entry) => ({ ...entry }));
  }

  /** Map from stable char id -> 1-based visible number (only visible chars). */
  getVisibleNumbering() {
    const model = this.render();
    const numbering = new Map();
    for (const entry of model.visible) numbering.set(entry.id, entry.no);
    return numbering;
  }

  /** Look up any character node (visible or hidden) by stable char id. */
  getChar(charId) {
    const node = this.render().nodes.get(charId);
    return node ? { ...node } : undefined;
  }

  /**
   * Nested DFS tree for inspection/debugging.
   * Nodes carry `visible`; children are already in expansion order.
   */
  getTree() {
    const model = this.render();
    const build = (parentKey) =>
      (model.buckets.get(parentKey) ?? []).map((node) => ({
        id: node.id,
        value: node.value,
        opId: node.opId,
        author: node.author,
        index: node.index,
        parent: node.parent,
        visible: model.visibility.get(node.id) ?? false,
        children: build(node.id),
      }));
    return build(ROOT_ANCHOR);
  }

  /** Resolved undo/redo intent for an original op: 'undo' | 'redo' | null. */
  getIntent(targetOpId) {
    return this.render().intent.get(targetOpId) ?? null;
  }

  /** All applied operations as detached clones, in ingestion order. */
  getOperations() {
    return this.exportOps();
  }

  /** Export the replicated operation log (detached clones). */
  exportOps() {
    return structuredClone([...this._ops.values()]);
  }

  /** Serializable snapshot of the applied log and local sequence counter. */
  toJSON() {
    return {
      format: SNAPSHOT_FORMAT,
      author: this.author,
      seq: this._seq,
      ops: this.exportOps(),
    };
  }

  /** Parse a snapshot produced by {@link toJSON} (or a JSON string). */
  static fromSnapshot(snapshot, options = {}) {
    const data = typeof snapshot === 'string' ? JSON.parse(snapshot) : snapshot;
    if (!data || !Array.isArray(data.ops)) {
      throw new TypeError('fromSnapshot: snapshot must contain an ops array');
    }
    const doc = new SequenceMiddleware({ author: options.author ?? data.author ?? 'replica' });
    for (const op of data.ops) doc.applyOp(op);

    // Continue this author's local numbering above every seq already in log.
    let maxOwnSeq = data.seq ?? 0;
    for (const op of doc._ops.values()) {
      if (op.author === doc.author && Number.isInteger(op.seq)) {
        maxOwnSeq = Math.max(maxOwnSeq, op.seq);
      }
    }
    doc._seq = Math.max(doc._seq, maxOwnSeq);
    return doc;
  }
}

export { SNAPSHOT_FORMAT };
