/**
 * Synthetic, local fixtures for the sparse matmul tests.
 * No external services, no randomness that is not seeded.
 */

export function left(i, k, value, seq) {
  return { i, k, value, seq };
}

export function right(k, j, value, seq) {
  return { k, j, value, seq };
}

export const numericOps = {
  initial: () => 0,
  multiply: (a, b) => a * b,
  accumulate: (acc, term) => acc + term,
  isZero: (value) => value === 0,
};

/**
 * Accumulation over concatenated strings. The resulting string is a literal
 * trace of the per-cell contribution order; no `isZero` is supplied on purpose
 * so the default rule is exercised on string values.
 */
export const stringOps = {
  initial: () => '',
  multiply: (a, b) => `<${a}*${b}>`,
  accumulate: (acc, term) => (acc === '' ? term : `${acc}+${term}`),
};

/** Deterministic reordering helper; keeps fragments' own `seq` and `value` together. */
export function reorder(items, order) {
  return order.map((index) => items[index]);
}

export function firstCell(result) {
  return result.cells[0];
}

export function cellAt(result, row, col) {
  return result.cells.find((cell) => cell.row === row && cell.col === col);
}

/** The canonical contribution signature that the ordered accumulator must see. */
export function contributionOrder(cell) {
  return cell.contributions.map((c) => [c.k, c.leftSeq, c.rightSeq]);
}
