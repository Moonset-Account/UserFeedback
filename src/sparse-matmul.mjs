/**
 * Sparse matrix multiplication with:
 *
 *   1. a structure-first plan (candidate output columns per row) that is derived
 *      only from coordinates, before any coefficient is touched;
 *   2. caller-supplied multiplication + ordered accumulation;
 *   3. a deterministic canonical contribution order per output coordinate:
 *      inner index k, then left fragment serial, then right fragment serial;
 *   4. optional alternative orderings (`termOrder`) that make the order
 *      sensitivity of the accumulator observable;
 *   5. optional execution over a half-open column range plus helpers to merge
 *      blocks and verify that block results agree with a full execution;
 *   6. explicit distinction between a structurally absent output cell and a
 *      computed zero (a candidate cell whose accumulated value is zero).
 *
 * Coordinate-fragment shapes (all coordinate / serial fields are required):
 *
 *   left : { i, k, value, seq }   // i = output row, k = inner index
 *   right: { k, j, value, seq }   // k = inner index, j = output column
 *
 * `seq` is the caller's original serial number for the fragment. It must be
 * unique within one operand. The physical arrival order of the arrays is
 * irrelevant to the canonical result; it is only exposed to an opt-in
 * `termOrder` comparator.
 */

const CANONICAL_KIND = 'canonical';
const ARRIVAL_KIND = 'arrival';

function isRecord(value) {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function requireInteger(value, label, minimum = 0) {
  if (!Number.isInteger(value) || value < minimum) {
    throw new TypeError(
      `${label} must be an integer >= ${minimum}; received ${String(value)}`,
    );
  }
}

function validateOperand(fragments, side, requireValue) {
  if (!Array.isArray(fragments)) {
    throw new TypeError(`${side} must be an array of coordinate fragments`);
  }

  const coordinates = side === 'left' ? ['i', 'k'] : ['k', 'j'];
  const seenSerials = new Set();

  for (let index = 0; index < fragments.length; index += 1) {
    const fragment = fragments[index];
    if (!isRecord(fragment)) {
      throw new TypeError(`${side}[${index}] must be a coordinate fragment object`);
    }

    for (const name of coordinates) {
      if (!Object.hasOwn(fragment, name)) {
        throw new TypeError(`${side}[${index}].${name} is required`);
      }
      requireInteger(fragment[name], `${side}[${index}].${name}`);
    }

    if (!Object.hasOwn(fragment, 'seq')) {
      throw new TypeError(`${side}[${index}].seq is required`);
    }
    requireInteger(fragment.seq, `${side}[${index}].seq`);

    if (seenSerials.has(fragment.seq)) {
      throw new TypeError(
        `${side} has duplicate serial ${fragment.seq}; each fragment needs its own original serial`,
      );
    }
    seenSerials.add(fragment.seq);

    if (requireValue) {
      if (!Object.hasOwn(fragment, 'value') || fragment.value === undefined) {
        throw new TypeError(`${side}[${index}].value is required for execution`);
      }
    }
  }
}

function validateOps(ops) {
  if (!isRecord(ops)) {
    throw new TypeError('ops must be an object with multiply, initial and accumulate');
  }
  for (const name of ['multiply', 'initial', 'accumulate']) {
    if (typeof ops[name] !== 'function') {
      throw new TypeError(`ops.${name} must be a function`);
    }
  }
  if (ops.isZero !== undefined && typeof ops.isZero !== 'function') {
    throw new TypeError('ops.isZero must be a function when provided');
  }
}

function normalizeColumnRange(columnRange) {
  if (columnRange === undefined || columnRange === null) {
    return null;
  }
  if (!Array.isArray(columnRange) || columnRange.length !== 2) {
    throw new TypeError('columnRange must be a [from, to] pair');
  }
  requireInteger(columnRange[0], 'columnRange[0]');
  requireInteger(columnRange[1], 'columnRange[1]');
  if (columnRange[0] > columnRange[1]) {
    throw new TypeError('columnRange requires from <= to (the range is half-open)');
  }
  return [columnRange[0], columnRange[1]];
}

function normalizeTermOrder(termOrder) {
  if (termOrder === undefined || termOrder === null) {
    return { kind: CANONICAL_KIND, compare: null };
  }
  if (typeof termOrder === 'function') {
    return { kind: 'custom', compare: termOrder };
  }
  if (termOrder === CANONICAL_KIND) {
    return { kind: CANONICAL_KIND, compare: null };
  }
  if (termOrder === ARRIVAL_KIND) {
    return {
      kind: ARRIVAL_KIND,
      compare: (a, b) => a.leftIndex - b.leftIndex || a.rightIndex - b.rightIndex,
    };
  }
  throw new TypeError(
    `termOrder must be "${CANONICAL_KIND}", "${ARRIVAL_KIND}" or a comparator function`,
  );
}

function normalizeExecuteOptions(options) {
  if (options === undefined) {
    return { columnRange: null, termOrder: normalizeTermOrder(undefined) };
  }
  if (!isRecord(options)) {
    throw new TypeError('options must be an object when provided');
  }
  return {
    columnRange: normalizeColumnRange(options.columnRange),
    termOrder: normalizeTermOrder(options.termOrder),
  };
}

/**
 * Canonical order for contributions to one output cell:
 * inner index ascending, then left serial ascending, then right serial ascending.
 * It is also used as the deterministic tie-breaker for custom orderings.
 */
function canonicalCompare(a, b) {
  return a.k - b.k || a.leftSeq - b.leftSeq || a.rightSeq - b.rightSeq;
}

function groupKey(a, b) {
  return `${a}:${b}`;
}

/**
 * Structure-first plan: for every output row that occurs in `left`, return the
 * sorted columns that can receive a contribution. Values are deliberately
 * ignored; only coordinates matter. If the same coordinate occurs several
 * times, the coordinate is a candidate only once, while each entry still
 * participates later during execution.
 *
 * @param {Array<{i:number,k:number,seq:number}>} left
 * @param {Array<{k:number,j:number,seq:number}>} right
 * @returns {{rows: Array<{row:number, candidateColumns:number[]}>}}
 */
export function planCandidates(left, right) {
  validateOperand(left, 'left', false);
  validateOperand(right, 'right', false);

  const rightColumnsByInner = new Map();
  for (const fragment of right) {
    let columns = rightColumnsByInner.get(fragment.k);
    if (columns === undefined) {
      columns = new Set();
      rightColumnsByInner.set(fragment.k, columns);
    }
    columns.add(fragment.j);
  }

  const innerByRow = new Map();
  for (const fragment of left) {
    let inners = innerByRow.get(fragment.i);
    if (inners === undefined) {
      inners = new Set();
      innerByRow.set(fragment.i, inners);
    }
    inners.add(fragment.k);
  }

  const rows = [...innerByRow.keys()].sort((a, b) => a - b).map((row) => {
    const columns = new Set();
    for (const k of innerByRow.get(row)) {
      const rightColumns = rightColumnsByInner.get(k);
      if (rightColumns === undefined) continue;
      for (const j of rightColumns) columns.add(j);
    }
    return { row, candidateColumns: [...columns].sort((a, b) => a - b) };
  });

  return { rows };
}

function assertResultLike(result, label) {
  if (!isRecord(result)) {
    throw new TypeError(`${label} must be a result object`);
  }
  if (!Array.isArray(result.rows)) {
    throw new TypeError(`${label}.rows must be an array`);
  }
  if (!Array.isArray(result.cells)) {
    throw new TypeError(`${label}.cells must be an array`);
  }
  for (const record of result.rows) {
    if (!isRecord(record)) {
      throw new TypeError(`${label}.rows entries must be objects`);
    }
    requireInteger(record.row, `${label}.rows[].row`);
    if (!Array.isArray(record.candidateColumns)) {
      throw new TypeError(`${label}.rows[].candidateColumns must be an array`);
    }
    for (const column of record.candidateColumns) {
      requireInteger(column, `${label}.rows[].candidateColumns[]`);
    }
  }
  for (const cell of result.cells) {
    if (!isRecord(cell)) {
      throw new TypeError(`${label}.cells entries must be objects`);
    }
    requireInteger(cell.row, `${label}.cells[].row`);
    requireInteger(cell.col, `${label}.cells[].col`);
  }
}

function makeResult(rows, cells, columnRange) {
  const byCoordinate = new Map();
  for (const cell of cells) {
    byCoordinate.set(groupKey(cell.row, cell.col), cell);
  }

  return {
    columnRange,
    rows,
    cells,
    /**
     * Look up one output coordinate.
     * Returns one of:
     *   { status: 'outside-range', row, col }      // column excluded by columnRange
     *   { status: 'structural-missing', row, col } // no candidate in the executed structure
     *   { status: 'computed-zero', row, col, value, contributions }
     *   { status: 'computed-nonzero', row, col, value, contributions }
     */
    cell(row, col) {
      requireInteger(row, 'cell row');
      requireInteger(col, 'cell col');
      const entry = byCoordinate.get(groupKey(row, col));
      if (entry === undefined) {
        const outsideRange = columnRange !== null &&
          (col < columnRange[0] || col >= columnRange[1]);
        return outsideRange
          ? { status: 'outside-range', row, col }
          : { status: 'structural-missing', row, col };
      }
      return {
        status: entry.isZero ? 'computed-zero' : 'computed-nonzero',
        row,
        col,
        value: entry.value,
        contributions: entry.contributions,
      };
    },
  };
}

/**
 * Execute sparse matrix multiplication.
 *
 * Terms for an output coordinate (i, j) are every ordered combination of a
 * left fragment (i, k) and a right fragment (k, j). Repeated coordinates are
 * never deduplicated: N left entries and M right entries at one inner index
 * produce N*M contributions.
 *
 * Each cell's accumulator starts with `ops.initial({row, col})`; every term is
 * then folded sequentially in canonical order via `ops.accumulate`, so order
 * really is the caller-visible accumulation order.
 *
 * @param {Array<{i:number,k:number,value:any,seq:number}>} left
 * @param {Array<{k:number,j:number,value:any,seq:number}>} right
 * @param {{multiply:Function,initial:Function,accumulate:Function,isZero?:Function}} ops
 * @param {{columnRange?:[number,number],termOrder?:Function|'canonical'|'arrival'}} [options]
 * @returns {object} result with rows, cells, columnRange and a `cell(row, col)` lookup
 */
export function execute(left, right, ops, options) {
  validateOperand(left, 'left', true);
  validateOperand(right, 'right', true);
  validateOps(ops);
  const { columnRange, termOrder } = normalizeExecuteOptions(options);

  const plan = planCandidates(left, right);

  const leftGroups = new Map();
  const rowInners = new Map();
  left.forEach((fragment, arrival) => {
    const key = groupKey(fragment.i, fragment.k);
    let group = leftGroups.get(key);
    if (group === undefined) {
      group = [];
      leftGroups.set(key, group);
    }
    group.push({ fragment, arrival });

    let inners = rowInners.get(fragment.i);
    if (inners === undefined) {
      inners = new Set();
      rowInners.set(fragment.i, inners);
    }
    inners.add(fragment.k);
  });

  const rightGroups = new Map();
  right.forEach((fragment, arrival) => {
    const key = groupKey(fragment.k, fragment.j);
    let group = rightGroups.get(key);
    if (group === undefined) {
      group = [];
      rightGroups.set(key, group);
    }
    group.push({ fragment, arrival });
  });

  // Group members are ordered by original serial, so pair generation is
  // deterministic and independent of the physical arrival order of the arrays.
  for (const group of leftGroups.values()) {
    group.sort((a, b) => a.fragment.seq - b.fragment.seq);
  }
  for (const group of rightGroups.values()) {
    group.sort((a, b) => a.fragment.seq - b.fragment.seq);
  }

  const visibleRows = plan.rows.map(({ row, candidateColumns }) => {
    const columns = columnRange === null
      ? candidateColumns
      : candidateColumns.filter((col) => col >= columnRange[0] && col < columnRange[1]);
    return { row, candidateColumns: columns };
  });

  const cells = [];

  for (const { row, candidateColumns } of visibleRows) {
    const inners = rowInners.get(row);

    for (const col of candidateColumns) {
      const pairs = [];

      for (const k of inners) {
        const leftGroup = leftGroups.get(groupKey(row, k));
        const rightGroup = rightGroups.get(groupKey(k, col));
        if (leftGroup === undefined || rightGroup === undefined) continue;

        for (const leftItem of leftGroup) {
          for (const rightItem of rightGroup) {
            pairs.push({
              row,
              col,
              k,
              leftSeq: leftItem.fragment.seq,
              rightSeq: rightItem.fragment.seq,
              leftValue: leftItem.fragment.value,
              rightValue: rightItem.fragment.value,
              left: leftItem.fragment,
              right: rightItem.fragment,
              leftIndex: leftItem.arrival,
              rightIndex: rightItem.arrival,
            });
          }
        }
      }

      if (pairs.length === 0) {
        // A structurally planned cell always has at least one coordinate pair.
        throw new Error(
          `internal invariant violated: candidate cell (${row}, ${col}) has no contributions`,
        );
      }

      pairs.sort((a, b) => {
        const preferred = termOrder.compare === null ? 0 : termOrder.compare(a, b);
        if (preferred !== 0) return preferred;
        return canonicalCompare(a, b);
      });

      let accumulator = ops.initial({ row, col });
      const contributions = new Array(pairs.length);

      for (let index = 0; index < pairs.length; index += 1) {
        const pair = pairs[index];
        const meta = {
          row,
          col,
          k: pair.k,
          leftSeq: pair.leftSeq,
          rightSeq: pair.rightSeq,
          index,
          left: pair.left,
          right: pair.right,
          leftIndex: pair.leftIndex,
          rightIndex: pair.rightIndex,
        };
        const term = ops.multiply(pair.leftValue, pair.rightValue, meta);
        accumulator = ops.accumulate(accumulator, term, meta);
        contributions[index] = {
          index,
          k: pair.k,
          leftSeq: pair.leftSeq,
          rightSeq: pair.rightSeq,
          leftValue: pair.leftValue,
          rightValue: pair.rightValue,
          term,
          accumulatorAfter: accumulator,
        };
      }

      const value = accumulator;
      const isZero = typeof ops.isZero === 'function'
        ? Boolean(ops.isZero(value))
        : value === 0;

      cells.push({ row, col, value, isZero, contributions });
    }
  }

  return makeResult(visibleRows, cells, columnRange);
}

/**
 * Merge results produced by separate executions (normally disjoint column
 * ranges of the same operands and ops) into one result. Rows are sorted, the
 * candidate columns of each row are unioned, and cells are sorted row-major.
 * Overlapping cells are rejected rather than silently overwritten.
 *
 * @param {Array<object>} blocks
 * @returns {object} merged result
 */
export function mergeBlocks(blocks) {
  if (!Array.isArray(blocks)) {
    throw new TypeError('blocks must be an array of result objects');
  }

  const candidateColumnsByRow = new Map();
  const cellsByCoordinate = new Map();

  blocks.forEach((block, blockIndex) => {
    const label = `blocks[${blockIndex}]`;
    assertResultLike(block, label);

    for (const record of block.rows) {
      let candidateColumns = candidateColumnsByRow.get(record.row);
      if (candidateColumns === undefined) {
        candidateColumns = new Set();
        candidateColumnsByRow.set(record.row, candidateColumns);
      }
      for (const column of record.candidateColumns) {
        candidateColumns.add(column);
      }
    }

    for (const cell of block.cells) {
      const key = groupKey(cell.row, cell.col);
      if (cellsByCoordinate.has(key)) {
        throw new Error(
          `overlapping blocks: cell (${cell.row}, ${cell.col}) occurs in more than one block`,
        );
      }
      cellsByCoordinate.set(key, cell);
    }
  });

  const rows = [...candidateColumnsByRow.keys()]
    .sort((a, b) => a - b)
    .map((row) => ({
      row,
      candidateColumns: [...candidateColumnsByRow.get(row)].sort((a, b) => a - b),
    }));

  const cells = [...cellsByCoordinate.values()].sort(
    (a, b) => a.row - b.row || a.col - b.col,
  );

  let mergedRange = null;
  const ranges = blocks.map((block) => block.columnRange);
  if (ranges.length > 0 && ranges.every(Array.isArray)) {
    const sortedRanges = ranges
      .map((range) => [range[0], range[1]])
      .sort((a, b) => a[0] - b[0]);
    let contiguous = true;
    for (let index = 1; index < sortedRanges.length; index += 1) {
      if (sortedRanges[index][0] !== sortedRanges[index - 1][1]) {
        contiguous = false;
        break;
      }
    }
    if (contiguous) {
      mergedRange = [sortedRanges[0][0], sortedRanges[sortedRanges.length - 1][1]];
    }
  }

  return makeResult(rows, cells, mergedRange);
}

function contributionSignature(cell) {
  if (!Array.isArray(cell.contributions)) return null;
  return cell.contributions.map(
    (contribution) => `${contribution.k}|${contribution.leftSeq}|${contribution.rightSeq}`,
  );
}

function signaturesEqual(a, b) {
  if (a === null || b === null) return a === b;
  if (a.length !== b.length) return false;
  for (let index = 0; index < a.length; index += 1) {
    if (a[index] !== b[index]) return false;
  }
  return true;
}

function rowsByIndex(result) {
  const map = new Map();
  for (const record of result.rows) {
    map.set(record.row, record.candidateColumns);
  }
  return map;
}

/**
 * Compare two results (structure, values, zero flags and contribution order).
 * Default value equality is Object.is; pass `{ equals }` for domain values that
 * need their own equality (for example objects or strings).
 *
 * @returns {{ok:boolean, issues:Array<object>, cellCounts:{expected:number, actual:number}}}
 */
export function compareResults(expected, actual, options) {
  if (options !== undefined && !isRecord(options)) {
    throw new TypeError('compare options must be an object when provided');
  }
  const equals = options?.equals ?? Object.is;
  if (typeof equals !== 'function') {
    throw new TypeError('compare options.equals must be a function');
  }

  assertResultLike(expected, 'expected');
  assertResultLike(actual, 'actual');

  const issues = [];
  const expectedRows = rowsByIndex(expected);
  const actualRows = rowsByIndex(actual);
  const rowNumbers = [...new Set([...expectedRows.keys(), ...actualRows.keys()])]
    .sort((a, b) => a - b);

  for (const row of rowNumbers) {
    if (!expectedRows.has(row)) {
      issues.push({ kind: 'unexpected-row', row, actual: actualRows.get(row) });
      continue;
    }
    if (!actualRows.has(row)) {
      issues.push({ kind: 'missing-row', row, expected: expectedRows.get(row) });
      continue;
    }
    const expectedColumns = expectedRows.get(row);
    const actualColumns = actualRows.get(row);
    if (expectedColumns.length !== actualColumns.length ||
        expectedColumns.some((column, index) => column !== actualColumns[index])) {
      issues.push({
        kind: 'candidate-column-mismatch',
        row,
        expected: expectedColumns,
        actual: actualColumns,
      });
    }
  }

  const expectedCells = new Map(expected.cells.map((cell) => [groupKey(cell.row, cell.col), cell]));
  const actualCells = new Map(actual.cells.map((cell) => [groupKey(cell.row, cell.col), cell]));

  for (const [key, expectedCell] of expectedCells) {
    const actualCell = actualCells.get(key);
    if (actualCell === undefined) {
      issues.push({
        kind: 'missing-cell',
        row: expectedCell.row,
        col: expectedCell.col,
      });
      continue;
    }
    if (!equals(expectedCell.value, actualCell.value)) {
      issues.push({
        kind: 'value-mismatch',
        row: expectedCell.row,
        col: expectedCell.col,
        expected: expectedCell.value,
        actual: actualCell.value,
      });
    }
    if (Boolean(expectedCell.isZero) !== Boolean(actualCell.isZero)) {
      issues.push({
        kind: 'zero-flag-mismatch',
        row: expectedCell.row,
        col: expectedCell.col,
        expected: Boolean(expectedCell.isZero),
        actual: Boolean(actualCell.isZero),
      });
    }
    const expectedOrder = contributionSignature(expectedCell);
    const actualOrder = contributionSignature(actualCell);
    if (!signaturesEqual(expectedOrder, actualOrder)) {
      issues.push({
        kind: 'contribution-order-mismatch',
        row: expectedCell.row,
        col: expectedCell.col,
        expected: expectedOrder,
        actual: actualOrder,
      });
    }
  }

  for (const [key, actualCell] of actualCells) {
    if (!expectedCells.has(key)) {
      issues.push({
        kind: 'unexpected-cell',
        row: actualCell.row,
        col: actualCell.col,
      });
    }
  }

  return {
    ok: issues.length === 0,
    issues,
    cellCounts: { expected: expected.cells.length, actual: actual.cells.length },
  };
}

/**
 * Merge independently executed column-range blocks and verify that the merge
 * agrees with the full execution: identical candidate structure, cell values,
 * computed-zero flags and contribution order.
 */
export function verifyBlockConsistency(full, blocks, options) {
  if (!Array.isArray(blocks)) {
    throw new TypeError('blocks must be an array of result objects');
  }
  return compareResults(full, mergeBlocks(blocks), options);
}
