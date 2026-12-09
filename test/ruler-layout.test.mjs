/**
 * ruler-layout.test.mjs —— 纯布局模型的 Node 测试（node:test，零依赖）。
 * 运行：node --test test/ruler-layout.test.mjs
 * 浏览器侧的同名规则在 tests.html 中对真实 DOM 再验一遍。
 */

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { distributeWidths, physicalColumns, checkTiling } from '../js/ruler-layout.js';

function seededRng(seed) {
  let s = seed >>> 0;
  return () => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 4294967296;
  };
}

test('题面点名：127px / 7 列 LTR，余 1px 在阅读起点', () => {
  assert.deepEqual(distributeWidths(127, 7, 'ltr'), [19, 18, 18, 18, 18, 18, 18]);
  const cols = physicalColumns(127, 7, 'ltr');
  assert.equal(cols[0].physicalLeft, 0);
  assert.equal(cols[0].physicalRight, 19);
  assert.equal(cols[6].physicalLeft, 109);
  assert.equal(cols[6].physicalRight, 127);
});

test('题面点名：127px / 7 列 RTL，余 1px 在物理最右的阅读起点', () => {
  assert.deepEqual(distributeWidths(127, 7, 'rtl'), [19, 18, 18, 18, 18, 18, 18]);
  const cols = physicalColumns(127, 7, 'rtl');
  assert.equal(cols[0].width, 19);
  assert.equal(cols[0].physicalLeft, 108);
  assert.equal(cols[0].physicalRight, 127);
  assert.equal(cols[0].startEdgeX, 127, 'RTL 起点边线锚点是列的右缘');
  assert.equal(cols[6].physicalLeft, 0);
  assert.equal(cols[6].physicalRight, 18);
});

test('127px / 5 列对照：余数 2 全部前置到阅读起点', () => {
  assert.deepEqual(distributeWidths(127, 5, 'ltr'), [26, 26, 25, 25, 25]);
  assert.deepEqual(distributeWidths(127, 5, 'rtl'), [26, 26, 25, 25, 25]);
});

test('整除与等宽边界', () => {
  assert.deepEqual(distributeWidths(126, 7), [18, 18, 18, 18, 18, 18, 18]);
  assert.deepEqual(distributeWidths(7, 7), [1, 1, 1, 1, 1, 1, 1]);
  assert.deepEqual(distributeWidths(0, 7), [0, 0, 0, 0, 0, 0, 0]);
});

test('总宽小于列数：3 / 7 与 1 / 5', () => {
  assert.deepEqual(distributeWidths(3, 7), [1, 1, 1, 0, 0, 0, 0]);
  assert.deepEqual(distributeWidths(1, 5, 'rtl'), [1, 0, 0, 0, 0]);
  for (const w of distributeWidths(3, 7)) assert.ok(Number.isInteger(w) && w >= 0);
});

test('非法输入抛错', () => {
  assert.throws(() => distributeWidths(127, 0), /正整数/);
  assert.throws(() => distributeWidths(127, -3), /正整数/);
  assert.throws(() => distributeWidths(127, 7.2), /正整数/);
  assert.throws(() => distributeWidths(-1, 7), /非负整数/);
  assert.throws(() => distributeWidths(12.5, 7), /非负整数/);
  assert.throws(() => distributeWidths(127, 7, 'ttb'), /未知阅读方向/);
});

test('属性不变量：5000 组随机组合（含 5/7 列与双向）', () => {
  const rng = seededRng(20261209);
  for (let i = 0; i < 5000; i += 1) {
    const total = Math.floor(rng() * 2000);
    const columns = 1 + Math.floor(rng() * 20);
    const dir = rng() > 0.5 ? 'ltr' : 'rtl';
    const widths = distributeWidths(total, columns, dir);
    const base = Math.floor(total / columns);
    const rem = total - base * columns;

    assert.equal(widths.length, columns);
    assert.ok(widths.every((w) => Number.isInteger(w) && w >= 0));
    assert.equal(widths.reduce((a, b) => a + b, 0), total);
    assert.ok(Math.max(...widths) - Math.min(...widths) <= 1);
    widths.forEach((w, k) => assert.equal(w, base + (k < rem ? 1 : 0)));

    const tiling = checkTiling(total, columns, dir);
    assert.ok(tiling.ok, `case ${i} total=${total} cols=${columns} dir=${dir}: ${tiling.failures.join('; ')}`);
  }
});

test('题面 37 行样本配置在 960/1180 两档与 5px 侧栏扣除下全部可拼接', async () => {
  const { SAMPLE_ROWS } = await import('../js/samples.js');
  assert.equal(SAMPLE_ROWS.length, 37);
  for (const width of [960, 1180]) {
    for (const row of SAMPLE_ROWS) {
      const rulerWidth = width - row.sidebar;
      const tiling = checkTiling(rulerWidth, row.columns, row.dir);
      assert.ok(tiling.ok, `${row.id} @${width}: ${tiling.failures.join('; ')}`);
      assert.ok([5, 7].includes(row.columns));
      assert.ok([0, 5].includes(row.sidebar));
    }
  }
});
