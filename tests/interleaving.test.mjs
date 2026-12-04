import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  execute,
  mergeBlocks,
  planCandidates,
  verifyBlockConsistency,
} from '../src/sparse-matmul.mjs';
import {
  cellAt,
  firstCell,
  left,
  numericOps,
  reorder,
  right,
  stringOps,
} from './fixtures.mjs';

/**
 * Interleavings, duplicate coordinates across the inner dimension, and
 * structure/zero edge cases that are easy to get wrong.
 */

test('a duplicated inner index multiplies contributions, not merges them', () => {
  // left has (0,5) twice, right has (5,9) twice -> 4 terms.
  const result = execute(
    [left(0, 5, 1, 0), left(0, 5, 2, 1), left(0, 3, 7, 2)],
    [right(5, 9, 10, 0), right(5, 9, 20, 1), right(3, 9, 30, 2)],
    numericOps,
  );

  const cell = cellAt(result, 0, 9);
  assert.deepEqual(
    cell.contributions.map((c) => [c.k, c.leftSeq, c.rightSeq, c.term]),
    [
      [3, 2, 2, 210],
      [5, 0, 0, 10], [5, 0, 1, 20],
      [5, 1, 0, 20], [5, 1, 1, 40],
    ],
  );
  assert.equal(cell.value, 300);
  // Candidate structure is one coordinate, not one entry.
  assert.deepEqual(result.rows, [{ row: 0, candidateColumns: [9] }]);
});

test('interleaving rows across several inner indices keeps per-cell order isolated', () => {
  const sparseLeft = [
    left(0, 2, 1, 10),
    left(1, 0, 2, 11),
    left(0, 0, 3, 12),
    left(1, 2, 4, 13),
    left(0, 1, 5, 14),
  ];
  const sparseRight = [
    right(2, 0, 6, 20),
    right(1, 1, 7, 21),
    right(0, 2, 8, 22),
    right(2, 1, 9, 23),
  ];

  const result = execute(sparseLeft, sparseRight, numericOps);

  assert.deepEqual(result.rows, [
    { row: 0, candidateColumns: [0, 1, 2] },
    // Row 1 has inners 0 and 2; inner 0 reaches column 2, inner 2 reaches 0 and 1.
    { row: 1, candidateColumns: [0, 1, 2] },
  ]);

  assert.deepEqual(
    cellAt(result, 0, 0).contributions.map((c) => [c.k, c.leftSeq, c.rightSeq, c.term]),
    [[2, 10, 20, 6]],
  );
  assert.equal(cellAt(result, 0, 0).value, 6);

  assert.deepEqual(
    cellAt(result, 0, 1).contributions.map((c) => [c.k, c.leftSeq, c.rightSeq, c.term]),
    [[1, 14, 21, 35], [2, 10, 23, 9]],
  );
  assert.equal(cellAt(result, 0, 1).value, 44);

  assert.deepEqual(
    cellAt(result, 0, 2).contributions.map((c) => [c.k, c.leftSeq, c.rightSeq, c.term]),
    [[0, 12, 22, 24]],
  );
  assert.equal(cellAt(result, 0, 2).value, 24);

  // Row 1 only uses inner indices 0 and 2, each with a single contribution.
  assert.deepEqual(
    cellAt(result, 1, 0).contributions.map((c) => [c.k, c.leftSeq, c.rightSeq, c.term]),
    [[2, 13, 20, 24]],
  );
  assert.equal(cellAt(result, 1, 0).value, 24);

  assert.deepEqual(
    cellAt(result, 1, 1).contributions.map((c) => [c.k, c.leftSeq, c.rightSeq, c.term]),
    [[2, 13, 23, 36]],
  );
  assert.equal(cellAt(result, 1, 1).value, 36);

  assert.deepEqual(
    cellAt(result, 1, 2).contributions.map((c) => [c.k, c.leftSeq, c.rightSeq, c.term]),
    [[0, 11, 22, 16]],
  );
  assert.equal(cellAt(result, 1, 2).value, 16);
});

test('reordering fragments leaves canonical contributions untouched', () => {
  const sparseLeft = [
    left(0, 0, 1, 0), left(0, 1, 2, 1), left(0, 0, 3, 2), left(0, 1, 4, 3),
  ];
  const sparseRight = [
    right(0, 0, 5, 10), right(1, 0, 6, 11), right(0, 0, 7, 12), right(1, 0, 8, 13),
  ];

  const baseline = execute(sparseLeft, sparseRight, numericOps);
  const signature = cellAt(baseline, 0, 0).contributions
    .map((c) => [c.k, c.leftSeq, c.rightSeq, c.term]);

  // The right fragments only need a consistent reordering of the same array;
  // serials stay attached to their values, so shuffle index pairs together.
  const shuffledRight = (order) => order.map((index) => sparseRight[index]);
  const cases = [
    [[3, 2, 1, 0], [3, 2, 1, 0]],
    [[1, 3, 0, 2], [2, 1, 3, 0]],
    [[2, 0, 3, 1], [1, 3, 0, 2]],
  ];

  for (const [leftOrder, rightOrder] of cases) {
    const shuffled = execute(
      reorder(sparseLeft, leftOrder),
      shuffledRight(rightOrder),
      numericOps,
    );
    assert.deepEqual(
      cellAt(shuffled, 0, 0).contributions.map((c) => [c.k, c.leftSeq, c.rightSeq, c.term]),
      signature,
    );
    assert.equal(cellAt(shuffled, 0, 0).value, cellAt(baseline, 0, 0).value);
  }
});

test('a cell whose only contributions are zero products is computed-zero', () => {
  const result = execute(
    [left(0, 0, 0, 0), left(0, 2, 9, 1)],
    [right(0, 3, 4, 10), right(2, 3, 0, 11)],
    numericOps,
  );

  const cell = cellAt(result, 0, 3);
  assert.equal(cell.isZero, true);
  assert.equal(cell.value, 0);
  assert.deepEqual(cell.contributions.map((c) => c.term), [0, 0]);

  // And a cell with no contributions is never emitted at all.
  assert.equal(result.cell(0, 4).status, 'structural-missing');
  assert.deepEqual(result.cells.map((c) => [c.row, c.col]), [[0, 3]]);
});

test('default zero detection without isZero uses === 0', () => {
  const ops = {
    initial: () => 0,
    multiply: (a, b) => a * b,
    accumulate: (acc, term) => acc + term,
  };
  const result = execute(
    [left(0, 0, 2, 0), left(0, 0, -2, 1)],
    [right(0, 0, 3, 2)],
    ops,
  );
  assert.equal(result.cell(0, 0).status, 'computed-zero');

  // `-0` still counts as zero under ===.
  const negativeZero = execute([left(0, 0, -1, 0)], [right(0, 0, 0, 1)], ops);
  assert.equal(negativeZero.cell(0, 0).status, 'computed-zero');
});

test('string ops with default isZero report non-empty traces as non-zero', () => {
  const result = execute(
    [left(0, 0, 'a', 0), left(0, 0, 'b', 1)],
    [right(0, 0, 'x', 2)],
    stringOps,
  );
  const cell = firstCell(result);
  assert.equal(cell.value, '<a*x>+<b*x>');
  assert.equal(cell.isZero, false);
  assert.equal(result.cell(0, 0).status, 'computed-nonzero');
});

test('a cell with a lone empty-string initial and no nonzero term stays zero-like', () => {
  // stringOps never yields an empty term here; verify the default rule against
  // the initial value alone by using an operand that produces "" terms.
  const emptyOps = {
    initial: () => '',
    multiply: () => '',
    accumulate: (acc, term) => acc + term,
  };
  const result = execute([left(0, 0, 'v', 0)], [right(0, 0, 'w', 1)], emptyOps);
  assert.equal(firstCell(result).value, '');
  // Default `value === 0` does not consider "" a zero; the caller can supply isZero.
  assert.equal(result.cell(0, 0).status, 'computed-nonzero');

  const withIsZero = execute([left(0, 0, 'v', 0)], [right(0, 0, 'w', 1)], {
    ...emptyOps,
    isZero: (value) => value.length === 0,
  });
  assert.equal(withIsZero.cell(0, 0).status, 'computed-zero');
});

test('rows with no candidate columns do not produce cells or throw', () => {
  const result = execute(
    [left(4, 0, 1, 0), left(5, 6, 2, 1)],
    [right(1, 0, 3, 2)],
    numericOps,
  );
  assert.deepEqual(result.rows, [
    { row: 4, candidateColumns: [] },
    { row: 5, candidateColumns: [] },
  ]);
  assert.deepEqual(result.cells, []);
  assert.equal(result.cell(4, 0).status, 'structural-missing');
  assert.equal(verifyBlockConsistency(result, [result]).ok, true);
  assert.deepEqual(mergeBlocks([result]).cells, []);
});

test('blocks split a duplicated-coordinate cell preserve the same term order', () => {
  // (0,0) has 4 terms; block on columns 0..1 and 1..2.
  const sparseLeft = [left(0, 0, 2, 0), left(0, 0, 3, 2)];
  const sparseRight = [
    right(0, 0, 4, 10), right(0, 0, 5, 11),
    right(0, 1, 6, 12), right(0, 1, 7, 13),
  ];

  const full = execute(sparseLeft, sparseRight, numericOps);
  const blocks = [[0, 1], [1, 2]].map((columnRange) =>
    execute(sparseLeft, sparseRight, numericOps, { columnRange }),
  );
  const merged = mergeBlocks(blocks);

  assert.equal(verifyBlockConsistency(full, blocks).ok, true);
  assert.deepEqual(
    merged.cell(0, 0).contributions.map((c) => [c.k, c.leftSeq, c.rightSeq, c.term]),
    [[0, 0, 10, 8], [0, 0, 11, 10], [0, 2, 10, 12], [0, 2, 11, 15]],
  );
  assert.equal(merged.cell(0, 0).value, 45);
  assert.equal(merged.cell(0, 0).contributions.length, 4);
});

test('an empty execution has empty rows and cells and merges cleanly', () => {
  const result = execute([], [], numericOps);
  assert.deepEqual(result, {
    columnRange: null,
    rows: [],
    cells: [],
    cell: result.cell,
  });
  assert.deepEqual(planCandidates([], []), { rows: [] });
  assert.equal(verifyBlockConsistency(result, [result]).ok, true);
});
