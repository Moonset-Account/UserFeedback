import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  parseVersionRange,
  normalizeLogRanges,
  missingIntervals,
  contiguousPrefixEnd,
  assessReadiness,
  evaluateTarget,
} from '../src/index.js';

test('parseVersionRange accepts tuple and object forms and validates integers', () => {
  assert.deepEqual(parseVersionRange([3, 7]), { from: 3, to: 7 });
  assert.deepEqual(parseVersionRange({ from: 3, to: 7 }), { from: 3, to: 7 });
  assert.deepEqual(parseVersionRange({ start: 3, end: 7 }), { from: 3, to: 7 });
  assert.throws(() => parseVersionRange([1]), /expected \[from, to\]/);
  assert.throws(() => parseVersionRange({ from: 2, to: 1 }), /from 2 is greater than to 1/);
  assert.throws(() => parseVersionRange({ from: 1.5, to: 3 }), /safe integers/);
});

test('normalizeLogRanges sorts, merges overlaps and merges adjacent integer ranges', () => {
  // Unsorted input with overlap and an adjacent pair [4,8] + [9,12].
  const merged = normalizeLogRanges([
    [9, 12],
    { from: 1, to: 5 },
    { start: 4, end: 8 },
  ]);
  assert.deepEqual(merged, [{ from: 1, to: 12 }]);

  assert.deepEqual(normalizeLogRanges([[1, 3], [5, 7]]), [
    { from: 1, to: 3 },
    { from: 5, to: 7 },
  ]);
  // Adjacent: [1,5] and [6,10] leave no missing integer version.
  assert.deepEqual(normalizeLogRanges([[1, 5], [6, 10]]), [{ from: 1, to: 10 }]);
  assert.deepEqual(normalizeLogRanges([]), []);
});

test('missingIntervals returns exact complement intervals inside the domain', () => {
  const covered = normalizeLogRanges([[1, 5], [8, 10]]);
  assert.deepEqual(missingIntervals(covered, 1, 12), [
    { from: 6, to: 7 },
    { from: 11, to: 12 },
  ]);
  assert.deepEqual(missingIntervals(covered, 1, 10), [{ from: 6, to: 7 }]);
  assert.deepEqual(missingIntervals(normalizeLogRanges([[1, 10]]), 1, 10), []);
  // Missing prefix.
  assert.deepEqual(missingIntervals(normalizeLogRanges([[3, 10]]), 1, 10), [{ from: 1, to: 2 }]);
});

test('contiguousPrefixEnd measures the gap-free prefix run', () => {
  assert.equal(contiguousPrefixEnd(normalizeLogRanges([[1, 7], [9, 12]]), 1), 7);
  assert.equal(contiguousPrefixEnd(normalizeLogRanges([[3, 10]]), 1), 0); // versionStart - 1
  assert.equal(contiguousPrefixEnd([], 1), 0);
});

test('assessReadiness: both sides complete over the log domain -> common tip, no blockers', () => {
  const report = assessReadiness({
    coverage: { left: [[1, 10]], right: [{ from: 1, to: 10 }] },
    versionStart: 1,
    versionEnd: 10,
  });
  assert.equal(report.highestCommonVersion, 10);
  assert.equal(report.commonPrefixEnd, 10);
  assert.deepEqual(report.blockers, []);
  assert.deepEqual(report.sides[0].gaps, []);
  assert.deepEqual(report.sides[1].gaps, []);
});

test('assessReadiness: one side has a single exact gap [8,8] -> H=7 and that interval blocks', () => {
  const report = assessReadiness({
    coverage: {
      left: [[1, 7], [9, 12]],
      right: [[1, 12]],
    },
    versionStart: 1,
    versionEnd: 12,
  });
  assert.equal(report.highestCommonVersion, 7);
  assert.deepEqual(report.blockers, [{ side: 'left', range: { from: 8, to: 8 } }]);
  assert.deepEqual(report.sides.find((s) => s.side === 'left').gaps, [{ from: 8, to: 8 }]);
  assert.deepEqual(report.sides.find((s) => s.side === 'right').gaps, []);
});

test('assessReadiness: staggered gaps make the bottleneck side the only frontier blocker', () => {
  const report = assessReadiness({
    coverage: {
      left: [[1, 5], [8, 10]], // gaps [6,7] and tail [11,12]
      right: [[1, 3], [6, 12]], // gap [4,5]
    },
    versionStart: 1,
    versionEnd: 12,
  });
  assert.equal(report.highestCommonVersion, 3);
  // Right is the bottleneck (prefix ends at 3); its first gap is the exact
  // interval that must be filled to advance the common watermark.
  assert.deepEqual(report.blockers, [{ side: 'right', range: { from: 4, to: 5 } }]);
  const left = report.sides.find((s) => s.side === 'left');
  const right = report.sides.find((s) => s.side === 'right');
  assert.deepEqual(left.gaps, [
    { from: 6, to: 7 },
    { from: 11, to: 12 },
  ]);
  assert.deepEqual(right.gaps, [{ from: 4, to: 5 }]);
});

test('assessReadiness: missing prefix on one side yields null common version and prefix blocker', () => {
  const report = assessReadiness({
    coverage: { left: [[1, 10]], right: [[3, 10]] },
    versionStart: 1,
    versionEnd: 10,
  });
  assert.equal(report.commonPrefixEnd, 0);
  assert.equal(report.highestCommonVersion, null);
  assert.deepEqual(report.blockers, [{ side: 'right', range: { from: 1, to: 2 } }]);
});

test('assessReadiness accepts array-form coverage entries', () => {
  const report = assessReadiness({
    coverage: [
      { side: 'left', ranges: [[1, 4]] },
      { side: 'right', ranges: [[1, 4]] },
    ],
    versionStart: 1,
    versionEnd: 4,
  });
  assert.equal(report.highestCommonVersion, 4);
  assert.deepEqual(report.blockers, []);
  assert.deepEqual(report.sides.map((s) => s.side), ['left', 'right']);
});

test('evaluateTarget gates exactly on gaps inside [versionStart, target]', () => {
  const coverage = { left: [[1, 4], [6, 10]], right: [[1, 10]] };

  const at4 = evaluateTarget({ coverage, targetVersion: 4 });
  assert.equal(at4.publishable, true);
  assert.deepEqual(at4.blockers, []);

  const at8 = evaluateTarget({ coverage, targetVersion: 8 });
  assert.equal(at8.publishable, false);
  assert.deepEqual(at8.blockers, [{ side: 'left', range: { from: 5, to: 5 } }]);

  // A later gap does not block an earlier historical target.
  const early = evaluateTarget({
    coverage: { left: [[1, 2]], right: [[1, 2], [6, 10]] },
    targetVersion: 2,
  });
  assert.equal(early.publishable, true);

  // Missing prefix blocks even target = versionStart.
  const prefix = evaluateTarget({ coverage: { left: [[2, 9]], right: [[1, 9]] }, targetVersion: 1 });
  assert.equal(prefix.publishable, false);
  assert.deepEqual(prefix.blockers, [{ side: 'left', range: { from: 1, to: 1 } }]);
});

test('evaluateTarget reports all per-side gaps in the requested window in side order', () => {
  const result = evaluateTarget({
    coverage: {
      left: [[1, 3], [6, 10]], // gap [4,5]
      right: [[1, 2], [5, 10]], // gap [3,4]
    },
    targetVersion: 8,
  });
  assert.equal(result.publishable, false);
  assert.deepEqual(result.blockers, [
    { side: 'left', range: { from: 4, to: 5 } },
    { side: 'right', range: { from: 3, to: 4 } },
  ]);
});
