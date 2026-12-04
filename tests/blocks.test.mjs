import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  execute,
  mergeBlocks,
  planCandidates,
  verifyBlockConsistency,
} from '../src/sparse-matmul.mjs';
import { cellAt, left, numericOps, right, stringOps } from './fixtures.mjs';

/**
 * Operands deliberately straddle the block boundary columns [0, 2):
 *   columns 0, 2, 4 carry real work; column 3 is structurally absent.
 */
const leftFragments = [
  left(0, 0, 'a', 0),
  left(0, 1, 'b', 1),
  left(1, 0, 'c', 2),
  left(2, 2, 'd', 3),
];

const rightFragments = [
  right(0, 0, 'P', 10),
  right(0, 2, 'Q', 11),
  right(1, 2, 'R', 12),
  right(2, 4, 'S', 13),
  right(0, 4, 'T', 14),
  right(1, 4, 'U', 15),
];

const numericLeft = [
  left(0, 0, 2, 0),
  left(0, 1, 3, 1),
  left(1, 0, -2, 2),
  left(1, 1, 5, 3),
];

const numericRight = [
  right(0, 0, 4, 10),
  right(1, 0, 4, 11),
  right(0, 1, 6, 12),
  right(1, 1, 6, 13),
];

test('a narrow column-range plan keeps only in-range candidates', () => {
  const full = execute(leftFragments, rightFragments, stringOps);
  const firstBlock = execute(leftFragments, rightFragments, stringOps, {
    columnRange: [0, 2],
  });

  assert.deepEqual(firstBlock.rows, [
    { row: 0, candidateColumns: [0] },
    { row: 1, candidateColumns: [0] },
    { row: 2, candidateColumns: [] },
  ]);
  assert.deepEqual(firstBlock.columnRange, [0, 2]);
  assert.deepEqual(
    full.rows.map((row) => [row.row, row.candidateColumns]),
    [[0, [0, 2, 4]], [1, [0, 2, 4]], [2, [4]]],
  );
  assert.deepEqual(
    firstBlock.cells.map((cell) => [cell.row, cell.col, cell.value]),
    [[0, 0, '<a*P>'], [1, 0, '<c*P>']],
  );
});

test('the second block starts exactly at its lower bound (half-open)', () => {
  const block = execute(leftFragments, rightFragments, stringOps, {
    columnRange: [2, 3],
  });
  assert.deepEqual(block.rows, [
    { row: 0, candidateColumns: [2] },
    { row: 1, candidateColumns: [2] },
    { row: 2, candidateColumns: [] },
  ]);
  assert.deepEqual(
    block.cells.map((cell) => [cell.row, cell.col, cell.value]),
    [[0, 2, '<a*Q>+<b*R>'], [1, 2, '<c*Q>']],
  );
  // Column 3 was excluded by the range, not absent from the structure.
  assert.equal(block.cell(0, 3).status, 'outside-range');
  // Column 2 exists but the row/inner pair yields nothing -> structural miss.
  assert.equal(block.cell(4, 2).status, 'structural-missing');
});

test('blocks together reproduce the full execution, structure included', () => {
  const full = execute(leftFragments, rightFragments, stringOps);
  const blockA = execute(leftFragments, rightFragments, stringOps, { columnRange: [0, 2] });
  const blockB = execute(leftFragments, rightFragments, stringOps, { columnRange: [2, 5] });

  assert.equal(full.cells.length, 7);
  assert.equal(verifyBlockConsistency(full, [blockA, blockB]).ok, true);
  // Block order does not matter for the merge.
  assert.equal(verifyBlockConsistency(full, [blockB, blockA]).ok, true);

  const merged = mergeBlocks([blockA, blockB]);
  assert.deepEqual(merged.columnRange, [0, 5]);
  assert.deepEqual(
    merged.rows.map((row) => [row.row, row.candidateColumns]),
    [[0, [0, 2, 4]], [1, [0, 2, 4]], [2, [4]]],
  );
});

test('block verification catches a missing candidate column and its cells', () => {
  const full = execute(leftFragments, rightFragments, stringOps);
  const blockA = execute(leftFragments, rightFragments, stringOps, { columnRange: [0, 2] });

  const report = verifyBlockConsistency(full, [blockA]);
  assert.equal(report.ok, false);
  assert.equal(report.cellCounts.expected, 7);
  assert.equal(report.cellCounts.actual, 2);

  const kinds = new Set(report.issues.map((issue) => issue.kind));
  assert.ok(kinds.has('candidate-column-mismatch'));
  assert.ok(kinds.has('missing-cell'));
  const missingRows = report.issues
    .filter((issue) => issue.kind === 'candidate-column-mismatch')
    .map((issue) => [issue.row, issue.expected, issue.actual]);
  assert.deepEqual(missingRows, [
    [0, [0, 2, 4], [0]],
    [1, [0, 2, 4], [0]],
    [2, [4], []],
  ]);
});

test('block verification catches a value mismatch caused by a different term order', () => {
  const full = execute(leftFragments, rightFragments, stringOps);
  const reordered = execute(leftFragments, rightFragments, stringOps, {
    columnRange: [2, 5],
    // Descending inner index: (0,2) accumulates b*R before a*Q.
    termOrder: (a, b) => b.k - a.k,
  });

  const report = verifyBlockConsistency(full, [reordered]);
  assert.equal(report.ok, false);
  assert.ok(report.issues.some((issue) => issue.kind === 'value-mismatch'));
  assert.ok(report.issues.some((issue) => issue.kind === 'contribution-order-mismatch'));
  const mismatch = report.issues.find(
    (issue) => issue.kind === 'contribution-order-mismatch' && issue.row === 0 && issue.col === 2,
  );
  assert.deepEqual(mismatch.actual, ['1|1|12', '0|0|11']);
});

test('numeric cancellation across blocks matches the unblocked result', () => {
  const cancelLeft = [
    left(0, 0, 2, 0),
    left(1, 0, 1, 1),
    left(1, 1, 3, 2),
  ];
  const cancelRight = [
    right(0, 0, 1e16, 10),
    right(0, 0, -1e16, 11),
    right(0, 1, 4, 12),
    right(1, 1, 5, 13),
  ];

  const full = execute(cancelLeft, cancelRight, numericOps);
  const blocks = [
    execute(cancelLeft, cancelRight, numericOps, { columnRange: [0, 1] }),
    execute(cancelLeft, cancelRight, numericOps, { columnRange: [1, 2] }),
  ];
  const merged = mergeBlocks(blocks);

  for (const [row, col] of [[0, 0], [0, 1], [1, 0], [1, 1]]) {
    assert.equal(cellAt(merged, row, col).value, cellAt(full, row, col).value);
  }
  assert.equal(verifyBlockConsistency(full, blocks).ok, true);

  // Exact cancellation: computed zeros with real contributions, not gaps.
  assert.equal(merged.cell(0, 0).status, 'computed-zero');
  assert.equal(merged.cell(0, 0).contributions.length, 2);
  assert.equal(merged.cell(1, 0).status, 'computed-zero');
  assert.equal(merged.cell(1, 0).contributions.length, 2);
  // The merged range is [0, 2], so (1, 2) is outside it, while the same
  // coordinate has no candidate in the full plan either.
  assert.equal(merged.cell(1, 2).status, 'outside-range');
  assert.equal(full.cell(1, 2).status, 'structural-missing');

  // A non-cancelling cell keeps its ordered contributions across blocks.
  assert.equal(merged.cell(1, 1).status, 'computed-nonzero');
  assert.equal(merged.cell(1, 1).value, 19);
  assert.deepEqual(
    merged.cell(1, 1).contributions.map((c) => [c.k, c.leftSeq, c.rightSeq]),
    [[0, 1, 12], [1, 2, 13]],
  );

  assert.deepEqual(
    merged.cells.map((cell) => [cell.row, cell.col, cell.value, cell.isZero]),
    full.cells.map((cell) => [cell.row, cell.col, cell.value, cell.isZero]),
  );
});

test('merging overlapping blocks is rejected, not silently overwritten', () => {
  const blockA = execute(numericLeft, numericRight, numericOps, { columnRange: [0, 2] });
  const blockB = execute(numericLeft, numericRight, numericOps, { columnRange: [1, 3] });
  assert.equal(blockA.cell(0, 1).status, 'computed-nonzero');
  assert.equal(blockB.cell(0, 1).status, 'computed-nonzero');
  assert.throws(() => mergeBlocks([blockA, blockB]), /overlapping blocks/);
});

test('a single full-range block merges to an identical result', () => {
  const full = execute(leftFragments, rightFragments, stringOps);
  const whole = execute(leftFragments, rightFragments, stringOps, { columnRange: [0, 5] });
  assert.equal(verifyBlockConsistency(full, [whole]).ok, true);
  assert.deepEqual(mergeBlocks([whole]).columnRange, [0, 5]);
});

test('invalid column ranges and term orders are rejected', () => {
  assert.throws(() => execute([], [], numericOps, { columnRange: [2, 1] }), /from <= to/);
  assert.throws(() => execute([], [], numericOps, { columnRange: [0] }), /\[from, to\] pair/);
  assert.throws(() => execute([], [], numericOps, { columnRange: [-1, 2] }), /must be an integer/);
  assert.throws(() => execute([], [], numericOps, { termOrder: 'bogus' }), /termOrder must be/);
  assert.throws(() => execute([], [], numericOps, 'nope'), /options must be an object/);
  assert.throws(() => mergeBlocks('no'), /blocks must be an array/);
});

// ---------------------------------------------------------------------------
// String-accumulator cross-block consistency with finer blocks.
// ---------------------------------------------------------------------------

test('string accumulator blocks concatenate exactly to the full trace', () => {
  const full = execute(leftFragments, rightFragments, stringOps);
  const expectedTrace = full.cells.map((cell) => [cell.row, cell.col, cell.value]);

  const blocks = [[0, 1], [1, 2], [2, 5]].map((columnRange) =>
    execute(leftFragments, rightFragments, stringOps, { columnRange }),
  );
  const merged = mergeBlocks(blocks);

  assert.deepEqual(
    merged.cells.map((cell) => [cell.row, cell.col, cell.value]),
    expectedTrace,
  );
  assert.equal(verifyBlockConsistency(full, blocks).ok, true);
});

test('planning is shared between full and block executions', () => {
  const fullPlan = planCandidates(leftFragments, rightFragments);
  assert.deepEqual(
    fullPlan.rows.map((row) => [row.row, row.candidateColumns]),
    [[0, [0, 2, 4]], [1, [0, 2, 4]], [2, [4]]],
  );

  const numericPlan = planCandidates(numericLeft, [right(0, 0, 4, 10), right(1, 1, 2, 12)]);
  assert.deepEqual(numericPlan.rows, [
    { row: 0, candidateColumns: [0, 1] },
    { row: 1, candidateColumns: [0, 1] },
  ]);
});
