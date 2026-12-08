// tests/core.tests.mjs
// The single source of truth for functional + performance + size tests.
// Registered into a harness by tests/run-tests.mjs (Node) and by
// src/selfcheck.js (browser). All inputs are synthetic and deterministic.

import {
  utf8Bytes,
  serializeFTU1,
  parseFTU1,
  packText,
  unpackText,
  serializeArchive,
  parseArchive,
  BUDGET_BYTES,
} from '../src/codec.js';
import {
  TableHistory,
  naiveSnapshotArchive,
  cellIndex,
  tablesEqual,
} from '../src/core.js';
import {
  memoryStorage,
  saveHistory,
  loadHistory,
  buildBundle,
  historyFromBundle,
  ARCHIVE_KEY,
  CURRENT_KEY,
} from '../src/persistence.js';
import { runScenario, runStandardChecks, makeEdits, STANDARD_SCENARIOS } from '../src/benchmark.js';

export function registerCoreTests(h) {
  const { test } = h;

  test('budget constant is exactly 16 KiB = 16384 UTF-8 bytes', (a) => {
    a.eq(BUDGET_BYTES, 16384);
    a.eq(16 * 1024, 16384);
  });

  test('utf8Bytes counts UTF-8 bytes (ASCII / CJK / emoji)', (a) => {
    a.eq(utf8Bytes('a'), 1);
    a.eq(utf8Bytes('中'), 3);
    a.eq(utf8Bytes('😀'), 4);
    a.eq(utf8Bytes('中😀'), 7);
    a.eq('😀'.length, 2); // UTF-16 code units, deliberately not the byte count
  });

  test('FTU1 codec round-trips empty, separators, escapes and Unicode', (a) => {
    const tricky = [
      '',
      'plain value',
      'has\ttab',
      'has\nnewline',
      'has\rcarriage return',
      'back\\slash',
      'quote " and apostrophe \'',
      '中文单元格内容',
      'emoji 🎉😀🧑‍💻 and arrows ←→★',
      'control\x01and\x7fdel',
      'mixed\t\n\r\\u0001 end',
    ];
    const archive = { rows: 3, cols: 4, entries: tricky.map((v, i) => [i * 7, v]) };
    const text = serializeFTU1(archive);
    const parsed = parseFTU1(text);
    a.eq(parsed.rows, 3);
    a.eq(parsed.cols, 4);
    a.deepEq(parsed.entries, archive.entries);
    // Every value survives a UTF-8 encode/decode cycle as well.
    const roundTrip = parseFTU1(new TextDecoder().decode(new TextEncoder().encode(text)));
    a.deepEq(roundTrip.entries, archive.entries);
  });

  test('FTUZ1 packed codec round-trips repetitive and random text', (a) => {
    const repetitive = '第45轮编辑·R45C4｜合成单元格内容-deadbeef｜FeishuTableUndo 撤销档案体积核验用例｜abc45xyz。'.repeat(20);
    for (const sample of ['', 'a', 'abc', repetitive, '中文🎉'.repeat(50), '\x00\x01\x02binary-ish']) {
      const packed = packText(sample);
      a.eq(packed.startsWith('FTUZ1\n'), true);
      a.deepEq(unpackText(packed), sample);
    }
    const plain = serializeFTU1({ rows: 45, cols: 4, entries: Array.from({ length: 44 }, (_, k) => [k, repetitive.slice(0, 200 + (k % 13))]) });
    const packed = packText(plain);
    a.ok(utf8Bytes(packed) < utf8Bytes(plain), 'compressed payload should be smaller for templated data');
    a.deepEq(parseArchive(packed).entries, parseFTU1(plain).entries);
  });

  test('serializeArchive picks a valid smallest form that parseArchive restores', (a) => {
    const small = { rows: 2, cols: 2, entries: [[0, 'a'], [1, 'b']] };
    const chosen = serializeArchive(small);
    a.ok(chosen.text === serializeFTU1(small) || chosen.encoding === 'FTUZ1');
    a.deepEq(parseArchive(chosen.text).entries, small.entries);

    const big = {
      rows: 45,
      cols: 4,
      entries: Array.from({ length: 45 }, (_, k) => [
        (k * 3) % 180,
        ('模板化表格内容第' + k + '轮，包含重复的固定句式ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789。').repeat(6),
      ]),
    };
    const chosenBig = serializeArchive(big);
    a.deepEq(parseArchive(chosenBig.text).entries, big.entries);
    a.ok(chosenBig.bytes <= chosenBig.plainBytes, 'chosen encoding must be the smaller one');
  });

  test('parseArchive rejects malformed input', (a) => {
    a.throws(() => parseArchive('not an archive'));
    a.throws(() => parseArchive('FTU1\nno-dims'));
    a.throws(() => parseArchive('FTU1\nx\nbad-line'));
  });

  test('model: one cell per round, undo reaches every complete round', (a) => {
    const h = new TableHistory({ rows: 2, cols: 2 });
    h.commitCell(0, 0, 'A'); // round 1
    h.commitCell(1, 1, 'B'); // round 2
    const s0 = ['', '', '', ''];
    const s1 = ['A', '', '', ''];
    const s2 = ['A', '', '', 'B'];
    a.deepEq(h.stateAt(0), s0);
    a.deepEq(h.stateAt(1), s1);
    a.deepEq(h.stateAt(2), s2);
    a.eq(h.cursor, 2);
    a.eq(h.undo(), 1);
    a.deepEq(h.currentView(), s1);
    a.eq(h.undo(), 0);
    a.deepEq(h.currentView(), s0);
    a.eq(h.redo(), 1);
    a.deepEq(h.currentView(), s1);
    a.eq(h.goTo(2), 2);
    a.deepEq(h.currentView(), s2);
    a.throws(() => h.goTo(3));
  });

  test('model: same cell rewritten consecutively keeps every round exact', (a) => {
    const h = new TableHistory({ rows: 3, cols: 2 });
    const chain = ['alpha', 'beta', 'gamma', 'delta'];
    for (const v of chain) h.commitCell(0, 0, v);
    a.eq(h.length, 4);
    const expected = [['', '', '', '', '', '']];
    for (const v of chain) {
      const t = expected[expected.length - 1].slice();
      t[0] = v;
      expected.push(t);
    }
    for (let k = 0; k <= 4; k++) {
      a.deepEq(h.stateAt(k), expected[k], 'round ' + k);
    }
    // Walk backwards one step at a time through consecutive rewrites.
    for (let k = 4; k >= 0; k--) {
      h.goTo(k);
      a.deepEq(h.currentView(), expected[k], 'cursor round ' + k);
    }
  });

  test('scenario 32x4/32: all 33 full tables match independent oracle and archive <= 16 KiB', (a) => {
    const spec = STANDARD_SCENARIOS[0];
    a.eq(spec.rows, 32);
    a.eq(spec.cols, 4);
    a.eq(spec.count, 32);
    const s = runScenario(spec);
    a.eq(s.history.length, 32);
    for (let k = 0; k <= 32; k++) {
      a.deepEq(s.history.stateAt(k), s.expected[k], '32-scenario round ' + k);
    }
    a.deepEq(s.history.currentView(), s.expected[32]);
    a.eq(s.archiveBytes <= BUDGET_BYTES, true, `archive ${s.archiveBytes} bytes exceeds 16384`);
    a.ok(s.archiveBytes <= 16384, 'archive bytes=' + s.archiveBytes);
    // The naive full-snapshot baseline must still be the large reference size.
    a.ok(s.naiveBytes > BUDGET_BYTES, 'naive baseline should exceed budget, got ' + s.naiveBytes);
    a.ok(s.naiveBytes > s.archiveBytes * 20, `compact should be >20x smaller: naive=${s.naiveBytes} compact=${s.archiveBytes}`);
    // The cited题面 calibration is same order of magnitude as this synthetic workload.
    console.log(`[bench] 32x4/32 naive=${s.naiveBytes}B compact=${s.archiveBytes}B (${s.encoding}, plain=${s.plainArchiveBytes}B)`);
  });

  test('scenario 45x4/45: all 46 full tables match oracle and archive <= 16 KiB', (a) => {
    const spec = STANDARD_SCENARIOS[1];
    a.eq(spec.rows, 45);
    a.eq(spec.cols, 4);
    a.eq(spec.count, 45);
    const s = runScenario(spec);
    a.eq(s.history.length, 45);
    for (let k = 0; k <= 45; k++) {
      a.deepEq(s.history.stateAt(k), s.expected[k], '45-scenario round ' + k);
    }
    a.eq(s.archiveBytes <= BUDGET_BYTES, true, `archive ${s.archiveBytes} bytes exceeds 16384`);
    a.ok(s.naiveBytes > BUDGET_BYTES);
    a.ok(s.naiveBytes > s.archiveBytes * 20);
    console.log(`[bench] 45x4/45 naive=${s.naiveBytes}B compact=${s.archiveBytes}B (${s.encoding}, plain=${s.plainArchiveBytes}B)`);
  });

  test('standardChecks summary reports both mandated scenarios green', (a) => {
    const rows = runStandardChecks();
    a.eq(rows.length, 2);
    for (const row of rows) {
      a.ok(row.withinBudget, row.label + ' archive ' + row.archiveBytes);
      a.ok(row.naiveBytes > 16384, row.label + ' naive ' + row.naiveBytes);
      a.ok(row.reductionVsNaive > 20);
    }
  });

  test('close-and-recover: archive + current table restore every round (32 and 45)', (a) => {
    for (const spec of STANDARD_SCENARIOS) {
      const s = runScenario(spec);
      const archiveText = s.history.toArchiveText();
      const currentText = s.history.toCurrentText();
      // Simulate a fresh page: new instance built only from persisted strings.
      const restored = TableHistory.fromTexts({ archiveText, currentText });
      a.eq(restored.rows, spec.rows);
      a.eq(restored.cols, spec.cols);
      a.eq(restored.length, spec.count);
      a.deepEq(restored.latest, s.expected[spec.count]);
      for (let k = 0; k <= spec.count; k++) {
        a.deepEq(restored.stateAt(k), s.expected[k], `recovered ${spec.id} round ${k}`);
      }
      // Archive text itself must be valid UTF-8 text and byte-measurable.
      a.eq(utf8Bytes(archiveText), s.archiveBytes);
    }
  });

  test('localStorage-shaped persistence round-trips through a storage stub', (a) => {
    const s = runScenario(STANDARD_SCENARIOS[0]);
    const store = memoryStorage();
    const stats = saveHistory(s.history, store);
    a.ok(stats.archiveBytes > 0);
    a.eq(store.getItem(ARCHIVE_KEY).slice(0, 5), s.history.toArchiveText().slice(0, 5));
    const loaded = loadHistory(store);
    a.ok(loaded instanceof TableHistory);
    a.eq(loaded.length, 32);
    for (let k = 0; k <= 32; k++) a.deepEq(loaded.stateAt(k), s.expected[k]);
    a.ok(store.getItem(CURRENT_KEY).includes('ftu-current/1'));
  });

  test('recovery bundle export/import round-trips', (a) => {
    const s = runScenario(STANDARD_SCENARIOS[1]);
    const bundle = buildBundle(s.history);
    const json = JSON.stringify(bundle);
    const restored = historyFromBundle(JSON.parse(json));
    a.eq(restored.length, 45);
    for (let k = 0; k <= 45; k++) a.deepEq(restored.stateAt(k), s.expected[k]);
    a.throws(() => historyFromBundle({ format: 'nope' }));
  });

  test('no-op edit (same value) creates no round and no archive growth', (a) => {
    const h = new TableHistory({ rows: 4, cols: 4 });
    const r1 = h.commitCell(0, 0, 'x');
    a.eq(r1.committed, true);
    const before = h.toArchiveText();
    const r2 = h.commitCell(0, 0, 'x');
    a.eq(r2.committed, false);
    a.eq(h.length, 1);
    a.eq(h.toArchiveText(), before);
    // Setting an empty cell to '' is also a no-op.
    a.eq(h.commitCell(1, 1, '').committed, false);
    a.eq(h.length, 1);
  });

  test('editing an earlier round branches and truncates the future', (a) => {
    const h = new TableHistory({ rows: 2, cols: 2 });
    h.commitCell(0, 0, 'a'); // 1
    h.commitCell(0, 1, 'b'); // 2
    h.commitCell(1, 0, 'c'); // 3
    h.commitCell(1, 1, 'd'); // 4
    h.goTo(2);
    const branch = h.commitCell(0, 0, 'a-CHANGED'); // branches at round 2
    a.eq(branch.committed, true);
    a.eq(h.length, 3);
    a.eq(h.cursor, 3);
    const expected = [
      ['', '', '', ''],
      ['a', '', '', ''],
      ['a', 'b', '', ''],
      ['a-CHANGED', 'b', '', ''],
    ];
    for (let k = 0; k <= 3; k++) a.deepEq(h.stateAt(k), expected[k], 'branch round ' + k);
    // Persisted branch recovers identically.
    const restored = TableHistory.fromTexts({ archiveText: h.toArchiveText(), currentText: h.toCurrentText() });
    for (let k = 0; k <= 3; k++) a.deepEq(restored.stateAt(k), expected[k]);
  });

  test('coordinate mapping covers every one of 180 cells (45x4)', (a) => {
    const h = new TableHistory({ rows: 45, cols: 4 });
    const expected = new Array(180).fill('');
    for (let r = 0; r < 45; r++) {
      for (let c = 0; c < 4; c++) {
        const i = cellIndex(r, c, 4);
        const v = `cell-r${r}-c${c}-${i}`;
        h.commitCell(r, c, v);
        expected[i] = v;
      }
    }
    a.eq(h.length, 180);
    a.deepEq(h.stateAt(180), expected);
    // Round 90 must contain exactly the first 90 filled cells in order.
    const mid = h.stateAt(90);
    for (let i = 0; i < 180; i++) {
      const r = Math.floor(i / 4);
      const c = i % 4;
      const shouldBeFilled = i < 90; // edits were issued row-major, one per cell
      a.eq(mid[i], shouldBeFilled ? `cell-r${r}-c${c}-${i}` : '', 'mid cell ' + i);
    }
  });

  test('overwriting a non-empty cell with empty string stores the inverse', (a) => {
    const h = new TableHistory({ rows: 1, cols: 1 });
    h.commit(0, 'keep me');
    h.commit(0, '');
    a.eq(h.length, 2);
    a.deepEq(h.stateAt(2), ['']);
    a.deepEq(h.stateAt(1), ['keep me']);
    a.deepEq(h.stateAt(0), ['']);
    a.deepEq(h.entries, [[0, ''], [0, 'keep me']]);
  });

  test('boundary: same-cell consecutive long templated rewrites stay recoverable and compact', (a) => {
    const s = runScenario({ rows: 45, cols: 4, count: 45, seed: 777, pattern: 'same-cell', valueStyle: 'long' });
    for (let k = 0; k <= 45; k++) a.deepEq(s.history.stateAt(k), s.expected[k], 'long same-cell round ' + k);
    a.eq(s.archiveBytes <= BUDGET_BYTES, true, `harsh archive ${s.archiveBytes}B (plain ${s.plainArchiveBytes}B, ${s.encoding})`);
    console.log(`[bench] harsh 45 same-cell long: naive=${s.naiveBytes}B archive=${s.archiveBytes}B plain=${s.plainArchiveBytes}B encoding=${s.encoding}`);
  });

  test('boundary: unicode-heavy edits round-trip with exact UTF-8 byte accounting', (a) => {
    const s = runScenario({ rows: 16, cols: 4, count: 16, seed: 99, pattern: 'random', valueStyle: 'unicode' });
    for (let k = 0; k <= 16; k++) a.deepEq(s.history.stateAt(k), s.expected[k]);
    const restored = TableHistory.fromTexts({ archiveText: s.history.toArchiveText(), currentText: s.history.toCurrentText() });
    for (let k = 0; k <= 16; k++) a.deepEq(restored.stateAt(k), s.expected[k]);
    a.ok(s.archiveBytes <= BUDGET_BYTES);
  });

  test('performance: reconstructing all rounds of 45 edits is fast', (a) => {
    const s = runScenario(STANDARD_SCENARIOS[1]);
    const started = (typeof performance !== 'undefined' ? performance.now() : Date.now());
    for (let k = 0; k <= 45; k++) s.history.stateAt(k);
    const elapsed = (typeof performance !== 'undefined' ? performance.now() : Date.now()) - started;
    a.ok(elapsed < 1000, 'all-round reconstruction took ' + elapsed + 'ms');
  });

  test('stress: 500 edits across 45x4 remain correct and responsive', (a) => {
    const edits = makeEdits({ rows: 45, cols: 4, count: 500, seed: 555, pattern: 'random', valueStyle: 'mixed' });
    const h = new TableHistory({ rows: 45, cols: 4 });
    const oracle = new Array(180).fill('');
    for (const e of edits) {
      h.commitCell(e.r, e.c, e.v);
      oracle[e.index] = e.v;
    }
    a.eq(h.length, 500);
    const started = Date.now();
    a.deepEq(h.stateAt(500), oracle);
    a.deepEq(h.stateAt(0), new Array(180).fill(''));
    const mid = h.stateAt(250);
    // Spot-check that mid differs from tip where the last 250 edits landed; just ensure it is a valid full table.
    a.eq(mid.length, 180);
    const elapsed = Date.now() - started;
    a.ok(elapsed < 2000, 'stress reconstruction took ' + elapsed + 'ms');
    const restored = TableHistory.fromTexts({ archiveText: h.toArchiveText(), currentText: h.toCurrentText() });
    a.deepEq(restored.stateAt(500), oracle);
  });

  test('naive baseline helper produces the 85206-scale snapshot shape', (a) => {
    // The题面 cites 85206 bytes for the naive full-snapshot archive on the
    // 32x4/32 workload. Our deterministic mixed generator is a synthetic
    // stand-in; assert the shape and scale are real (tens of KB), not a stub.
    const edits = makeEdits(STANDARD_SCENARIOS[0]);
    const naive = naiveSnapshotArchive(32, 4, edits);
    a.eq(naive.snapshots.length, 32);
    a.eq(naive.snapshots[0].length, 32);
    a.eq(naive.snapshots[0][0].length, 4);
    a.ok(naive.bytes > 40000, 'naive archive scale should be tens of KB, got ' + naive.bytes);
    console.log(`[bench] naive shape check bytes=${naive.bytes} (题面 reference: 85206)`);
  });

  test('tablesEqual helper behaves correctly', (a) => {
    a.eq(tablesEqual(['a', 'b'], ['a', 'b']), true);
    a.eq(tablesEqual(['a', 'b'], ['a', 'c']), false);
    a.eq(tablesEqual(['a'], ['a', 'b']), false);
  });
}
