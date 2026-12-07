import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import {
  mergeIntervals,
  subtractIntervals,
  subtractPieces,
  clipPieces,
  mergePieces,
  intervalContains,
} from '../index.mjs';

const m = (min) => min * 60_000;

describe('interval 集合运算（半开区间）', () => {
  test('mergeIntervals 合并相交与首尾相接', () => {
    const merged = mergeIntervals([
      { start: 0, end: m(10) },
      { start: m(10), end: m(20) }, // 相接
      { start: m(25), end: m(30) },
      { start: m(28), end: m(40) }, // 相交
    ]);
    assert.deepEqual(merged, [
      { start: 0, end: m(20) },
      { start: m(25), end: m(40) },
    ]);
  });

  test('mergeIntervals 丢弃空区间并排序', () => {
    assert.deepEqual(
      mergeIntervals([{ start: 5, end: 5 }, { start: 2, end: 3 }, { start: 1, end: 4 }]),
      [{ start: 1, end: 4 }],
    );
  });

  test('subtractIntervals 从中间扣除得到两段', () => {
    const out = subtractIntervals([{ start: 0, end: m(100) }], [
      { start: m(20), end: m(30) },
    ]);
    assert.deepEqual(out, [
      { start: 0, end: m(20) },
      { start: m(30), end: m(100) },
    ]);
  });

  test('subtractIntervals 全包含时删除；不相交时原样保留', () => {
    assert.deepEqual(
      subtractIntervals([{ start: m(10), end: m(20) }], [{ start: 0, end: m(100) }]),
      [],
    );
    assert.deepEqual(
      subtractIntervals([{ start: m(10), end: m(20) }], [{ start: m(30), end: m(40) }]),
      [{ start: m(10), end: m(20) }],
    );
  });

  test('subtractPieces 在切割后保留 sources 元数据', () => {
    const pieces = [
      { start: 0, end: m(100), sources: [{ windowIndex: 0, localDate: '2026-11-01' }] },
    ];
    const out = subtractPieces(pieces, [{ start: m(40), end: m(60) }]);
    assert.equal(out.length, 2);
    assert.deepEqual(out.map((p) => [p.start, p.end]), [[0, m(40)], [m(60), m(100)]]);
    assert.equal(out[0].sources[0].localDate, '2026-11-01');
    assert.equal(out[1].sources[0].windowIndex, 0);
  });

  test('多个闭馆切割区间可连续扣除', () => {
    const out = subtractPieces(
      [{ start: 0, end: m(120) }],
      [
        { start: m(10), end: m(20) },
        { start: m(40), end: m(50) },
        { start: m(90), end: m(120) },
      ],
    );
    assert.deepEqual(
      out.map((p) => [p.start, p.end]),
      [[0, m(10)], [m(20), m(40)], [m(50), m(90)]],
    );
  });

  test('clipPieces 裁剪到查询范围', () => {
    const out = clipPieces([{ start: m(0), end: m(100) }], { start: m(20), end: m(60) });
    assert.deepEqual(out.map((p) => [p.start, p.end]), [[m(20), m(60)]]);
  });

  test('mergePieces 合并并汇总 sources', () => {
    const out = mergePieces([
      { start: 0, end: m(10), sources: [{ windowIndex: 0, localDate: 'D1' }] },
      { start: m(10), end: m(20), sources: [{ windowIndex: 1, localDate: 'D1' }] },
      { start: m(30), end: m(40), sources: [{ windowIndex: 2, localDate: 'D2' }] },
    ]);
    assert.equal(out.length, 2);
    assert.equal(out[0].end, m(20));
    assert.deepEqual(out[0].sources.map((s) => s.windowIndex), [0, 1]);
    assert.equal(out[1].sources[0].windowIndex, 2);
  });

  test('intervalContains 遵循半开约定（起点含、终点不含）', () => {
    const r = { start: m(10), end: m(20) };
    assert.equal(intervalContains(r, m(10)), true);
    assert.equal(intervalContains(r, m(15)), true);
    assert.equal(intervalContains(r, m(20)), false);
  });
});
