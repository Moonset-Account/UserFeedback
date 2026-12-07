import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  buildTopology,
  keyInHalfOpenRange,
  intersectHalfOpenRanges,
  routeKeyToSide,
  isCrossBoundaryDelete,
  splitDeleteRange,
  splitDeleteOperation,
  compareKeysDefault,
} from '../src/index.js';

const NUM_TOPO = { start: 0, end: 20, split: 10 };
const STR_TOPO = { start: 'k-00', end: 'k-10', split: 'k-05' };

test('buildTopology validates half-open bounds and split placement', () => {
  assert.deepEqual(buildTopology(NUM_TOPO).sides.left.range, { start: 0, end: 10 });
  assert.deepEqual(buildTopology(NUM_TOPO).sides.right.range, { start: 10, end: 20 });
  assert.throws(() => buildTopology({ start: 10, end: 10, split: 10 }), /non-empty/);
  assert.throws(() => buildTopology({ start: 0, end: 20, split: 25 }), /must lie inside/);
  assert.throws(() => buildTopology({ start: 20, end: 0, split: 10 }), /non-empty/);
});

test('half-open membership: lower bound inclusive, upper bound exclusive', () => {
  const topo = buildTopology(NUM_TOPO);
  assert.equal(keyInHalfOpenRange(10, topo.sides.left.range), false); // split key excluded from left
  assert.equal(keyInHalfOpenRange(10, topo.sides.right.range), true); // split key included in right
  assert.equal(keyInHalfOpenRange(0, topo.sides.left.range), true);
  assert.equal(keyInHalfOpenRange(9, topo.sides.left.range), true);
  assert.equal(keyInHalfOpenRange(20, topo.sides.right.range), false);
});

test('intersectHalfOpenRanges returns null for empty or zero-width intersections', () => {
  assert.deepEqual(
    intersectHalfOpenRanges({ start: 5, end: 15 }, { start: 0, end: 10 }),
    { start: 5, end: 10 }
  );
  assert.equal(intersectHalfOpenRanges({ start: 10, end: 20 }, { start: 0, end: 10 }), null);
  assert.equal(intersectHalfOpenRanges({ start: 0, end: 5 }, { start: 10, end: 20 }), null);
});

test('cross-boundary delete [5,15) splits into exactly two fragments at the split', () => {
  const result = splitDeleteRange({ start: 5, end: 15 }, NUM_TOPO);
  assert.equal(result.crosses, true);
  assert.deepEqual(result.fragments.left, { start: 5, end: 10 });
  assert.deepEqual(result.fragments.right, { start: 10, end: 15 });
  assert.equal(isCrossBoundaryDelete({ start: 5, end: 15 }, 10), true);
});

test('boundary-aligned deletes touch the split but stay on one side', () => {
  // Delete ends exactly at the split -> entirely left ([..., split) excludes split).
  const endsAtSplit = splitDeleteRange({ start: 0, end: 10 }, NUM_TOPO);
  assert.equal(endsAtSplit.crosses, false);
  assert.deepEqual(endsAtSplit.fragments.left, { start: 0, end: 10 });
  assert.equal(endsAtSplit.fragments.right, null);
  assert.equal(isCrossBoundaryDelete({ start: 0, end: 10 }, 10), false);

  // Delete starts exactly at the split -> entirely right (split is its lower bound).
  const startsAtSplit = splitDeleteRange({ start: 10, end: 20 }, NUM_TOPO);
  assert.equal(startsAtSplit.crosses, false);
  assert.equal(startsAtSplit.fragments.left, null);
  assert.deepEqual(startsAtSplit.fragments.right, { start: 10, end: 20 });
  assert.equal(isCrossBoundaryDelete({ start: 10, end: 20 }, 10), false);
});

test('deletes contained in one half produce a single fragment; whole-interval delete produces two', () => {
  assert.deepEqual(splitDeleteRange({ start: 2, end: 8 }, NUM_TOPO).fragments.left, { start: 2, end: 8 });
  assert.equal(splitDeleteRange({ start: 2, end: 8 }, NUM_TOPO).fragments.right, null);

  assert.deepEqual(splitDeleteRange({ start: 12, end: 18 }, NUM_TOPO).fragments.right, { start: 12, end: 18 });
  assert.equal(splitDeleteRange({ start: 12, end: 18 }, NUM_TOPO).fragments.left, null);

  const whole = splitDeleteRange({ start: 0, end: 20 }, NUM_TOPO);
  assert.equal(whole.crosses, true);
  assert.deepEqual(whole.fragments.left, { start: 0, end: 10 });
  assert.deepEqual(whole.fragments.right, { start: 10, end: 20 });
});

test('splitDeleteOperation preserves the global version and tags each fragment side', () => {
  const fragments = splitDeleteOperation({ kind: 'deleteRange', version: 42, start: 5, end: 15 }, NUM_TOPO);
  assert.deepEqual(
    fragments.map((f) => ({ side: f.side, version: f.op.version, start: f.op.start, end: f.op.end, sourceVersion: f.op.sourceVersion })),
    [
      { side: 'left', version: 42, start: 5, end: 10, sourceVersion: 42 },
      { side: 'right', version: 42, start: 10, end: 15, sourceVersion: 42 },
    ]
  );
});

test('routeKeyToSide partitions keys disjointly and reports outside keys', () => {
  assert.equal(routeKeyToSide(0, NUM_TOPO), 'left');
  assert.equal(routeKeyToSide(9, NUM_TOPO), 'left');
  assert.equal(routeKeyToSide(10, NUM_TOPO), 'right');
  assert.equal(routeKeyToSide(19, NUM_TOPO), 'right');
  assert.equal(routeKeyToSide(20, NUM_TOPO), null);
  assert.equal(routeKeyToSide(-1, NUM_TOPO), null);
});

test('string keys with zero-padded boundaries split with lexicographic half-open semantics', () => {
  const topo = buildTopology(STR_TOPO, compareKeysDefault);
  const split = splitDeleteRange({ start: 'k-03', end: 'k-08' }, topo, compareKeysDefault);
  assert.equal(split.crosses, true);
  assert.deepEqual(split.fragments.left, { start: 'k-03', end: 'k-05' });
  assert.deepEqual(split.fragments.right, { start: 'k-05', end: 'k-08' });

  // The boundary key 'k-05' is owned by the right fragment.
  assert.equal(keyInHalfOpenRange('k-04', split.fragments.left, compareKeysDefault), true);
  assert.equal(keyInHalfOpenRange('k-05', split.fragments.left, compareKeysDefault), false);
  assert.equal(keyInHalfOpenRange('k-05', split.fragments.right, compareKeysDefault), true);
  assert.equal(keyInHalfOpenRange('k-07', split.fragments.right, compareKeysDefault), true);
  assert.equal(keyInHalfOpenRange('k-08', split.fragments.right, compareKeysDefault), false);

  assert.equal(routeKeyToSide('k-04', topo, compareKeysDefault), 'left');
  assert.equal(routeKeyToSide('k-05', topo, compareKeysDefault), 'right');
});
