import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  compareResults,
  execute,
  mergeBlocks,
  verifyBlockConsistency,
} from '../src/sparse-matmul.mjs';
import { left, numericOps, right, stringOps } from './fixtures.mjs';

/**
 * A deliberately naive reference: enumerate every (left entry, right entry)
 * pair that shares the inner index and matches the output coordinate, sort
 * by the canonical rule, and fold in that exact order. It shares no indexing
 * code with the implementation, so agreement is meaningful.
 */
function referenceMatmul(leftFragments, rightFragments, ops) {
  const coordinates = new Set();
  for (const l of leftFragments) {
    for (const r of rightFragments) {
      if (l.k === r.k) coordinates.add(`${l.i}:${r.j}`);
    }
  }

  const cells = [];
  for (const key of [...coordinates].sort()) {
    const [row, col] = key.split(':').map(Number);
    const pairs = [];
    for (const l of leftFragments) {
      for (const r of rightFragments) {
        if (l.i !== row || r.j !== col || l.k !== r.k) continue;
        pairs.push({ k: l.k, leftSeq: l.seq, rightSeq: r.seq, l, r });
      }
    }
    pairs.sort((a, b) =>
      a.k - b.k || a.leftSeq - b.leftSeq || a.rightSeq - b.rightSeq);

    let value = ops.initial({ row, col });
    for (const pair of pairs) {
      value = ops.accumulate(value, ops.multiply(pair.l.value, pair.r.value, pair), pair);
    }
    cells.push({ row, col, value });
  }

  return { cells, coordinates };
}

/** Small deterministic LCG so the randomized sweep is reproducible. */
function makeRandom(seed) {
  let state = seed >>> 0;
  return () => {
    state = (state * 1664525 + 1013904223) >>> 0;
    return state / 0x100000000;
  };
}

function buildSparse(random, options) {
  const { rows, columns, inner, leftCount, rightCount, distinctValues } = options;
  const leftFragments = [];
  const rightFragments = [];
  const seenLeft = new Set();
  const seenRight = new Set();

  let seq = 0;
  for (let index = 0; index < leftCount; index += 1) {
    let i;
    let k;
    do {
      i = Math.floor(random() * rows);
      k = Math.floor(random() * inner);
    } while (options.uniqueCoordinates && seenLeft.has(`${i}:${k}`));
    seenLeft.add(`${i}:${k}`);
    leftFragments.push(left(
      i,
      k,
      Math.floor(random() * distinctValues) - Math.floor(distinctValues / 2),
      seq,
    ));
    seq += 1;
  }

  seq = 0;
  for (let index = 0; index < rightCount; index += 1) {
    let k;
    let j;
    do {
      k = Math.floor(random() * inner);
      j = Math.floor(random() * columns);
    } while (options.uniqueCoordinates && seenRight.has(`${k}:${j}`));
    seenRight.add(`${k}:${j}`);
    rightFragments.push(right(
      k,
      j,
      Math.floor(random() * distinctValues) - Math.floor(distinctValues / 2),
      seq,
    ));
    seq += 1;
  }

  return { leftFragments, rightFragments };
}

function numericSnapshot(result) {
  return result.cells.map((cell) => [
    cell.row,
    cell.col,
    cell.value,
    cell.isZero,
    cell.contributions.map((contribution) => [
      contribution.k,
      contribution.leftSeq,
      contribution.rightSeq,
    ]),
  ]);
}

test('grouped execution matches the naive reference on unique-coordinate data', () => {
  const random = makeRandom(0x5eed);
  const ops = {
    initial: () => 0,
    multiply: (a, b) => a * b,
    accumulate: (acc, term) => acc + term,
    isZero: (value) => value === 0,
  };

  for (let round = 0; round < 40; round += 1) {
    const { leftFragments, rightFragments } = buildSparse(random, {
      rows: 4,
      columns: 5,
      inner: 3,
      leftCount: 7,
      rightCount: 7,
      distinctValues: 9,
      uniqueCoordinates: true,
    });

    const result = execute(leftFragments, rightFragments, ops);
    const expected = referenceMatmul(leftFragments, rightFragments, ops);

    const actualCells = result.cells.map((cell) => [cell.row, cell.col, cell.value]);
    assert.deepEqual(actualCells, expected.cells.map((cell) => [cell.row, cell.col, cell.value]));
  }
});

test('grouped execution matches the naive reference with duplicated coordinates', () => {
  const random = makeRandom(0xc0ffee);
  const ops = {
    initial: () => 0,
    multiply: (a, b, meta) => `${a}*${b}@${meta.k}`,
    accumulate: (acc, term) => (acc === '' ? term : `${acc}|${term}`),
  };

  for (let round = 0; round < 40; round += 1) {
    const { leftFragments, rightFragments } = buildSparse(random, {
      rows: 3,
      columns: 4,
      inner: 2,
      leftCount: 8,
      rightCount: 8,
      distinctValues: 6,
      uniqueCoordinates: false,
    });

    const result = execute(leftFragments, rightFragments, ops);
    const expected = referenceMatmul(leftFragments, rightFragments, ops);

    assert.deepEqual(
      result.cells.map((cell) => [cell.row, cell.col, cell.value]),
      expected.cells.map((cell) => [cell.row, cell.col, cell.value]),
    );

    // Every generated coordinate carries at least one contribution.
    for (const cell of result.cells) {
      assert.ok(cell.contributions.length > 0);
      // Contributions were paired from distinct array entries, so duplicates
      // remain individual terms rather than being collapsed.
      const keys = cell.contributions.map((c) => `${c.leftSeq}:${c.rightSeq}`);
      assert.equal(new Set(keys).size, keys.length);
    }
  }
});

test('reference agreement survives shuffled arrival order', () => {
  const random = makeRandom(0xfeed);
  const ops = {
    initial: () => 0,
    multiply: (a, b) => a * b,
    accumulate: (acc, term) => acc + term,
    isZero: (value) => value === 0,
  };

  for (let round = 0; round < 20; round += 1) {
    const { leftFragments, rightFragments } = buildSparse(random, {
      rows: 3,
      columns: 3,
      inner: 2,
      leftCount: 6,
      rightCount: 6,
      distinctValues: 5,
      uniqueCoordinates: false,
    });

    const reference = referenceMatmul(leftFragments, rightFragments, ops);
    const baseline = execute(leftFragments, rightFragments, ops);

    const ordered = [...leftFragments].sort(() => random() - 0.5);
    const shuffled = execute(ordered, [...rightFragments].sort(() => random() - 0.5), ops);

    assert.deepEqual(
      shuffled.cells.map((cell) => [cell.row, cell.col, cell.value]),
      reference.cells.map((cell) => [cell.row, cell.col, cell.value]),
    );
    assert.deepEqual(numericSnapshot(shuffled), numericSnapshot(baseline));
  }
});

test('blocked execution matches the reference for every split point', () => {
  const random = makeRandom(0xb10c);
  const ops = {
    initial: () => 0,
    multiply: (a, b) => a * b,
    accumulate: (acc, term) => acc + term,
  };

  for (let round = 0; round < 20; round += 1) {
    const { leftFragments, rightFragments } = buildSparse(random, {
      rows: 3,
      columns: 6,
      inner: 3,
      leftCount: 6,
      rightCount: 6,
      distinctValues: 7,
      uniqueCoordinates: false,
    });

    const full = execute(leftFragments, rightFragments, ops);
    const reference = referenceMatmul(leftFragments, rightFragments, ops);
    assert.deepEqual(
      full.cells.map((cell) => [cell.row, cell.col, cell.value]),
      reference.cells.map((cell) => [cell.row, cell.col, cell.value]),
    );

    for (let split = 0; split <= 6; split += 1) {
      const blocks = [
        execute(leftFragments, rightFragments, ops, { columnRange: [0, split] }),
        execute(leftFragments, rightFragments, ops, { columnRange: [split, 6] }),
      ];
      assert.equal(verifyBlockConsistency(full, blocks).ok, true, `split at ${split}`);

      const merged = mergeBlocks(blocks);
      assert.deepEqual(
        merged.cells.map((cell) => [cell.row, cell.col, cell.value]),
        reference.cells.map((cell) => [cell.row, cell.col, cell.value]),
      );
    }
  }
});

test('compareResults distinguishes computed zero from structural absence', () => {
  const sparseLeft = [left(0, 0, 2, 0), left(0, 0, -2, 1)];
  const sparseRight = [right(0, 0, 5, 2)];

  const computedZero = execute(sparseLeft, sparseRight, numericOps);
  const structuralOnly = execute(
    [left(0, 0, 2, 0), left(0, 0, -2, 1)],
    [right(0, 1, 5, 2)],
    numericOps,
  );

  const report = compareResults(computedZero, structuralOnly);
  assert.equal(report.ok, false);
  const kinds = new Set(report.issues.map((issue) => issue.kind));
  assert.ok(kinds.has('missing-cell'));
  assert.ok(kinds.has('unexpected-cell'));
  assert.ok(kinds.has('candidate-column-mismatch'));
});

test('compareResults supports a caller-provided equality function', () => {
  const ops = {
    initial: () => 0,
    multiply: (a, b) => a * b,
    accumulate: (acc, term) => acc + term,
  };
  const result = execute([left(0, 0, 1, 0)], [right(0, 0, 1, 1)], ops);
  const near = execute(
    [left(0, 0, 1, 0)],
    [right(0, 0, 1.0000001, 1)],
    ops,
  );

  assert.equal(compareResults(result, near, {
    equals: (a, b) => Math.abs(a - b) < 1e-5,
  }).ok, true);
  assert.equal(compareResults(result, near).ok, false);
});

test('string traces survive a split inside a duplicated-coordinate cell', () => {
  const sparseLeft = [left(0, 0, 'a', 0), left(0, 0, 'b', 1)];
  const sparseRight = [
    right(0, 0, 'x', 10), right(0, 0, 'y', 11),
    right(0, 1, 'z', 12),
  ];
  const full = execute(sparseLeft, sparseRight, stringOps);
  const blocks = [
    execute(sparseLeft, sparseRight, stringOps, { columnRange: [0, 1] }),
    execute(sparseLeft, sparseRight, stringOps, { columnRange: [1, 2] }),
  ];

  assert.equal(full.cell(0, 0).value, '<a*x>+<a*y>+<b*x>+<b*y>');
  assert.equal(verifyBlockConsistency(full, blocks).ok, true);
  assert.equal(
    mergeBlocks(blocks).cell(0, 0).value,
    '<a*x>+<a*y>+<b*x>+<b*y>',
  );
});
