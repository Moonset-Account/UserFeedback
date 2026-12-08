// src/benchmark.js
// Deterministic synthetic workloads for the two mandated acceptance scenarios
// (32x4 / 32 edits and 45x4 / 45 edits) plus harsher boundary workloads.
// Everything is generated locally from a seeded PRNG: no network, no external
// data. The same module runs in Node tests and in the browser self-test panel.

import { TableHistory, naiveSnapshotArchive, cellIndex, createEmptyTable, utf8Bytes } from './core.js';

// Deterministic mulberry32 PRNG.
export function mulberry32(seed) {
  let a = seed >>> 0;
  return function random() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function seededHex(rand, len) {
  const alphabet = '0123456789abcdef';
  let out = '';
  for (let i = 0; i < len; i++) out += alphabet[Math.floor(rand() * 16)];
  return out;
}

/**
 * Build one deterministic edit sequence.
 * pattern:
 *   'row-fill'  - edit k targets row (k-1) % rows, column cycles 0..cols-1
 *                  (the 32-edit/32-row shape from the题面 calibration)
 *   'same-cell' - every edit rewrites the same cell (consecutive rewrites)
 *   'random'    - seeded pseudo-random coordinates
 * valueStyle:
 *   'mixed'     - realistic ~100-140 UTF-8 byte templated cell text (CJK+ASCII)
 *   'short'     - compact identifiers
 *   'long'      - long templated strings (~1.2-2 KB) for stressing the budget
 *   'unicode'    - heavy CJK + emoji + combining marks (UTF-8 byte boundary)
 */
export function makeEdits({
  rows = 32,
  cols = 4,
  count = 32,
  seed = 20261209,
  pattern = 'row-fill',
  valueStyle = 'mixed',
} = {}) {
  const rand = mulberry32(seed);
  const edits = [];
  for (let k = 1; k <= count; k++) {
    let r;
    let c;
    if (pattern === 'same-cell') {
      r = 0;
      c = 0;
    } else if (pattern === 'random') {
      r = Math.floor(rand() * rows);
      c = Math.floor(rand() * cols);
    } else {
      r = (k - 1) % rows;
      c = (k - 1) % cols;
    }
    let v;
    if (valueStyle === 'short') {
      v = `e${k}-r${r + 1}c${c + 1}`;
    } else if (valueStyle === 'unicode') {
      v = `第${k}轮·行${r + 1}列${c + 1}🎉合成内容😀🧑‍💻←→★`;
    } else if (valueStyle === 'long') {
      const head = `第${k}轮编辑：第${r + 1}行第${c + 1}列的长文本单元格内容，用于压力核验撤销档案体积约束。`;
      const filler = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789abcdefghijklmnopqrstuvwxyz';
      const pad = (k % 7) + 2; // 2..8 repeated blocks
      v = head + Array.from({ length: pad }, () => `${filler}-${seededHex(rand, 12)}`).join('｜');
    } else {
      v =
        `第${k}轮编辑·R${r + 1}C${c + 1}` +
        `｜合成单元格内容-${seededHex(rand, 8)}` +
        `｜FeishuTableUndo 撤销档案体积核验用例` +
        `｜abc${k}xyz。`;
    }
    edits.push({ k, r, c, index: cellIndex(r, c, cols), v });
  }
  return edits;
}

/**
 * Run a scenario through the real TableHistory API and build an independent
 * oracle: expected[k] is a full flat table snapshot after k rounds, maintained
 * by a separate, deliberately simple simulation.
 */
export function runScenario(options) {
  const { rows, cols, count } = options;
  const edits = makeEdits(options);
  const history = new TableHistory({ rows, cols });

  const oracle = createEmptyTable(rows, cols);
  const expected = [oracle.slice()]; // expected[0] = initial

  const commitLog = [];
  for (const e of edits) {
    const result = history.commitCell(e.r, e.c, e.v);
    if (!result.committed) throw new Error('benchmark: edit was a no-op unexpectedly');
    oracle[e.index] = e.v;
    expected.push(oracle.slice());
    commitLog.push(result);
  }

  const info = history.archiveByteInfo();
  const naive = naiveSnapshotArchive(rows, cols, edits);

  return {
    options: { rows, cols, count, seed: options.seed, pattern: options.pattern, valueStyle: options.valueStyle },
    edits,
    history,
    expected,
    commitLog,
    archiveText: info.text,
    encoding: info.encoding,
    archiveBytes: info.bytes,
    plainArchiveBytes: info.plainBytes,
    naiveBytes: naive.bytes,
    naiveText: naive.text,
    currentBytes: utf8Bytes(history.toCurrentText()),
  };
}

export const STANDARD_SCENARIOS = [
  { id: 's32', label: '32 行 × 4 列 · 32 次编辑', rows: 32, cols: 4, count: 32, seed: 49523, pattern: 'row-fill', valueStyle: 'mixed' },
  { id: 's45', label: '45 行 × 4 列 · 45 次编辑', rows: 45, cols: 4, count: 45, seed: 49524, pattern: 'row-fill', valueStyle: 'mixed' },
];

/** Run both mandated scenarios and return compact measurement rows. */
export function runStandardChecks() {
  return STANDARD_SCENARIOS.map((spec) => {
    const s = runScenario(spec);
    return {
      id: s.options.id || spec.id,
      label: spec.label,
      rows: s.rows ?? spec.rows,
      cols: spec.cols ?? spec.cols,
      count: spec.count,
      archiveBytes: s.archiveBytes,
      plainArchiveBytes: s.plainArchiveBytes,
      encoding: s.encoding,
      naiveBytes: s.naiveBytes,
      currentBytes: s.currentBytes,
      withinBudget: s.archiveBytes <= 16 * 1024,
      reductionVsNaive: s.naiveBytes / s.archiveBytes,
    };
  });
}
