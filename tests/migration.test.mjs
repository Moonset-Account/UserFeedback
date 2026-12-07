import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createMigrationReplay } from '../src/index.js';

// ---------------------------------------------------------------------------
// Synthetic migration scenario
//
// Key space [0, 20) (half-open) splits at 10:
//   left node  owns [0, 10)
//   right node owns [10, 20)
//
// The global log has dense total-order versions 1..10. The `operations` array
// is fed in FULLY REVERSED arrival order (newest version first, oldest last),
// which deliberately interleaves:
//   * the v1 old write of key 1 arriving AFTER the v8 high rewrite;
//   * old point writes v2/v3/v4 arriving AFTER the v5 cross-boundary delete;
//   * the v6/v7 rewrites arriving BEFORE the v5 delete in ingestion order.
// Replay must order everything by version, not arrival.
// ---------------------------------------------------------------------------

const TOPOLOGY = { start: 0, end: 20, split: 10 };

const BY_VERSION = new Map([
  [1, { kind: 'put', version: 1, key: 1, value: 'L-k1-v1' }],
  [2, { kind: 'put', version: 2, key: 12, value: 'R-k12-v2' }],
  [3, { kind: 'put', version: 3, key: 5, value: 'L-k5-v3' }],
  [4, { kind: 'put', version: 4, key: 14, value: 'R-k14-v4' }],
  [5, { kind: 'deleteRange', version: 5, start: 5, end: 15 }], // crosses split 10
  [6, { kind: 'put', version: 6, key: 5, value: 'L-k5-v6-rewrite' }],
  [7, { kind: 'put', version: 7, key: 14, value: 'R-k14-v7-rewrite' }],
  [8, { kind: 'put', version: 8, key: 1, value: 'L-k1-v8-high' }],
  [9, { kind: 'put', version: 9, key: 15, value: 'R-k15-v9-endpoint' }],
  [10, { kind: 'put', version: 10, key: 2, value: 'L-k2-v10' }],
]);

// Newest first -> oldest last (the v1 late old write is the final arrival).
const REVERSED_ARRIVAL = [10, 9, 8, 7, 6, 5, 4, 3, 2, 1];
const reversedOperations = REVERSED_ARRIVAL.map((v) => BY_VERSION.get(v));
const orderedOperations = [...BY_VERSION.values()];

const GAPPED_RECEIVED = {
  left: [{ from: 1, to: 4 }, { from: 6, to: 10 }], // exact gap [5,5] = delete version
  right: [{ from: 1, to: 10 }],
};
const COMPLETE_RECEIVED = {
  left: [[1, 10]],
  right: [[1, 10]],
};

function unionSideEntries(result) {
  return [
    ...result.sideViews.left.sortedEntries(),
    ...result.sideViews.right.sortedEntries(),
  ].sort((a, b) => (a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
}

function unionSideTombstones(result) {
  return [
    ...result.sideViews.left.tombstones(),
    ...result.sideViews.right.tombstones(),
  ].sort((a, b) => (a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
}

function sortedTombstones(tombstones) {
  return [...tombstones].sort((a, b) => (a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
}

test('split plan routes point writes by ownership and splits the cross delete into two covering fragments', () => {
  const session = createMigrationReplay({
    interval: TOPOLOGY,
    operations: reversedOperations,
    received: GAPPED_RECEIVED,
  });

  const leftPutVersions = session.plan.routes.left.puts.map((o) => o.version).sort((a, b) => a - b);
  const rightPutVersions = session.plan.routes.right.puts.map((o) => o.version).sort((a, b) => a - b);
  assert.deepEqual(leftPutVersions, [1, 3, 6, 8, 10]); // keys 1,5,5,1,2 -> [0,10)
  assert.deepEqual(rightPutVersions, [2, 4, 7, 9]); // keys 12,14,14,15 -> [10,20)

  assert.equal(session.plan.routes.left.deleteFragments.length, 1);
  assert.equal(session.plan.routes.right.deleteFragments.length, 1);
  assert.deepEqual(session.plan.routes.left.deleteFragments[0], {
    kind: 'deleteRange',
    version: 5,
    start: 5,
    end: 10,
    side: 'left',
    sourceVersion: 5,
  });
  assert.deepEqual(session.plan.routes.right.deleteFragments[0], {
    kind: 'deleteRange',
    version: 5,
    start: 10,
    end: 15,
    side: 'right',
    sourceVersion: 5,
  });

  const plan = session.plan.deletePlans.find((d) => d.version === 5);
  assert.equal(plan.crosses, true);
  assert.deepEqual(plan.fragments.map((f) => [f.side, f.range]), [
    ['left', { start: 5, end: 10 }],
    ['right', { start: 10, end: 15 }],
  ]);
  // Each fragment explicitly covers the OLD point values on its own side.
  assert.deepEqual(plan.fragments[0].covers, [
    { version: 3, key: 5, value: 'L-k5-v3' },
  ]);
  assert.deepEqual(plan.fragments[1].covers, [
    { version: 2, key: 12, value: 'R-k12-v2' },
    { version: 4, key: 14, value: 'R-k14-v4' },
  ]);
});

test('status reports highest common version 4 and the exact blocking interval [5,5] on left', () => {
  const session = createMigrationReplay({
    interval: TOPOLOGY,
    operations: reversedOperations,
    received: GAPPED_RECEIVED,
  });
  const status = session.status();
  assert.equal(status.versionStart, 1);
  assert.equal(status.versionEnd, 10);
  assert.equal(status.highestCommonVersion, 4);
  assert.equal(status.commonPrefixEnd, 4);
  assert.deepEqual(status.blockers, [{ side: 'left', range: { from: 5, to: 5 } }]);
  assert.deepEqual(status.sides.find((s) => s.side === 'left').gaps, [{ from: 5, to: 5 }]);
  assert.deepEqual(status.sides.find((s) => s.side === 'right').gaps, []);
});

test('read(4) is publishable and replays the pre-delete historical version correctly', () => {
  const session = createMigrationReplay({
    interval: TOPOLOGY,
    operations: reversedOperations,
    received: GAPPED_RECEIVED,
  });
  const result = session.read(4);
  assert.equal(result.published, true);
  assert.equal(result.highestCommonVersion, 4);
  assert.deepEqual(result.blockers, []);

  const view = result.view;
  assert.equal(view.get(1), 'L-k1-v1'); // v8 is still future at t=4
  assert.equal(view.get(5), 'L-k5-v3');
  assert.equal(view.get(12), 'R-k12-v2');
  assert.equal(view.get(14), 'R-k14-v4');
  assert.equal(view.size, 4);

  // Per-side historical views partition the same state.
  assert.equal(result.sideViews.left.get(1), 'L-k1-v1');
  assert.equal(result.sideViews.left.get(5), 'L-k5-v3');
  assert.equal(result.sideViews.right.get(12), 'R-k12-v2');
  assert.equal(result.sideViews.right.get(14), 'R-k14-v4');
});

test('read(5) is blocked by the [5,5] gap while replay shows the split delete covering both sides', () => {
  const session = createMigrationReplay({
    interval: TOPOLOGY,
    operations: reversedOperations,
    received: GAPPED_RECEIVED,
  });
  const result = session.read(5);
  assert.equal(result.published, false);
  assert.deepEqual(result.blockers, [{ side: 'left', range: { from: 5, to: 5 } }]);

  // Unified oracle view at the delete version.
  assert.equal(result.view.get(1), 'L-k1-v1');
  assert.equal(result.view.isDeleted(5), true);
  assert.equal(result.view.deleteVersion(5), 5); // old v3 shadowed by v5 despite late arrival
  assert.equal(result.view.isDeleted(12), true);
  assert.equal(result.view.isDeleted(14), true);

  // Left fragment [5,10) covers old key 5.
  assert.equal(result.sideViews.left.isDeleted(5), true);
  assert.equal(result.sideViews.left.deleteVersion(5), 5);
  // Right fragment [10,15) covers old keys 12 and 14.
  assert.equal(result.sideViews.right.isDeleted(12), true);
  assert.equal(result.sideViews.right.isDeleted(14), true);
  // Half-open endpoint key 15 is outside [10,15): not deleted, and its v9
  // write is still future at t=5.
  assert.equal(result.sideViews.right.isDeleted(15), false);
  assert.equal(result.sideViews.right.has(15), false);
});

test('at the tip: late old write stays shadowed by v8, rewrites survive the delete, endpoint survives', () => {
  const session = createMigrationReplay({
    interval: TOPOLOGY,
    operations: reversedOperations,
    received: GAPPED_RECEIVED,
  });
  const result = session.read(10);
  // Coverage gate fails for t=10 because left missed version 5.
  assert.equal(result.published, false);
  assert.deepEqual(result.blockers, [{ side: 'left', range: { from: 5, to: 5 } }]);

  const view = result.view;
  // v1 arrived last but its lower version cannot resurrect over v8.
  assert.equal(view.get(1), 'L-k1-v8-high');
  assert.equal(view.getEntry(1).version, 8);
  assert.equal(view.get(2), 'L-k2-v10');
  // v5 delete shadowed v3; the v6 newer rewrite is visible.
  assert.equal(view.get(5), 'L-k5-v6-rewrite');
  assert.equal(view.getEntry(5).version, 6);
  // v5 delete shadowed v4; the v7 newer rewrite is visible.
  assert.equal(view.get(14), 'R-k14-v7-rewrite');
  assert.equal(view.getEntry(14).version, 7);
  // Key 15 equals the delete end, so the cross delete never covers it; v9 lives.
  assert.equal(view.get(15), 'R-k15-v9-endpoint');
  // Key 12 has no post-delete rewrite -> remains a v5 tombstone.
  assert.equal(view.get(12), undefined);
  assert.equal(view.isDeleted(12), true);
  assert.deepEqual(view.tombstones(), [{ key: 12, version: 5 }]);
});

test('per-side replay union equals unified replay at every historical version (split correctness)', () => {
  const session = createMigrationReplay({
    interval: TOPOLOGY,
    operations: reversedOperations,
    received: GAPPED_RECEIVED,
  });
  for (let t = 1; t <= 10; t += 1) {
    const result = session.read(t);
    assert.deepEqual(unionSideEntries(result), result.view.sortedEntries(), `live union mismatch at t=${t}`);
    assert.deepEqual(unionSideTombstones(result), sortedTombstones(result.view.tombstones()), `tombstone union mismatch at t=${t}`);
  }
});

test('arrival permutation independence: reversed feed and version-ordered feed converge', () => {
  const gapped = createMigrationReplay({ interval: TOPOLOGY, operations: reversedOperations, received: GAPPED_RECEIVED });
  const ordered = createMigrationReplay({ interval: TOPOLOGY, operations: orderedOperations, received: GAPPED_RECEIVED });
  for (const t of [1, 4, 5, 6, 7, 8, 9, 10]) {
    assert.deepEqual(gapped.replay(t).sortedEntries(), ordered.replay(t).sortedEntries(), `entries t=${t}`);
    assert.deepEqual(gapped.replay(t).tombstones(), ordered.replay(t).tombstones(), `tombstones t=${t}`);
  }
  assert.deepEqual(gapped.status(), ordered.status());
});

test('complete coverage publishes the tip and readHighest returns a published view', () => {
  const session = createMigrationReplay({
    interval: TOPOLOGY,
    operations: reversedOperations,
    received: COMPLETE_RECEIVED,
  });
  const status = session.status();
  assert.equal(status.highestCommonVersion, 10);
  assert.deepEqual(status.blockers, []);

  const highest = session.readHighest();
  assert.equal(highest.requestedVersion, 10);
  assert.equal(highest.published, true);
  assert.deepEqual(highest.blockers, []);
  assert.equal(highest.view.get(1), 'L-k1-v8-high');
  assert.equal(highest.view.get(5), 'L-k5-v6-rewrite');
  assert.equal(highest.view.get(14), 'R-k14-v7-rewrite');
  assert.equal(highest.view.get(15), 'R-k15-v9-endpoint');
  assert.deepEqual(highest.view.tombstones(), [{ key: 12, version: 5 }]);

  // Historical reads under complete coverage are all publishable and exact.
  const at6 = session.read(6);
  assert.equal(at6.published, true);
  assert.equal(at6.view.get(5), 'L-k5-v6-rewrite'); // rewrite at v6 already visible
  assert.equal(at6.view.isDeleted(14), true); // v7 rewrite is future
  assert.equal(at6.view.get(1), 'L-k1-v1'); // v8 high rewrite is future
  assert.equal(at6.view.has(15), false); // v9 is future and delete excluded the key anyway

  const at9 = session.read(9);
  assert.equal(at9.published, true);
  assert.equal(at9.view.get(1), 'L-k1-v8-high');
  assert.equal(at9.view.get(15), 'R-k15-v9-endpoint');
  assert.equal(at9.view.has(2), false); // v10 is future
});

test('multiple simultaneous gaps on both sides produce exact ordered blockers for a target', () => {
  const ops = orderedOperations;
  const session = createMigrationReplay({
    interval: TOPOLOGY,
    operations: ops,
    received: {
      left: [[1, 3], [6, 10]], // missing [4,5]
      right: [[1, 2], [5, 10]], // missing [3,4]
    },
  });

  const status = session.status();
  assert.equal(status.highestCommonVersion, 2);
  // Bottleneck is right (prefix ends at 2); its first gap blocks the frontier.
  assert.deepEqual(status.blockers, [{ side: 'right', range: { from: 3, to: 4 } }]);

  const blocked = session.read(8);
  assert.equal(blocked.published, false);
  assert.deepEqual(blocked.blockers, [
    { side: 'left', range: { from: 4, to: 5 } },
    { side: 'right', range: { from: 3, to: 4 } },
  ]);

  const at2 = session.read(2);
  assert.equal(at2.published, true);
  assert.deepEqual(at2.blockers, []);
  assert.equal(at2.view.size, 2); // only v1 k1 and v2 k12
});

test('string-key topology works end to end with the default lexicographic comparator', () => {
  const session = createMigrationReplay({
    interval: { start: 'k-00', end: 'k-10', split: 'k-05' },
    operations: [
      { kind: 'put', version: 1, key: 'k-01', value: 'left-old' },
      { kind: 'put', version: 2, key: 'k-07', value: 'right-old' },
      { kind: 'deleteRange', version: 3, start: 'k-03', end: 'k-08' }, // crosses k-05
      { kind: 'put', version: 4, key: 'k-04', value: 'left-new' },
      { kind: 'put', version: 5, key: 'k-07', value: 'right-new' },
    ],
    received: { left: [[1, 5]], right: [[1, 5]] },
  });

  const deletePlan = session.plan.deletePlans[0];
  assert.deepEqual(deletePlan.fragments.map((f) => f.range), [
    { start: 'k-03', end: 'k-05' },
    { start: 'k-05', end: 'k-08' },
  ]);
  assert.deepEqual(deletePlan.fragments[1].covers.map((c) => c.key), ['k-07']);

  const tip = session.read(5);
  assert.equal(tip.published, true);
  // k-01 is outside the delete and survives on the left.
  assert.equal(tip.view.get('k-01'), 'left-old');
  // k-04 is inside the left fragment [k-03,k-05) and rewritten at v4.
  assert.equal(tip.view.get('k-04'), 'left-new');
  // k-07 held the old right value (v2), was shadowed by the v3 right fragment,
  // and the v5 newer rewrite is visible again.
  assert.equal(tip.view.get('k-07'), 'right-new');
  assert.equal(tip.view.getEntry('k-07').version, 5);
  assert.equal(session.read(3).sideViews.right.isDeleted('k-07'), true);
  assert.equal(session.read(4).sideViews.right.isDeleted('k-07'), true); // v5 still future
});

test('read rejects targets outside the known log domain', () => {
  const session = createMigrationReplay({
    interval: TOPOLOGY,
    operations: [
      { kind: 'put', version: 1, key: 1, value: 'a' },
      { kind: 'put', version: 3, key: 2, value: 'b' },
    ],
    received: { left: [[1, 3]], right: [[1, 3]] },
  });
  assert.throws(() => session.read(0), /before log start/);
  assert.throws(() => session.read(4), /beyond the known log tip 3/);
  assert.throws(() => session.read('2'), /safe integer/);
  // Boundary targets at both ends are valid.
  assert.equal(session.read(1).published, true);
  assert.equal(session.read(3).published, true);
});

test('out-of-range point writes fail fast by default and are collectable in collect mode', () => {
  assert.throws(
    () => createMigrationReplay({
      interval: TOPOLOGY,
      operations: [{ kind: 'put', version: 1, key: 999, value: 'outside' }],
      received: { left: [], right: [] },
    }),
    /outside migrated interval/
  );

  const session = createMigrationReplay({
    interval: TOPOLOGY,
    operations: [{ kind: 'put', version: 1, key: 999, value: 'outside' }],
    received: { left: [], right: [] },
    outOfRange: 'collect',
  });
  assert.equal(session.plan.unrouted.length, 1);
  assert.equal(session.replay().get(999), 'outside'); // unified oracle still contains it
});
