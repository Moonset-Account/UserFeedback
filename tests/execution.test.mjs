import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execute, planCandidates } from '../src/sparse-matmul.mjs';
import { cellAt, left, numericOps, right } from './fixtures.mjs';

/**
 * Two duplicated coordinates on each side:
 *   left  (0,0): serials 0 and 3
 *   right (0,1): serials 10 and 11
 * so output (0,1) must receive 2 * 2 = 4 contributions, not 1.
 */
const duplicatedLeft = [
  left(0, 0, 2, 0),
  left(0, 0, 5, 3),
  left(0, 1, 7, 1),
];
const duplicatedRight = [
  right(0, 1, 3, 11),
  right(0, 1, 4, 10),
  right(1, 1, 6, 12),
];

test('repeated coordinates stay separate contributions', () => {
  const result = execute(duplicatedLeft, duplicatedRight, numericOps);
  const cell = cellAt(result, 0, 1);

  assert.equal(cell.value, 2 * 3 + 2 * 4 + 5 * 3 + 5 * 4 + 7 * 6);
  assert.deepEqual(
    cell.contributions.map((c) => [c.k, c.leftSeq, c.rightSeq]),
    [
      [0, 0, 10], [0, 0, 11], [0, 3, 10], [0, 3, 11],
      [1, 1, 12],
    ],
  );
  assert.deepEqual(
    cell.contributions.map((c) => c.term),
    [8, 6, 20, 15, 42],
  );
});

test('canonical order is inner index, left serial, right serial', () => {
  const result = execute(duplicatedLeft, duplicatedRight, numericOps);
  const cell = cellAt(result, 0, 1);
  for (let i = 1; i < cell.contributions.length; i += 1) {
    const previous = cell.contributions[i - 1];
    const current = cell.contributions[i];
    const ordered =
      previous.k < current.k ||
      (previous.k === current.k && previous.leftSeq < current.leftSeq) ||
      (previous.k === current.k && previous.leftSeq === current.leftSeq &&
        previous.rightSeq <= current.rightSeq);
    assert.ok(ordered, `contribution ${i} violates canonical order`);
  }
});

test('result is independent of the physical arrival order of fragments', () => {
  const baseline = execute(duplicatedLeft, duplicatedRight, numericOps);
  const shuffledLeft = [
    duplicatedLeft[1], duplicatedLeft[0], duplicatedLeft[2],
  ];
  const shuffledRight = [
    duplicatedRight[2], duplicatedRight[0], duplicatedRight[1],
  ];

  const shuffled = execute(shuffledLeft, shuffledRight, numericOps);
  assert.equal(cellAt(shuffled, 0, 1).value, cellAt(baseline, 0, 1).value);
  assert.deepEqual(
    cellAt(shuffled, 0, 1).contributions.map((c) => [c.k, c.leftSeq, c.rightSeq]),
    cellAt(baseline, 0, 1).contributions.map((c) => [c.k, c.leftSeq, c.rightSeq]),
  );

  // Symmetric structural plan as well.
  assert.deepEqual(planCandidates(shuffledLeft, shuffledRight), planCandidates(duplicatedLeft, duplicatedRight));
});

test('a custom / arrival order changes the accumulated result', () => {
  // The three terms cancel only in exact arithmetic: 1e16, -1e16 and 1.
  const cancellationLeft = [
    left(0, 0, 1e16, 0),
    left(0, 0, -1e16, 1),
    left(0, 0, 1, 2),
  ];
  const cancellationRight = [right(0, 0, 1, 50)];

  // Canonical order follows serially: 1e16, -1e16, 1 -> 1.
  const canonical = execute(cancellationLeft, cancellationRight, numericOps);
  assert.equal(cellAt(canonical, 0, 0).value, 1);

  // Arrival order puts 1 first, so 1 + 1e16 loses the 1: -> 0.
  const arrivedInOrder = execute(
    [cancellationLeft[2], cancellationLeft[0], cancellationLeft[1]],
    cancellationRight,
    numericOps,
    { termOrder: 'arrival' },
  );
  assert.equal(cellAt(arrivedInOrder, 0, 0).value, 0);

  // The canonical result does not change when the same fragments arrive shuffled.
  const shuffled = execute(
    [cancellationLeft[2], cancellationLeft[0], cancellationLeft[1]],
    cancellationRight,
    numericOps,
  );
  assert.equal(cellAt(shuffled, 0, 0).value, 1);

  // A custom comparator gets the same observable control.
  const descending = execute(cancellationLeft, cancellationRight, numericOps, {
    termOrder: (a, b) => b.leftSeq - a.leftSeq,
  });
  assert.equal(cellAt(descending, 0, 0).value, 0);
});
