import { test } from 'node:test';
import assert from 'node:assert/strict';
import { replayOperations, normalizeOperation } from '../src/index.js';

// Deterministic PRNG so the interleaving property test is reproducible.
function mulberry32(seed) {
  return function next() {
    let t = (seed += 0x6d2b79f5);
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function permute(items, rand) {
  const out = [...items];
  for (let i = out.length - 1; i > 0; i -= 1) {
    const j = Math.floor(rand() * (i + 1));
    [out[i], out[j]] = [out[j], out[i]];
  }
  return out;
}

test('replay reads historical versions as-of the requested version', () => {
  const ops = [
    { kind: 'put', version: 1, key: 'a', value: 1 },
    { kind: 'put', version: 3, key: 'a', value: 2 },
    { kind: 'put', version: 7, key: 'b', value: 'seven' },
  ];
  assert.equal(replayOperations(ops, { atVersion: 0 }).size, 0);
  assert.equal(replayOperations(ops, { atVersion: 1 }).get('a'), 1);
  assert.equal(replayOperations(ops, { atVersion: 2 }).get('a'), 1); // v3 still future
  assert.equal(replayOperations(ops, { atVersion: 3 }).get('a'), 2);
  assert.equal(replayOperations(ops, { atVersion: 3 }).has('b'), false);
  assert.equal(replayOperations(ops, { atVersion: 7 }).get('b'), 'seven');
  assert.equal(replayOperations(ops).get('a'), 2); // default = all
});

test('arrival order never matters: scrambled and version-sorted inputs replay identically', () => {
  const canonical = [
    { kind: 'put', version: 1, key: 'k1', value: 'v1' },
    { kind: 'put', version: 2, key: 'k2', value: 'v2' },
    { kind: 'deleteRange', version: 3, start: 0, end: 100 },
    { kind: 'put', version: 4, key: 'k1', value: 'v4-rewrite' },
    { kind: 'put', version: 5, key: 'k3', value: 'v5' },
  ];
  const scrambled = [...canonical].reverse();
  for (const at of [1, 2, 3, 4, 5]) {
    const a = replayOperations(canonical, { atVersion: at }).sortedEntries();
    const b = replayOperations(scrambled, { atVersion: at }).sortedEntries();
    assert.deepEqual(b, a, `live entries differ at version ${at}`);
    const ta = replayOperations(canonical, { atVersion: at }).tombstones();
    const tb = replayOperations(scrambled, { atVersion: at }).tombstones();
    assert.deepEqual(tb, ta, `tombstones differ at version ${at}`);
  }
});

test('late-arriving old point write cannot resurrect a higher-version value', () => {
  // Arrival order: the high version arrives first; the old write is "late".
  const ops = [
    { kind: 'put', version: 9, key: 'x', value: 'high-version' },
    { kind: 'put', version: 2, key: 'x', value: 'late-old-write' },
  ];
  const view = replayOperations(ops);
  assert.equal(view.get('x'), 'high-version');
  assert.equal(view.getEntry('x').version, 9);

  // Historical reads still follow versions, not arrival: at v2 the old value.
  assert.equal(replayOperations(ops, { atVersion: 2 }).get('x'), 'late-old-write');
  assert.equal(replayOperations(ops, { atVersion: 8 }).get('x'), 'late-old-write');
});

test('old point write arriving after a higher-version range delete stays shadowed', () => {
  // The delete (v5) is delivered before the old put (v2) in arrival order.
  const ops = [
    { kind: 'deleteRange', version: 5, start: 0, end: 10 },
    { kind: 'put', version: 2, key: 1, value: 'old-point' },
    { kind: 'put', version: 3, key: 2, value: 'old-point-2' },
  ];
  const beforeDelete = replayOperations(ops, { atVersion: 4 });
  assert.equal(beforeDelete.get(1), 'old-point');
  assert.equal(beforeDelete.get(2), 'old-point-2');

  const atDelete = replayOperations(ops, { atVersion: 5 });
  assert.equal(atDelete.get(1), undefined);
  assert.equal(atDelete.get(2), undefined);
  assert.equal(atDelete.isDeleted(1), true);
  assert.equal(atDelete.deleteVersion(1), 5);

  // Tip still deleted even though the old writes are physically in the log.
  const tip = replayOperations(ops);
  assert.equal(tip.has(1), false);
  assert.equal(tip.isDeleted(2), true);
});

test('a newer-version rewrite after the delete is visible again', () => {
  const ops = [
    { kind: 'put', version: 2, key: 1, value: 'old' },
    { kind: 'deleteRange', version: 5, start: 0, end: 10 },
    { kind: 'put', version: 9, key: 1, value: 'new-rewrite' },
  ];
  assert.equal(replayOperations(ops, { atVersion: 4 }).get(1), 'old');
  assert.equal(replayOperations(ops, { atVersion: 5 }).isDeleted(1), true);
  assert.equal(replayOperations(ops, { atVersion: 8 }).isDeleted(1), true);
  const restored = replayOperations(ops, { atVersion: 9 });
  assert.equal(restored.get(1), 'new-rewrite');
  assert.equal(restored.getEntry(1).version, 9);
  assert.equal(restored.isDeleted(1), false);
});

test('range delete honors half-open bounds: upper endpoint key survives', () => {
  const ops = [
    { kind: 'put', version: 1, key: 1, value: 'k1' },
    { kind: 'put', version: 1, key: 2, value: 'k2' }, // same version tie is deterministic by index
    { kind: 'put', version: 2, key: 3, value: 'k3' },
    { kind: 'put', version: 2, key: 4, value: 'k4' },
    { kind: 'put', version: 2, key: 5, value: 'k5-endpoint' },
    { kind: 'put', version: 2, key: 6, value: 'k6-outside' },
    { kind: 'deleteRange', version: 5, start: 2, end: 5 },
  ];
  const view = replayOperations(ops);
  assert.equal(view.get(1), 'k1'); // below start
  assert.equal(view.get(2), undefined);
  assert.equal(view.get(3), undefined);
  assert.equal(view.get(4), undefined);
  assert.equal(view.isDeleted(2), true);
  assert.equal(view.isDeleted(4), true);
  assert.equal(view.get(5), 'k5-endpoint'); // key === end is excluded from [2,5)
  assert.equal(view.get(6), 'k6-outside');
});

test('ReplayView exposes entries, tombstones, object form and size', () => {
  const view = replayOperations([
    { kind: 'put', version: 1, key: 'a', value: 1 },
    { kind: 'put', version: 2, key: 'b', value: 2 },
    { kind: 'deleteRange', version: 3, start: 'a', end: 'b' }, // lexicographic ['a','b') deletes only 'a'
  ]);
  assert.equal(view.size, 1);
  assert.deepEqual(view.keys(), ['b']);
  assert.deepEqual(view.toObject(), { b: 2 });
  assert.deepEqual(view.tombstones(), [{ key: 'a', version: 3 }]);
  assert.deepEqual(view.sortedEntries(), [{ key: 'b', value: 2, version: 2 }]);
});

test('replay does not mutate the caller input order and reports skipped future ops', () => {
  const ops = [
    { kind: 'put', version: 9, key: 'x', value: '9' },
    { kind: 'put', version: 1, key: 'x', value: '1' },
  ];
  const versionsBefore = ops.map((o) => o.version);
  const view = replayOperations(ops, { atVersion: 5 });
  assert.deepEqual(ops.map((o) => o.version), versionsBefore);
  assert.equal(view.appliedOperations.length, 1);
  assert.equal(view.skippedOperations.length, 1);
  assert.equal(view.get('x'), '1');
});

test('invalid operations throw clear errors', () => {
  assert.throws(() => normalizeOperation({ kind: 'frobnicate', version: 1 }), /Unknown operation kind/);
  assert.throws(() => normalizeOperation({ kind: 'put', version: 'v1', key: 'k' }), /safe-integer version/);
  assert.throws(() => normalizeOperation({ kind: 'put', version: 1 }), /missing 'key'/);
  assert.throws(
    () => normalizeOperation({ kind: 'deleteRange', version: 1, start: 9, end: 2 }),
    /invalid half-open/
  );
});

test('property: seeded random arrival permutations produce identical snapshots at every version', () => {
  const base = [
    { kind: 'put', version: 1, key: 1, value: 'p1' },
    { kind: 'put', version: 2, key: 2, value: 'p2' },
    { kind: 'put', version: 3, key: 1, value: 'p3' },
    { kind: 'deleteRange', version: 4, start: 1, end: 3 },
    { kind: 'put', version: 5, key: 2, value: 'p5' },
    { kind: 'put', version: 6, key: 3, value: 'p6' },
    { kind: 'deleteRange', version: 7, start: 0, end: 10 },
    { kind: 'put', version: 8, key: 1, value: 'p8' },
  ];
  const reference = replayOperations(base);
  const refLive = reference.sortedEntries();
  const refTomb = reference.tombstones();

  for (let seed = 1; seed <= 20; seed += 1) {
    const rand = mulberry32(seed * 7919);
    const shuffled = permute(base, rand);
    const view = replayOperations(shuffled);
    assert.deepEqual(view.sortedEntries(), refLive, `live mismatch for seed ${seed}`);
    assert.deepEqual(view.tombstones(), refTomb, `tombstone mismatch for seed ${seed}`);
  }
});
