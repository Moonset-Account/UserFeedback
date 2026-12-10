'use strict';

const { test } = require('node:test');
const assert = require('node:assert/strict');
const { createModel, labelFor, createPlan, applyPlan } = require('../../src/model.js');
const { createView } = require('../../src/view.js');
const { createDocument } = require('./fake-dom.js');

function build(n, startAt) {
  const seq = Array.from({ length: n }, (_, i) => i + (startAt ?? 0));
  const model = createModel(n, seq.slice(), seq.slice());
  const view = createView(createDocument(), model);
  return { model, view };
}

/** 收集视图中所有交叉点格在某一时刻的文本快照。 */
function snapshot(model, view) {
  const map = new Map();
  for (let r = 0; r < model.n; r++) {
    for (let c = 0; c < model.n; c++) {
      map.set(r + ',' + c, view.cellAt(r, c).textContent);
    }
  }
  return map;
}

/**
 * “无拼合”不变量：某格自初始/上一轮以来的每次 textContent 写入，
 * 必须恰好等于“该轮通知前的旧标签”或“通知后的新标签”之一，
 * 且每个受影响格在一轮通知中至多被写一次。
 */
function assertNoBlend(model, view, plan, before) {
  const after = snapshot(model, view);
  const writeCountPerCell = new Map();
  for (const { r, c } of plan.affected) {
    const key = r + ',' + c;
    const el = view.cellAt(r, c);
    const writes = el.writes;
    const latest = writes[writes.length - 1];
    const allowed = new Set([before.get(key), labelFor(model, r, c)]);
    assert.ok(allowed.has(latest), `格子 ${key} 出现新旧坐标拼合: "${latest}"`);
    assert.equal(latest, after.get(key));
    writeCountPerCell.set(key, (writeCountPerCell.get(key) || 0) + 1);
  }
  for (const [key, count] of writeCountPerCell) {
    assert.equal(count, 1, `格子 ${key} 一轮内被写了 ${count} 次`);
  }
}

test('初始渲染：所有交叉点展示成对坐标，格数为 n²', () => {
  const { model, view } = build(3);
  assert.equal(view.cells.length, 9);
  assert.equal(view.cellAt(2, 1).textContent, '横2｜竖1');
});

test('DOM 结构：交叉点格与行/列坐标头分属容器，头部各 n 个且不混入网格', () => {
  const { model, view } = build(4);
  assert.equal(view.root.className, 'cal-wrap');
  assert.equal(view.hHeaders.length, 4);
  assert.equal(view.vHeaders.length, 4);
  const grid = view.root.children[1].children[1];
  assert.equal(grid.className, 'cal-grid');
  assert.equal(grid.children.length, 16);
  assert.ok(grid.children.every((el) => el.className === 'cal-cell'));
  assert.equal(view.root.children[0].children.length, 5); // 角标空位 + 4 行头
});

test('随附样例（视图层）：首轮恰好 5 次交叉点文本写入，第二轮 0 次', () => {
  const { model, view } = build(3);
  const before1 = snapshot(model, view);

  const plan1 = createPlan(model, 1, 10, 2, 20);
  applyPlan(model, plan1);
  const writes1 = view.renderPlan(plan1);
  assert.equal(writes1, 5);
  assertNoBlend(model, view, plan1, before1);
  assert.equal(view.cellAt(1, 2).textContent, '横10｜竖20');
  assert.equal(view.cellAt(1, 0).textContent, '横10｜竖0');
  assert.equal(view.cellAt(0, 2).textContent, '横0｜竖20');
  assert.equal(view.cellAt(0, 0).textContent, '横0｜竖0');

  // 同样的通知再来一次：停在原位，零写入
  const plan2 = createPlan(model, 1, 10, 2, 20);
  applyPlan(model, plan2);
  const writes2 = view.renderPlan(plan2);
  assert.equal(plan2.noop, true);
  assert.equal(writes2, 0);
  // 全部格子文本保持不变
  for (const [key, text] of snapshot(model, view)) {
    assert.equal(view.cellAt(...key.split(',').map(Number)).textContent, text);
  }
});

test('原子性：每一轮通知的每次写入都是完整的“横X｜竖Y”，不存在拼合', () => {
  const { model, view } = build(6);
  const rounds = [
    [2, 40, 3, 50],
    [2, 41, 3, 51], // 同一对连续再移
    [0, -9, 5, 77],
    [2, 41, 3, 51]  // 回到上一位置前先停在原位一次（noop）
  ];
  for (const [hi, ht, vi, vt] of rounds) {
    const before = snapshot(model, view);
    const plan = createPlan(model, hi, ht, vi, vt);
    applyPlan(model, plan);
    view.renderPlan(plan);
    if (!plan.noop) assertNoBlend(model, view, plan, before);
    for (const el of view.cells) {
      assert.match(el.textContent, /^横-?\d+｜竖-?\d+$/, `标签格式被破坏: "${el.textContent}"`);
    }
  }
});

test('仅动一线：只有整行（或整列）n 个格子被改写，其余格子零写入', () => {
  const { model, view } = build(4);
  const plan = createPlan(model, 1, 33, 2, model.v[2]);
  applyPlan(model, plan);
  const writes = view.renderPlan(plan);
  assert.equal(writes, 4);
  for (let r = 0; r < 4; r++) {
    for (let c = 0; c < 4; c++) {
      const el = view.cellAt(r, c);
      if (r === 1) {
        assert.equal(el.textContent, labelFor(model, r, c));
      } else {
        assert.equal(el.writes.length, 1); // 仅初始渲染的那一次
      }
    }
  }
});

test('边界 n=17 与 n=37：双线位移写入恰为 2n-1，noop 为 0，且全部写入无拼合', () => {
  for (const n of [17, 37]) {
    const { model, view } = build(n);
    const before = snapshot(model, view);
    const plan = createPlan(model, 3, 900, n - 4, -900);
    applyPlan(model, plan);
    const writes = view.renderPlan(plan);
    assert.equal(writes, 2 * n - 1);
    assert.ok(writes <= 2 * n - 1);
    assertNoBlend(model, view, plan, before);

    const noop = createPlan(model, 3, 900, n - 4, -900);
    applyPlan(model, noop);
    assert.equal(view.renderPlan(noop), 0);
  }
});

test('多轮通知累计：改写数与受影响集合始终与模型计划一致，不重不漏', () => {
  const { model, view } = build(5);
  let total = 0;
  const moves = [
    [0, 10, 0, 20],
    [0, 11, 0, 20], // 竖线不动 -> n
    [4, 12, 4, 22],
    [4, 12, 4, 22]  // noop -> 0
  ];
  for (const [hi, ht, vi, vt] of moves) {
    const plan = createPlan(model, hi, ht, vi, vt);
    applyPlan(model, plan);
    total += view.renderPlan(plan);
  }
  assert.equal(total, 9 + 5 + 9 + 0);
  // 终态：所有格子与模型一致
  for (let r = 0; r < 5; r++) {
    for (let c = 0; c < 5; c++) {
      assert.equal(view.cellAt(r, c).textContent, labelFor(model, r, c));
    }
  }
});
