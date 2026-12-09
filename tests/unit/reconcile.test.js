/**
 * tests/unit/reconcile.test.js
 * 最小 keyed 重排算法的单元测试：这是“每轮最多一个行节点插入”的算法核心。
 */

import test from 'node:test';
import assert from 'node:assert/strict';

import { planMinimalReorder, sameOrder } from '../../src/reconcile.js';
import { moveToFront } from '../../src/model.js';

test('顺序一致时计划为 0 移动', () => {
  const order = ['A', 'B', 'C', 'D'];
  const plan = planMinimalReorder(order, order.slice());
  assert.equal(plan.moves.length, 0);
  assert.ok(sameOrder(plan.next, order));
});

test('单次 move-to-front（题面主场景）恰好 1 次移动且结果正确', () => {
  const current = ['BIZ-0001', 'BIZ-0002', 'BIZ-0003', 'BIZ-0004', 'BIZ-0005'];
  const desired = moveToFront(current, 'BIZ-0004'); // -> [4,1,2,3,5]
  const plan = planMinimalReorder(current, desired);
  assert.equal(plan.moves.length, 1);
  assert.equal(plan.moves[0].id, 'BIZ-0004');
  assert.deepEqual(plan.next, desired);
});

test('mover 已在队首时 0 移动', () => {
  const current = ['A', 'B', 'C'];
  const plan = planMinimalReorder(current, moveToFront(current, 'A'));
  assert.equal(plan.moves.length, 0);
  assert.deepEqual(plan.next, current);
});

test('逆序需要 n-1 次移动（算法正确且移动数有界）', () => {
  const current = ['A', 'B', 'C', 'D'];
  const desired = ['D', 'C', 'B', 'A'];
  const plan = planMinimalReorder(current, desired);
  assert.deepEqual(plan.next, desired);
  assert.equal(plan.moves.length, 3);
  for (const move of plan.moves) {
    assert.ok(move.movedFrom > move.index, '每次移动都是把靠后的节点前移到修复位置');
  }
});

test('随机排列属性测试：执行计划模拟后必然得到目标顺序', () => {
  const ids = Array.from({ length: 24 }, (_, i) => `BIZ-${String(i + 1).padStart(4, '0')}`);
  // 确定性伪随机洗牌
  let seed = 42;
  const rand = () => {
    seed = (seed * 1664525 + 1013904223) >>> 0;
    return seed / 4294967296;
  };
  for (let trial = 0; trial < 200; trial += 1) {
    const current = ids.slice();
    const desired = ids.slice();
    for (let i = desired.length - 1; i > 0; i -= 1) {
      const j = Math.floor(rand() * (i + 1));
      [desired[i], desired[j]] = [desired[j], desired[i]];
    }
    const plan = planMinimalReorder(current, desired);
    assert.deepEqual(plan.next, desired, `trial ${trial} 计划结果应为目标顺序`);
    // 每个节点至多被移动一次（计划中 id 不重复）
    const movedIds = plan.moves.map((m) => m.id);
    assert.equal(new Set(movedIds).size, movedIds.length, `trial ${trial} 节点不应被重复移动`);
  }
});

test('与题面脚本联动：32 轮每轮 move-to-front 的计划移动数 ≤ 1', async () => {
  const { buildReplayScript } = await import('../../src/model.js');
  const script = buildReplayScript({ rounds: 32, poolSize: 32 });
  let current = script.initialOrder.slice();
  for (const round of script.rounds) {
    const plan = planMinimalReorder(current, round.orderAfter);
    assert.ok(plan.moves.length <= 1, `r${round.round} 移动数 ${plan.moves.length} <= 1`);
    assert.deepEqual(plan.next, round.orderAfter);
    current = round.orderAfter.slice();
  }
});

test('长度不一致或未知编号时显式抛错', () => {
  assert.throws(() => planMinimalReorder(['A', 'B'], ['A']), /长度不一致/);
  assert.throws(() => planMinimalReorder(['A', 'B'], ['A', 'X']), /不存在/);
});
