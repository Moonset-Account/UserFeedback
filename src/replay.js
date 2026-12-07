// Version-ordered replay of point writes and half-open range deletes.
//
// The input array may arrive in ANY order (migration log delivery is
// interleaved and retried). Replay always orders operations by their total-order
// version first, so:
//   * a late-arriving old point write (low version) never overwrites a value
//     written by a higher version;
//   * a range delete at version d shadows every older point write inside its
//     half-open key interval, regardless of ingestion order;
//   * a newer rewrite (version > d) applied after the delete in version order
//     is visible again;
//   * replaying with `atVersion = t` yields the exact historical state at t.

import { compareKeysDefault, compareVersionsDefault } from './compare.js';
import { keyInHalfOpenRange } from './keys.js';

const PUT_KINDS = new Set(['put', 'write', 'set', 'upsert', 'pointwrite', 'point_write']);
const DELETE_RANGE_KINDS = new Set([
  'deleterange',
  'rangedelete',
  'range_delete',
  'delete_range',
]);

function normalizeKind(rawKind) {
  // Lower-case and collapse separators so 'deleteRange', 'range-delete' and
  // 'delete_range' all normalize to the same canonical kind.
  const kind = String(rawKind ?? '').toLowerCase().replace(/[\s-]+/g, '_');
  if (PUT_KINDS.has(kind)) return 'put';
  if (DELETE_RANGE_KINDS.has(kind)) return 'deleteRange';
  throw new TypeError(`Unknown operation kind: ${JSON.stringify(rawKind)} (expected 'put' or 'deleteRange')`);
}

/**
 * Normalize one raw operation into the canonical internal shape.
 * Canonical:
 *   { kind: 'put', version: number, key: unknown, value: unknown }
 *   { kind: 'deleteRange', version: number, start: unknown, end: unknown }
 *
 * Accepts `type` as an alias for `kind`, and `range: [start,end]` for deletes.
 */
export function normalizeOperation(raw, index = 0) {
  if (!raw || typeof raw !== 'object') {
    throw new TypeError(`Operation #${index} must be an object`);
  }
  const kind = normalizeKind(raw.kind ?? raw.type);
  const version = raw.version;
  if (typeof version !== 'number' || !Number.isSafeInteger(version)) {
    throw new TypeError(`Operation #${index} (${kind}) has a non-safe-integer version: ${JSON.stringify(version)}`);
  }
  if (kind === 'put') {
    if (raw.key === undefined) throw new TypeError(`put operation #${index} is missing 'key'`);
    return { kind, version, key: raw.key, value: raw.value };
  }
  let start = raw.start;
  let end = raw.end;
  if (raw.range !== undefined) {
    if (!Array.isArray(raw.range) || raw.range.length !== 2) {
      throw new TypeError(`deleteRange operation #${index}: range must be a [start, end] tuple`);
    }
    [start, end] = raw.range;
  }
  if (start === undefined || end === undefined) {
    throw new TypeError(`deleteRange operation #${index} requires { start, end } (half-open [start, end))`);
  }
  if (compareKeysDefault(start, end) >= 0) {
    throw new RangeError(
      `deleteRange operation #${index} has invalid half-open bounds [${String(start)}, ${String(end)})`
    );
  }
  return { kind, version, start, end };
}

/**
 * A materialized replay view: live key -> latest visible put, plus tombstones
 * for keys whose latest covering mutation is a range delete.
 */
export class ReplayView {
  /**
   * @param {Map<unknown, {value:unknown, version:number}>} live
   * @param {Map<unknown, {version:number}>} tombstones
   * @param {{version?: number|null, appliedOperations?: any[], skippedOperations?: any[]}} [meta]
   */
  constructor(live, tombstones, meta = {}) {
    this._live = live;
    this._tombstones = tombstones;
    /** The requested as-of version (null = replay all). */
    this.version = meta.version ?? null;
    /** Canonical operations actually applied (version-sorted). */
    this.appliedOperations = meta.appliedOperations ?? [];
    /** Operations skipped because their version is above the as-of target. */
    this.skippedOperations = meta.skippedOperations ?? [];
  }

  /** Live value for `key`, or `undefined` when absent/deleted. */
  get(key) {
    const entry = this._live.get(key);
    return entry ? entry.value : undefined;
  }

  /** Full live entry `{ key, value, version }` or null. */
  getEntry(key) {
    const entry = this._live.get(key);
    return entry ? { key, value: entry.value, version: entry.version } : null;
  }

  has(key) {
    return this._live.has(key);
  }

  /** True when the key's latest covering mutation at this version is a delete. */
  isDeleted(key) {
    return this._tombstones.has(key);
  }

  /** Version of the tombstone covering `key`, or null. */
  deleteVersion(key) {
    return this._tombstones.has(key) ? this._tombstones.get(key).version : null;
  }

  keys() {
    return [...this._live.keys()];
  }

  /** Snapshot of live entries as plain objects. */
  entries() {
    return [...this._live.entries()].map(([key, entry]) => ({
      key,
      value: entry.value,
      version: entry.version,
    }));
  }

  /** Snapshot of tombstones as plain objects. */
  tombstones() {
    return [...this._tombstones.entries()].map(([key, tomb]) => ({ key, version: tomb.version }));
  }

  get size() {
    return this._live.size;
  }

  /** Plain `{ [stringKey]: value }` representation (keys are stringified). */
  toObject() {
    /** @type {Record<string, unknown>} */
    const out = {};
    for (const [key, entry] of this._live) out[String(key)] = entry.value;
    return out;
  }

  /** Live entries sorted by key with the supplied comparator. */
  sortedEntries(compareKey = compareKeysDefault) {
    return this.entries().sort((a, b) => compareKey(a.key, b.key));
  }
}

/**
 * Replay operations in total-order version order up to `atVersion`.
 *
 * @param {Array<object>} operations raw or canonical operations
 * @param {{
 *   atVersion?: number|null,
 *   compareVersion?: (a:number,b:number)=>-1|0|1,
 *   compareKey?: (a:unknown,b:unknown)=>-1|0|1,
 *   normalize?: boolean,
 * }} [options]
 * @returns {ReplayView}
 */
export function replayOperations(operations, options = {}) {
  const {
    atVersion = null,
    compareVersion = compareVersionsDefault,
    compareKey = compareKeysDefault,
    normalize = true,
  } = options;

  const canonical = normalize
    ? (operations ?? []).map((op, i) => normalizeOperation(op, i))
    : operations ?? [];

  // Sort by (version, original index). Index tie-break only makes equal
  // versions deterministic; versions are expected to be unique in the log.
  const ordered = canonical
    .map((op, index) => ({ op, index }))
    .sort((a, b) => compareVersion(a.op.version, b.op.version) || a.index - b.index)
    .map((node) => node.op);

  /** @type {Map<unknown, {value:unknown, version:number}>} */
  const live = new Map();
  /** @type {Map<unknown, {version:number}>} */
  const tombstones = new Map();
  /** @type {any[]} */
  const appliedOperations = [];
  /** @type {any[]} */
  const skippedOperations = [];

  for (const op of ordered) {
    if (atVersion !== null && compareVersion(op.version, atVersion) > 0) {
      skippedOperations.push(op);
      continue;
    }
    appliedOperations.push(op);

    if (op.kind === 'put') {
      live.set(op.key, { value: op.value, version: op.version });
      tombstones.delete(op.key);
    } else if (op.kind === 'deleteRange') {
      // Snapshot the key universe: deleting map entries during iteration is
      // safe for Map, but the snapshot makes the intent explicit and keeps
      // tombstone updates deterministic.
      const candidateKeys = [...live.keys(), ...tombstones.keys()];
      for (const key of candidateKeys) {
        if (keyInHalfOpenRange(key, op, compareKey)) {
          live.delete(key);
          tombstones.set(key, { version: op.version });
        }
      }
    } else {
      throw new TypeError(`Cannot replay operation of kind ${String(op.kind)}`);
    }
  }

  return new ReplayView(live, tombstones, { version: atVersion, appliedOperations, skippedOperations });
}
