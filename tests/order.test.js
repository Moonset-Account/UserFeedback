'use strict';

/*
 * 校样台 · 纯逻辑测试（Node 内置 node:test，零依赖）
 * 运行：node --test tests/order.test.js   （或 bash tests/run.sh）
 *
 * 覆盖：
 *  - 子页数量 4..7 的边界夹取与初始次序；
 *  - 提到最前（题面核心动作：页尾 → 最前）、移到最后、逐位移动、指定下标；
 *  - 首/尾边界空操作；
 *  - 4..7 各数量下，确定性随机反复调整（含数百次操作）的排列不变量；
 *  - 草稿键按 id 隔离；
 *  - UMD 双用加载（浏览器全局 ProofCore 与 Node require 同源文件）。
 */

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const Core = require(path.join(__dirname, '..', 'js', 'proof-core.js'));

function mulberry32(seed) {
  return function () {
    seed |= 0;
    seed = (seed + 0x6D2B79F5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

test('UMD 核心在 Node 下导出完整 API 且七页元数据齐备', () => {
  assert.equal(typeof Core.moveToFront, 'function');
  assert.equal(typeof Core.moveBy, 'function');
  assert.equal(Core.PAGE_DEFS.length, 7);
  assert.deepEqual(Core.PAGE_DEFS.map((p) => p.id), ['p1', 'p2', 'p3', 'p4', 'p5', 'p6', 'p7']);
  for (const p of Core.PAGE_DEFS) {
    assert.ok(p.seed && p.seed.includes(p.id), `合成草稿 ${p.id} 带自身编号标记`);
    assert.equal(Core.SEED_DRAFTS[p.id], p.seed);
    assert.equal(Core.draftKey(p.id), `proofstation:draft:v1:${p.id}`);
  }
});

test('clampCount 把任意输入夹在 4..7', () => {
  assert.equal(Core.clampCount(4), 4);
  assert.equal(Core.clampCount(7), 7);
  assert.equal(Core.clampCount(3), 4);
  assert.equal(Core.clampCount(8), 7);
  assert.equal(Core.clampCount(0), 4);
  assert.equal(Core.clampCount(-12), 4);
  assert.equal(Core.clampCount(200), 7);
  assert.equal(Core.clampCount('5'), 5);
  assert.equal(Core.clampCount('abc'), Core.DEFAULT_COUNT);
  assert.equal(Core.clampCount(NaN), Core.DEFAULT_COUNT);
  assert.equal(Core.clampCount(6.9), 6); // 截断后夹取
});

for (const n of [4, 5, 6, 7]) {
  test(`count=${n} 初始次序恰为 p1..p${n}`, () => {
    assert.deepEqual(Core.initialOrder(n), ['p1', 'p2', 'p3', 'p4', 'p5', 'p6', 'p7'].slice(0, n));
    assert.deepEqual(Core.idsForCount(n), Core.initialOrder(n));
  });
}

test('核心题面动作：count=6 时把页尾 p6 提到最前', () => {
  const order = Core.initialOrder(6);
  const next = Core.moveToFront(order, 'p6');
  assert.deepEqual(next, ['p6', 'p1', 'p2', 'p3', 'p4', 'p5']);
  // 原数组不被修改（纯函数）
  assert.deepEqual(order, ['p1', 'p2', 'p3', 'p4', 'p5', 'p6']);
});

test('count=4 边界：页尾 p4 提到最前，其余相对次序不变', () => {
  assert.deepEqual(Core.moveToFront(Core.initialOrder(4), 'p4'), ['p4', 'p1', 'p2', 'p3']);
});

test('count=7 边界：页尾 p7 提到最前', () => {
  assert.deepEqual(Core.moveToFront(Core.initialOrder(7), 'p7'), ['p7', 'p1', 'p2', 'p3', 'p4', 'p5', 'p6']);
});

test('moveToBack 把任意页移到最后', () => {
  assert.deepEqual(Core.moveToBack(['p1', 'p2', 'p3', 'p4'], 'p2'), ['p1', 'p3', 'p4', 'p2']);
  assert.deepEqual(Core.moveToBack(['p1', 'p2'], 'p1'), ['p2', 'p1']);
});

test('moveBy 逐位移动且在首尾夹取（边界空操作）', () => {
  const o = ['p1', 'p2', 'p3', 'p4'];
  assert.deepEqual(Core.moveBy(o, 'p3', -1), ['p1', 'p3', 'p2', 'p4']);
  assert.deepEqual(Core.moveBy(o, 'p2', 1), ['p1', 'p3', 'p2', 'p4']);
  assert.deepEqual(Core.moveBy(o, 'p1', -1), ['p1', 'p2', 'p3', 'p4']); // 首项再前移
  assert.deepEqual(Core.moveBy(o, 'p4', 1), ['p1', 'p2', 'p3', 'p4']);  // 末项再后移
  assert.deepEqual(Core.moveBy(o, 'p1', -99), ['p1', 'p2', 'p3', 'p4']);
  assert.deepEqual(Core.moveBy(o, 'p4', 99), ['p1', 'p2', 'p3', 'p4']);
});

test('moveToIndex 基于移除后的序列插入并夹取', () => {
  const o = ['p1', 'p2', 'p3', 'p4', 'p5'];
  assert.deepEqual(Core.moveToIndex(o, 'p5', 0), ['p5', 'p1', 'p2', 'p3', 'p4']);
  assert.deepEqual(Core.moveToIndex(o, 'p1', 4), ['p2', 'p3', 'p4', 'p5', 'p1']);
  assert.deepEqual(Core.moveToIndex(o, 'p3', 2), ['p1', 'p2', 'p3', 'p4', 'p5']); // 原位
  assert.deepEqual(Core.moveToIndex(o, 'p2', 99), ['p1', 'p3', 'p4', 'p5', 'p2']);
  assert.deepEqual(Core.moveToIndex(o, 'p2', -9), ['p2', 'p1', 'p3', 'p4', 'p5']);
});

test('applyAction 分派四种动作，未知动作返回同序副本', () => {
  const o = ['p1', 'p2', 'p3'];
  assert.deepEqual(Core.applyAction(o, 'p3', 'front'), ['p3', 'p1', 'p2']);
  assert.deepEqual(Core.applyAction(o, 'p1', 'back'), ['p2', 'p3', 'p1']);
  assert.deepEqual(Core.applyAction(o, 'p2', 'prev'), ['p2', 'p1', 'p3']);
  assert.deepEqual(Core.applyAction(o, 'p2', 'next'), ['p1', 'p3', 'p2']);
  assert.deepEqual(Core.applyAction(o, 'p2', 'index', 0), ['p2', 'p1', 'p3']);
  assert.deepEqual(Core.applyAction(o, 'p1', 'nope'), o);
});

test('不存在的 id 被安全忽略，顺序长度不变', () => {
  const o = ['p1', 'p2', 'p3'];
  assert.deepEqual(Core.moveToFront(o, 'p99'), o);
  assert.deepEqual(Core.moveBy(o, 'p99', 1), o);
  assert.deepEqual(Core.moveToIndex(o, 'p99', 0), o);
});

for (const n of [4, 5, 6, 7]) {
  test(`随机反复调整 ${n} 张页 300 步：始终是同一组 id 的排列且操作可逆`, () => {
    const rnd = mulberry32(0x5eed + n * 131);
    const ids = Core.initialOrder(n);
    let order = ids.slice();
    const actions = ['front', 'back', 'prev', 'next', 'index'];

    for (let step = 0; step < 300; step++) {
      const id = ids[Math.floor(rnd() * n)];
      const action = actions[Math.floor(rnd() * actions.length)];
      const extra = Math.floor(rnd() * (n + 2)) - 1;
      order = Core.applyAction(order, id, action, extra);

      assert.ok(Core.isPermutationOf(order, ids), `第 ${step} 步后必须是 ${ids.join(',')} 的排列`);
      assert.equal(order.length, n);
      assert.equal(new Set(order).size, n, '不得出现重复页');
      assert.ok(Core.sameOrder(order, order.slice()));
    }

    // 显式模拟题面序列：反复把“当前页尾”提到最前。
    // 第 k 次把原序列倒数第 k+1 张提到最前；n 次后整组循环回初始次序，
    // n-1 次后得到 [p2,p3,...,pn,p1] 的循环旋转。
    let o = ids.slice();
    for (let k = 0; k < n - 1; k++) {
      const tail = o[o.length - 1];
      o = Core.moveToFront(o, tail);
    }
    assert.deepEqual(o, ids.slice(1).concat(ids[0]), 'n-1 次“页尾提到最前”得到循环旋转');
    o = Core.moveToFront(o, o[o.length - 1]);
    assert.deepEqual(o, ids, '再做一次后循环回初始次序');
    assert.ok(Core.isPermutationOf(o, ids));
  });
}

test('草稿键按 id 隔离：不同子页永不共用键', () => {
  const keys = new Set(Core.PAGE_DEFS.map((p) => Core.draftKey(p.id)));
  assert.equal(keys.size, 7);
  assert.notEqual(Core.draftKey('p1'), Core.draftKey('p2'));
});
