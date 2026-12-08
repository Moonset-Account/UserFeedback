// src/core.js
// Framework-agnostic table undo model.
//
// Invariant: the persisted "current table" is S_N (the state after the latest
// round). The undo archive is an append-only list of inverse records
//   entries[j] = [cellIndex, oldValue]   // edit j+1 changed cell from oldValue
// Given S_N and the archive, every historical state S_k (after k rounds) is
// reconstructed by walking the inverse records backwards:
//   T = S_N; for j = N .. k+1: T[entries[j-1].index] = entries[j-1].oldValue.
// This is the "these data + the current table restore everything after close"
// guarantee, and it stores one cell per round instead of one whole snapshot.

import {
  serializeArchive,
  parseArchive,
  serializeFTU1,
  utf8Bytes,
  BUDGET_BYTES,
} from './codec.js';

export { utf8Bytes, BUDGET_BYTES };

export function cellIndex(row, col, cols) {
  return row * cols + col;
}

export function rowColOf(index, cols) {
  return [Math.floor(index / cols), index % cols];
}

export function createEmptyTable(rows, cols, fill = '') {
  if (!Number.isInteger(rows) || !Number.isInteger(cols) || rows <= 0 || cols <= 0) {
    throw new Error('rows/cols must be positive integers');
  }
  return new Array(rows * cols).fill(fill);
}

export function cloneTable(table) {
  return table.slice();
}

export function tablesEqual(a, b) {
  if (a === b) return true;
  if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) {
    if (String(a[i]) !== String(b[i])) return false;
  }
  return true;
}

export class TableHistory {
  /**
   * @param {object} opts
   * @param {number} opts.rows
   * @param {number} opts.cols
   * @param {string[]} [opts.current]  S_N flat table (anchor). Defaults to empty.
   * @param {Array<[number,string]>} [opts.entries] inverse records in round order.
   * @param {number} [opts.cursor] viewed round; defaults to the latest round.
   */
  constructor({ rows, cols, current, entries, cursor } = {}) {
    if (!Number.isInteger(rows) || !Number.isInteger(cols) || rows <= 0 || cols <= 0) {
      throw new Error('TableHistory: rows/cols must be positive integers');
    }
    this.rows = rows;
    this.cols = cols;
    this.cellCount = rows * cols;
    this.latest = current ? Array.from(current, (v) => String(v)) : createEmptyTable(rows, cols);
    if (this.latest.length !== this.cellCount) {
      throw new Error('TableHistory: current table length mismatch');
    }
    this.entries = entries ? entries.map((e) => [e[0], String(e[1])]) : [];
    for (const [i] of this.entries) {
      if (!Number.isInteger(i) || i < 0 || i >= this.cellCount) {
        throw new Error('TableHistory: archive entry index out of range');
      }
    }
    const maxRound = this.entries.length;
    this.cursor = cursor === undefined ? maxRound : Math.min(Math.max(0, cursor), maxRound);
  }

  get length() {
    return this.entries.length;
  }

  /** Reconstruct the complete table after round k (0 = initial). */
  stateAt(k) {
    if (!Number.isInteger(k) || k < 0 || k > this.entries.length) {
      throw new Error('stateAt: round out of range: ' + k);
    }
    const table = this.latest.slice();
    for (let j = this.entries.length; j > k; j--) {
      const [index, oldValue] = this.entries[j - 1];
      table[index] = oldValue;
    }
    return table;
  }

  /** The table currently shown in the editor (follows cursor). */
  currentView() {
    return this.stateAt(this.cursor);
  }

  /**
   * Commit one round: change exactly one cell to nextValue.
   * Editing while viewing an earlier round creates a new branch: later rounds
   * are truncated (standard undo-stack behavior). Same value is a no-op and
   * creates no round.
   */
  commit(index, nextValue) {
    if (!Number.isInteger(index) || index < 0 || index >= this.cellCount) {
      throw new Error('commit: cell index out of range: ' + index);
    }
    const value = nextValue === null || nextValue === undefined ? '' : String(nextValue);
    const base = this.stateAt(this.cursor);
    const oldValue = base[index];
    if (oldValue === value) {
      return { committed: false, round: this.cursor, index, oldValue, newValue: value };
    }
    if (this.cursor < this.entries.length) {
      // Branch from the viewed round: drop the future timeline; S_cursor is the
      // new anchor (latest) for the retained prefix plus this edit.
      this.entries.length = this.cursor;
      this.latest = base;
    }
    this.entries.push([index, oldValue]);
    base[index] = value;
    this.latest = base;
    this.cursor = this.entries.length;
    return { committed: true, round: this.cursor, index, oldValue, newValue: value };
  }

  commitCell(row, col, value) {
    if (row < 0 || row >= this.rows || col < 0 || col >= this.cols) {
      throw new Error('commitCell: coordinate out of range');
    }
    return this.commit(cellIndex(row, col, this.cols), value);
  }

  undo() {
    if (this.cursor > 0) this.cursor -= 1;
    return this.cursor;
  }

  redo() {
    if (this.cursor < this.entries.length) this.cursor += 1;
    return this.cursor;
  }

  goTo(k) {
    if (!Number.isInteger(k) || k < 0 || k > this.entries.length) {
      throw new Error('goTo: round out of range: ' + k);
    }
    this.cursor = k;
    return this.cursor;
  }

  /** Persisted undo archive string (smallest valid UTF-8 representation). */
  toArchiveText() {
    return serializeArchive({ rows: this.rows, cols: this.cols, entries: this.entries }).text;
  }

  /** Uncompressed human-readable FTU1 text (useful for inspection/export). */
  toPlainArchiveText() {
    return serializeFTU1({ rows: this.rows, cols: this.cols, entries: this.entries });
  }

  /** Byte accounting for the exact persisted archive string. */
  archiveByteInfo() {
    const packed = serializeArchive({ rows: this.rows, cols: this.cols, entries: this.entries });
    return {
      text: packed.text,
      encoding: packed.encoding,
      bytes: packed.bytes,
      plainBytes: packed.plainBytes,
      budget: BUDGET_BYTES,
      withinBudget: packed.bytes <= BUDGET_BYTES,
    };
  }

  /** Persisted anchor: the current (latest) table as JSON text. */
  toCurrentText() {
    return JSON.stringify({ format: 'ftu-current/1', rows: this.rows, cols: this.cols, cells: this.latest });
  }

  static fromTexts({ archiveText, currentText }) {
    const archive = parseArchive(archiveText);
    let current = null;
    let rows = archive.rows;
    let cols = archive.cols;
    if (currentText) {
      const parsed = JSON.parse(currentText);
      current = parsed.cells;
      if (Number.isInteger(parsed.rows)) rows = parsed.rows;
      if (Number.isInteger(parsed.cols)) cols = parsed.cols;
    }
    return new TableHistory({ rows, cols, current, entries: archive.entries });
  }
}

/**
 * Naive reference implementation used only for the size comparison: every round
 * persists a complete deep snapshot of the whole table, serialized as a JSON
 * array of 2D tables — the approach that measured 85206 bytes in the题面.
 */
export function naiveSnapshotArchive(rows, cols, edits) {
  const table = createEmptyTable(rows, cols);
  const snapshots = [];
  for (const edit of edits) {
    table[cellIndex(edit.r, edit.c, cols)] = String(edit.v);
    const grid = [];
    for (let r = 0; r < rows; r++) grid.push(table.slice(r * cols, (r + 1) * cols));
    snapshots.push(grid);
  }
  const text = JSON.stringify(snapshots);
  return { text, bytes: utf8Bytes(text), snapshots };
}
