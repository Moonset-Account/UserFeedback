import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execute } from '../src/sparse-matmul.mjs';
import { cellAt, left, numericOps, right, stringOps } from './fixtures.mjs';

test('structural absence and a computed zero are different statuses', () => {
  // (0,0): candidates exist and the terms cancel exactly -> computed zero.
  // (0,1): no right fragment with inner index 0 and column 1 -> structural miss.
  const sparseLeft = [left(0, 0, 2, 0), left(0, 0, -2, 1)];
  const sparseRight = [right(0, 0, 5, 10), right(0, 0, 7, 11), right(1, 1, 9, 12)];

  const result = execute(sparseLeft, sparseRight, numericOps);

  const computed = result.cell(0, 0);
  assert.equal(computed.status, 'computed-zero');
  assert.equal(computed.value, 0);
  assert.equal(computed.contributions.length, 4);

  const structural = result.cell(0, 1);
  assert.deepEqual(structural, { status: 'structural-missing', row: 0, col: 1 });

  const absentRow = result.cell(5, 0);
  assert.deepEqual(absentRow, { status: 'structural-missing', row: 5, col: 0 });

  // Candidate structure lives in `rows`; only planned cells appear in `cells`.
  assert.deepEqual(result.rows, [{ row: 0, candidateColumns: [0] }]);
  assert.deepEqual(
    result.cells.map((cell) => [cell.row, cell.col, cell.isZero]),
    [[0, 0, true]],
  );
  assert.deepEqual(
    result.cells.map((cell) => cell.value),
    [0],
  );
});

test('zero products are still contributions and still count as computed zero', () => {
  const sparseLeft = [left(0, 0, 0, 0), left(0, 1, 3, 1)];
  const sparseRight = [right(0, 0, 9, 10), right(1, 0, 0, 11)];

  const result = execute(sparseLeft, sparseRight, numericOps);
  const cell = result.cell(0, 0);
  assert.equal(cell.status, 'computed-zero');
  assert.deepEqual(
    cell.contributions.map((c) => c.term),
    [0, 0],
  );
});

test('undefined values are rejected during execution but not during planning', () => {
  assert.throws(
    () => execute([left(0, 0, undefined, 0)], [right(0, 0, 1, 1)], numericOps),
    /left\[0\]\.value is required/,
  );
  assert.throws(
    () => execute([left(0, 0, 1, 0)], [right(0, 0, undefined, 1)], numericOps),
    /right\[0\]\.value is required/,
  );
});

test('ops must provide initial, multiply and accumulate', () => {
  assert.throws(() => execute([], [], {}), /ops\.multiply must be a function/);
  assert.throws(
    () => execute([], [], { multiply: (a, b) => a * b, accumulate: (a, b) => a + b }),
    /ops\.initial must be a function/,
  );
  assert.throws(() => execute([], [], { multiply: 1, initial: () => 0, accumulate: () => 0 }),
    /ops\.multiply must be a function/);
  assert.throws(
    () => execute([left(0, 0, 1, 0)], [right(0, 0, 1, 1)],
      { multiply: (a, b) => a * b, initial: () => 0, accumulate: (a, b) => a + b, isZero: 1 }),
    /ops\.isZero must be a function/,
  );
});

test('ops receive the contribution metadata they need to explain order', () => {
  const seen = [];
  const initialCalls = [];
  const result = execute(
    [left(0, 0, 2, 7), left(0, 0, 3, 4)],
    [right(0, 0, 5, 10)],
    {
      initial: (coordinates) => {
        initialCalls.push(coordinates);
        return 100;
      },
      multiply: (a, b, meta) => {
        seen.push(['multiply', meta.k, meta.leftSeq, meta.rightSeq, meta.index]);
        return a * b;
      },
      accumulate: (acc, term, meta) => {
        seen.push(['accumulate', meta.k, meta.leftSeq, meta.rightSeq, meta.index]);
        return acc + term;
      },
    },
  );

  // The caller's initial value is the starting accumulator, once per cell.
  assert.equal(result.cell(0, 0).value, 125);
  assert.deepEqual(initialCalls, [{ row: 0, col: 0 }]);
  // canonical: left seq 4 before left seq 7.
  assert.deepEqual(seen, [
    ['multiply', 0, 4, 10, 0],
    ['accumulate', 0, 4, 10, 0],
    ['multiply', 0, 7, 10, 1],
    ['accumulate', 0, 7, 10, 1],
  ]);
});

test('string concatenation ops expose the exact contribution order', () => {
  const result = execute(
    [
      left(0, 1, 'c', 1), left(0, 0, 'a', 0), left(0, 0, 'b', 2),
      left(1, 1, 'e', 3), left(1, 0, 'd', 4),
    ],
    [
      right(0, 2, 'Y', 10), right(0, 0, 'X', 11),
      right(1, 0, 'Z', 12), right(1, 2, 'W', 13),
    ],
    stringOps,
  );

  const first = result.cell(0, 0);
  assert.equal(first.value, '<a*X>+<b*X>+<c*Z>');
  assert.deepEqual(first.contributions.map((c) => c.index), [0, 1, 2]);

  const second = result.cell(0, 2);
  assert.equal(second.value, '<a*Y>+<b*Y>+<c*W>');

  const rowOneColZero = result.cell(1, 0);
  assert.equal(rowOneColZero.value, '<d*X>+<e*Z>');

  const rowOneColTwo = result.cell(1, 2);
  assert.equal(rowOneColTwo.value, '<d*Y>+<e*W>');

  assert.deepEqual(result.rows, [
    { row: 0, candidateColumns: [0, 2] },
    { row: 1, candidateColumns: [0, 2] },
  ]);
});

test('inner index dominates serials in the canonical order', () => {
  const result = execute(
    [
      // Large serials on inner index 0, small serials on inner index 1.
      left(0, 0, 1, 100), left(0, 1, 1, 5),
      left(0, 0, 1, 101),
    ],
    [right(0, 3, 10, 200), right(1, 3, 10, 3)],
    numericOps,
  );

  assert.deepEqual(
    result.cell(0, 3).contributions.map((c) => [c.k, c.leftSeq, c.rightSeq]),
    [[0, 100, 200], [0, 101, 200], [1, 5, 3]],
  );
});

test('the plan handed to execution lives on the result and can explain candidates', () => {
  const sparseLeft = [left(0, 2, 4, 0), left(2, 2, 6, 1)];
  const sparseRight = [right(2, 0, 2, 10), right(2, 3, 5, 11)];

  const result = execute(sparseLeft, sparseRight, numericOps);
  assert.deepEqual(result.rows, [
    { row: 0, candidateColumns: [0, 3] },
    { row: 2, candidateColumns: [0, 3] },
  ]);
  assert.equal(cellAt(result, 0, 0).value, 8);
  assert.equal(cellAt(result, 0, 3).value, 20);
  assert.equal(cellAt(result, 2, 0).value, 12);
  assert.equal(cellAt(result, 2, 3).value, 30);
});
