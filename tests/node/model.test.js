'use strict';

const { test } = require('node:test');
const assert = require('node:assert/strict');
const { createModel, labelFor, createPlan, applyPlan, notify } = require('../../src/model.js');

function model(n, startAt) {
  const seq = Array.from({ length: n }, (_, i) => i + (startAt ?? 0));
  return createModel(n, seq.slice(), seq.slice());
}

test('初始网格：n×n 个交叉点标签同时含两条线的坐标', () => {
  const m = model(3);
  assert.equal(labelFor(m, 0, 0), '横0｜竖0');
  assert.equal(labelFor(m, 2, 1), '横2｜竖1');
  assert.deepEqual(m.h, [0, 1, 2]);
  assert.deepEqual(m.v, [0, 1, 2]);
});

test('两线均位移：改写数为 2n-1，受影响集合为整行并整列且交叉格只出现一次', () => {
  const m = model(3);
  const plan = createPlan(m, 1, 10, 2, 20);
  assert.equal(plan.changedH, true);
  assert.equal(plan.changedV, true);
  assert.equal(plan.noop, false);
  assert.equal(plan.writes, 5); // 2*3-1
  const keys = plan.affected.map((p) => p.r + ',' + p.c).sort();
  assert.deepEqual(keys, ['0,2', '1,0', '1,1', '1,2', '2,2']);
  // 计划阶段模型不变
  assert.deepEqual(m.h, [0, 1, 2]);
});

test('随附样例：1号横线移至10、2号竖线移至20 后，5 个交叉点显示新坐标对', () => {
  const m = model(3);
  const plan = notify(m, 1, 10, 2, 20);
  assert.equal(plan.writes, 5);
  const expected = new Set(['1,0', '1,1', '1,2', '0,2', '2,2']);
  for (let r = 0; r < 3; r++) {
    for (let c = 0; c < 3; c++) {
      const text = labelFor(m, r, c);
      if (expected.has(r + ',' + c)) {
        assert.ok(text.includes('横10') || text.includes('竖20'));
      } else {
        assert.equal(text, '横' + r + '｜竖' + c);
      }
    }
  }
  // 第二轮收到“同样通知”：全部停在原位 -> noop，零改写
  const again = notify(m, 1, 10, 2, 20);
  assert.equal(again.noop, true);
  assert.equal(again.writes, 0);
  assert.deepEqual(again.affected, []);
});

test('仅一根横线位移：改写数为 n；仅一根竖线位移：改写数为 n', () => {
  const m1 = model(4);
  const ph = createPlan(m1, 0, 99, 1, m1.v[1]); // 竖线停在原位
  assert.equal(ph.changedH, true);
  assert.equal(ph.changedV, false);
  assert.equal(ph.writes, 4);
  assert.deepEqual(ph.affected.map((p) => p.r), [0, 0, 0, 0]);

  const m2 = model(4);
  const pv = createPlan(m2, 2, m2.h[2], 3, -7); // 横线停在原位
  assert.equal(pv.changedH, false);
  assert.equal(pv.changedV, true);
  assert.equal(pv.writes, 4);
  assert.deepEqual(pv.affected.map((p) => p.c), [3, 3, 3, 3]);
});

test('重复停在原位的通知仍被建模（noop），坐标与改写数均不变', () => {
  const m = model(5);
  const before = { h: m.h.slice(), v: m.v.slice() };
  const plan = notify(m, 2, m.h[2], 4, m.v[4]);
  assert.equal(plan.noop, true);
  assert.equal(plan.writes, 0);
  assert.deepEqual(m.h, before.h);
  assert.deepEqual(m.v, before.v);
});

test('边界边长 17 与 37：双线位移上限恰为 2n-1，单线为 n', () => {
  for (const n of [17, 37]) {
    const m = model(n);
    const both = createPlan(m, 0, 100, n - 1, 200);
    assert.equal(both.writes, 2 * n - 1);
    const onlyH = createPlan(m, 0, 100, n - 1, m.v[n - 1]);
    assert.equal(onlyH.writes, n);
    const none = createPlan(m, 0, m.h[0], n - 1, m.v[n - 1]);
    assert.equal(none.writes, 0);
  }
});

test('标签始终成对生成：applyPlan 后任意交叉点文本同时反映两条线的当前坐标', () => {
  const m = model(3);
  applyPlan(m, notify(m, 1, 10, 2, 20));
  assert.equal(labelFor(m, 1, 2), '横10｜竖20'); // 双新
  assert.equal(labelFor(m, 1, 0), '横10｜竖0');  // 横新竖旧
  assert.equal(labelFor(m, 0, 2), '横0｜竖20');  // 横旧竖新
  assert.equal(labelFor(m, 0, 0), '横0｜竖0');   // 双旧
});

test('非法输入被拒绝：越界序号、非整数坐标、长度不符的初始数组', () => {
  const m = model(3);
  assert.throws(() => createPlan(m, 3, 1, 0, 1));
  assert.throws(() => createPlan(m, 0, 1, -1, 1));
  assert.throws(() => createPlan(m, 0, 1.5, 0, 1));
  assert.throws(() => createModel(3, [0, 1], [0, 1, 2]));
});
