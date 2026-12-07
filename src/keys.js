// Half-open key-space topology and range splitting.
//
// The migrated interval is the half-open range [start, end). At the split
// boundary `split` it is taken over by two nodes:
//   left  node owns [start, split)
//   right node owns [split, end)
// The boundary key `split` itself belongs to the RIGHT side (half-open
// convention: the lower bound is inclusive, the upper bound exclusive).

import { compareKeysDefault, maxByCompare, minByCompare } from './compare.js';

/**
 * Test whether a key belongs to a half-open range [start, end).
 *
 * @param {unknown} key
 * @param {{start: unknown, end: unknown}} range
 * @param {(a: unknown, b: unknown) => -1|0|1} [compareKey]
 * @returns {boolean}
 */
export function keyInHalfOpenRange(key, range, compareKey = compareKeysDefault) {
  return compareKey(key, range.start) >= 0 && compareKey(key, range.end) < 0;
}

/**
 * Intersect two half-open ranges [aStart, aEnd) and [bStart, bEnd).
 *
 * @returns {{start: unknown, end: unknown} | null} the intersection, or null
 *          when the intersection is empty (including a zero-width touch).
 */
export function intersectHalfOpenRanges(rangeA, rangeB, compareKey = compareKeysDefault) {
  const start = maxByCompare(rangeA.start, rangeB.start, compareKey);
  const end = minByCompare(rangeA.end, rangeB.end, compareKey);
  return compareKey(start, end) < 0 ? { start, end } : null;
}

/**
 * Build and validate the two-side topology.
 *
 * @param {{start: unknown, end: unknown, split: unknown}} topology
 * @param {(a: unknown, b: unknown) => -1|0|1} [compareKey]
 * @returns {{start: unknown, end: unknown, split: unknown, sides: {left: {name:'left', range:{start:unknown,end:unknown}}, right: {name:'right', range:{start:unknown,end:unknown}}}}}
 */
export function buildTopology(topology, compareKey = compareKeysDefault) {
  if (!topology || topology.start === undefined || topology.end === undefined || topology.split === undefined) {
    throw new TypeError('topology must provide { start, end, split }');
  }
  const { start, end, split } = topology;
  if (compareKey(start, end) >= 0) {
    throw new RangeError(`Migrated interval must be non-empty half-open [start, end), got start=${String(start)} end=${String(end)}`);
  }
  if (compareKey(start, split) > 0 || compareKey(split, end) > 0) {
    throw new RangeError(
      `Split point ${String(split)} must lie inside [${String(start)}, ${String(end)}) (start <= split <= end)`
    );
  }
  return {
    start,
    end,
    split,
    sides: {
      left: { name: 'left', range: { start, end: split } },
      right: { name: 'right', range: { start: split, end } },
    },
  };
}

/**
 * Which side owns a key, or null when the key is outside the migrated interval.
 *
 * @returns {'left'|'right'|null}
 */
export function routeKeyToSide(key, topology, compareKey = compareKeysDefault) {
  const topo = buildTopology(topology, compareKey); // validates cheaply; callers usually pass a built topology
  if (keyInHalfOpenRange(key, topo.sides.left.range, compareKey)) return 'left';
  if (keyInHalfOpenRange(key, topo.sides.right.range, compareKey)) return 'right';
  return null;
}

/**
 * A delete range crosses the split when it contains keys on both sides, i.e.
 * `range.start < split < range.end` under the half-open convention. Ranges that
 * merely touch the boundary at an endpoint belong to a single side.
 */
export function isCrossBoundaryDelete(range, split, compareKey = compareKeysDefault) {
  return compareKey(range.start, split) < 0 && compareKey(split, range.end) < 0;
}

/**
 * Split a (possibly cross-boundary) half-open delete range against the
 * topology. Always computes the intersection with each side's owned range;
 * a cross-boundary delete yields two non-null fragments, a one-sided delete
 * yields exactly one.
 *
 * @returns {{
 *   crosses: boolean,
 *   fragments: { left: {start:unknown,end:unknown}|null, right: {start:unknown,end:unknown}|null }
 * }}
 */
export function splitDeleteRange(range, topology, compareKey = compareKeysDefault) {
  const topo = topology.sides ? topology : buildTopology(topology, compareKey);
  const left = intersectHalfOpenRanges(range, topo.sides.left.range, compareKey);
  const right = intersectHalfOpenRanges(range, topo.sides.right.range, compareKey);
  return { crosses: left !== null && right !== null, fragments: { left, right } };
}

/**
 * Produce per-side delete-fragment operations for one range delete. Each
 * fragment keeps the original global version so version-ordered replay on a
 * side sees exactly the same ordering as the global log.
 *
 * @param {{version: number, start: unknown, end: unknown}} deleteOp
 * @returns {{side:'left'|'right', op: {kind:'deleteRange', version:number, start:unknown, end:unknown, side:'left'|'right', sourceVersion:number}}[]}
 */
export function splitDeleteOperation(deleteOp, topology, compareKey = compareKeysDefault) {
  const { fragments } = splitDeleteRange(
    { start: deleteOp.start, end: deleteOp.end },
    topology,
    compareKey
  );
  /** @type {{side:'left'|'right', op:any}[]} */
  const out = [];
  for (const side of /** @type {const} */ (['left', 'right'])) {
    const fragment = fragments[side];
    if (!fragment) continue;
    out.push({
      side,
      op: {
        kind: 'deleteRange',
        version: deleteOp.version,
        start: fragment.start,
        end: fragment.end,
        side,
        sourceVersion: deleteOp.version,
      },
    });
  }
  return out;
}
