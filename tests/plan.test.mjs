import { test } from 'node:test';
import assert from 'node:assert/strict';
import { planCandidates } from '../src/sparse-matmul.mjs';
import { left, right } from './fixtures.mjs';

test('plan is derived from coordinates alone and needs no coefficients', () => {
  const sparseLeft = [
    left(0, 0, undefined, 0),
    left(0, 1, undefined, 1),
    left(2, 1, undefined, 2),
    left(1, 2, undefined, 3),
  ];
  const sparseRight = [
    right(0, 3, undefined, 10),
    right(0, 5, undefined, 11),
    right(1, 3, undefined, 12),
    right(2, 4, undefined, 13),
  ];

  // Fragments without a `value` are accepted: structure is planned first.
  const plan = planCandidates(sparseLeft, sparseRight);

  assert.deepEqual(plan.rows, [
    { row: 0, candidateColumns: [3, 5] },
    { row: 1, candidateColumns: [4] },
    { row: 2, candidateColumns: [3] },
  ]);
});

test('plan ignores multiplication, arrival order and repeated coordinates', () => {
  const sparseLeft = [
    left(0, 0, undefined, 5),
    left(0, 1, undefined, 3),
    left(0, 0, undefined, 1), // repeated coordinate, different serial
  ];
  const sparseRight = [
    right(1, 4, undefined, 9),
    right(0, 4, undefined, 8),
    right(0, 7, undefined, 6),
    right(1, 4, undefined, 2), // repeated coordinate, different serial
  ];

  const plan = planCandidates(sparseLeft, sparseRight);
  assert.deepEqual(plan.rows, [{ row: 0, candidateColumns: [4, 7] }]);

  // Same plan with the fragments' physical order reversed.
  const reversedPlan = planCandidates(
    [...sparseLeft].reverse(),
    [...sparseRight].reverse(),
  );
  assert.deepEqual(reversedPlan, plan);
});

test('a row with no matching inner index has no candidate columns', () => {
  const plan = planCandidates(
    [left(0, 0, undefined, 0), left(3, 8, undefined, 1)],
    [right(0, 0, undefined, 10)],
  );
  assert.deepEqual(plan.rows, [
    { row: 0, candidateColumns: [0] },
    { row: 3, candidateColumns: [] },
  ]);
});

test('empty operands produce an empty plan', () => {
  assert.deepEqual(planCandidates([], []), { rows: [] });
});

test('plan validates coordinates and serials', () => {
  // `value` is optional for planning, so fragments without it are accepted.
  assert.deepEqual(
    planCandidates([{ i: 0, k: 0, seq: 0 }], [{ k: 0, j: 0, seq: 4 }]),
    { rows: [{ row: 0, candidateColumns: [0] }] },
  );
  assert.throws(() => planCandidates([{ i: 0, k: 0 }], []), /left\[0\]\.seq is required/);
  assert.throws(() => planCandidates({}, []), /left must be an array/);
  assert.throws(() => planCandidates([null], []), /left\[0\] must be a coordinate fragment object/);
});

test('duplicate serials are rejected because serials identify fragments', () => {
  assert.throws(
    () => planCandidates(
      [left(0, 0, undefined, 1), left(0, 1, undefined, 1)],
      [],
    ),
    /duplicate serial/,
  );
  assert.throws(
    () => planCandidates([], [right(0, 0, undefined, 1), right(0, 1, undefined, 1)]),
    /duplicate serial/,
  );
});

test('negative or non-integer coordinates are rejected', () => {
  assert.throws(() => planCandidates([left(-1, 0, undefined, 0)], []), /must be an integer/);
  assert.throws(() => planCandidates([left(0, 0.5, undefined, 0)], []), /must be an integer/);
  assert.throws(() => planCandidates([], [right(0, -2, undefined, 0)]), /must be an integer/);
});

test('missing coordinate fields are rejected', () => {
  assert.throws(() => planCandidates([{ i: 0, seq: 0 }], []), /left\[0\]\.k is required/);
  assert.throws(() => planCandidates([], [{ k: 0, seq: 0 }]), /right\[0\]\.j is required/);
});
