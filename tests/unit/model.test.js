/**
 * tests/unit/model.test.js
 * 纯逻辑单元测试（node --test）：候选池、move-to-front、确定性脚本、
 * 选区状态、32/45 轮题面参数与边界。
 */

import test from 'node:test';
import assert from 'node:assert/strict';

import {
  POOL_SIZE,
  DEFAULT_SEED,
  businessId,
  createCandidatePool,
  initialOrder,
  moveToFront,
  mulberry32,
  compositionDraft,
  selectionForRound,
  selectionSignature,
  buildReplayScript,
} from '../../src/model.js';

test('候选池：32 个合成候选，业务编号唯一且格式稳定', () => {
  const pool = createCandidatePool();
  assert.equal(pool.length, POOL_SIZE);
  assert.equal(POOL_SIZE, 32);
  const ids = pool.map((c) => c.id);
  assert.equal(new Set(ids).size, 32, '业务编号必须唯一');
  assert.deepEqual(ids[0], 'BIZ-0001');
  assert.deepEqual(ids[31], 'BIZ-0032');
  assert.deepEqual(businessId(1), 'BIZ-0001');
  assert.deepEqual(businessId(42), 'BIZ-0042');
  assert.ok(pool.every((c) => typeof c.label === 'string' && c.label.length > 0));
  assert.equal(new Set(pool.map((c) => c.label)).size, 32, '32 个展示词互不相同');
});

test('moveToFront：把指定业务编号移到队首且保持其余相对顺序，不改写入参', () => {
  const order = ['BIZ-0001', 'BIZ-0002', 'BIZ-0003', 'BIZ-0004'];
  const snapshot = order.slice();
  const next = moveToFront(order, 'BIZ-0003');
  assert.deepEqual(next, ['BIZ-0003', 'BIZ-0001', 'BIZ-0002', 'BIZ-0004']);
  assert.deepEqual(order, snapshot, '原数组不应被修改');
  assert.notEqual(next, order);

  const alreadyHead = moveToFront(order, 'BIZ-0001');
  assert.deepEqual(alreadyHead, order);

  assert.throws(() => moveToFront(order, 'BIZ-9999'), /未知业务编号/);
});

test('mulberry32：同种子序列可复现，不同种子不同', () => {
  const a = mulberry32(123);
  const b = mulberry32(123);
  const c = mulberry32(124);
  const seqA = [a(), a(), a()];
  const seqB = [b(), b(), b()];
  const seqC = [c(), c(), c()];
  assert.deepEqual(seqA, seqB);
  assert.notDeepEqual(seqA, seqC);
  for (const value of seqA) {
    assert.ok(value >= 0 && value < 1);
  }
});

test('compositionDraft：逐轮确定性增长且为合成字符', () => {
  assert.equal(compositionDraft(1), 'a');
  assert.equal(compositionDraft(5), 'abcde');
  assert.equal(compositionDraft(40).length, 40);
  assert.equal(compositionDraft(0), '');
  assert.equal(compositionDraft(45), compositionDraft(45));
});

test('selectionForRound：六类选区循环合法且方向覆盖', () => {
  const directions = new Set();
  const kinds = new Set();
  for (let r = 1; r <= 45; r += 1) {
    const draft = compositionDraft(r);
    const sel = selectionForRound(r, draft.length);
    assert.ok(sel.start >= 0 && sel.start <= sel.end, `r${r} start<=end`);
    assert.ok(sel.end <= draft.length, `r${r} end<=draft.length`);
    assert.ok(['none', 'forward', 'backward'].includes(sel.direction));
    directions.add(sel.direction);
    kinds.add(sel.kind);
    if (sel.direction === 'backward' && sel.start < sel.end) {
      // 反向选择的起止仍是较小/较大索引，方向由 direction 承载
      assert.ok(sel.kind.includes('backward'));
    }
  }
  assert.ok(directions.has('forward'));
  assert.ok(directions.has('backward'));
  assert.ok(directions.has('none'));
  assert.equal(kinds.size, 6);
});

test('32 轮脚本：每轮唯一 mover 真实移到队首，顺序链可独立重放', () => {
  const script = buildReplayScript({ rounds: 32, poolSize: 32, seed: DEFAULT_SEED });
  assert.equal(script.rounds.length, 32);
  assert.deepEqual(script.initialOrder, initialOrder(createCandidatePool(32)));

  let order = script.initialOrder.slice();
  for (const round of script.rounds) {
    // mover 必须是本轮 orderBefore 中存在的编号
    assert.ok(round.orderBefore.includes(round.moverId), `r${round.round} mover 存在`);
    // 主脚本刻意选择非队首项，保证每轮都是真实移动
    assert.notEqual(round.orderBefore[0], round.moverId, `r${round.round} mover 不是当前队首`);
    assert.deepEqual(round.orderBefore, order, `r${round.round} orderBefore 与独立重放一致`);

    order = moveToFront(order, round.moverId);
    assert.deepEqual(order, round.orderAfter, `r${round.round} orderAfter 与 moveToFront 一致`);
    assert.equal(order[0], round.moverId, `r${round.round} mover 位于队首`);
    assert.equal(new Set(order).size, 32, '顺序中业务编号不丢失不重复');

    // 焦点按业务编号逐轮移动（1..32）
    assert.equal(round.focusId, businessId(round.round));
    assert.equal(round.focusBizNo, round.round);

    // 文本与选区自洽
    assert.equal(round.draft, compositionDraft(round.round));
    assert.deepEqual(round.selection, selectionForRound(round.round, round.draft.length));
  }
});

test('45 轮脚本：长度 45，焦点在 32 处回绕到 BIZ-0001..BIZ-0013', () => {
  const script = buildReplayScript({ rounds: 45, poolSize: 32, seed: DEFAULT_SEED });
  assert.equal(script.rounds.length, 45);
  assert.equal(script.rounds[31].focusId, 'BIZ-0032');
  assert.equal(script.rounds[32].focusId, 'BIZ-0001');
  assert.equal(script.rounds[44].focusId, 'BIZ-0013');

  // 45 轮中选区签名多样，且相邻轮次的文本长度严格递增（每次输入）
  const signatures = new Set(script.rounds.map((r) => selectionSignature(r.selection)));
  assert.ok(signatures.size >= 10);
  for (let i = 1; i < script.rounds.length; i += 1) {
    assert.ok(script.rounds[i].draft.length > script.rounds[i - 1].draft.length);
  }
});

test('脚本确定性：同参数两次构建逐轮一致', () => {
  const a = buildReplayScript({ rounds: 45, seed: 20261209 });
  const b = buildReplayScript({ rounds: 45, seed: 20261209 });
  assert.deepEqual(a.rounds.map((r) => [r.moverId, r.orderAfter, r.focusId, r.draft]),
    b.rounds.map((r) => [r.moverId, r.orderAfter, r.focusId, r.draft]));
});

test('边界：单候选池 32 轮，mover 恒为唯一队首，脚本仍合法', () => {
  const script = buildReplayScript({ rounds: 32, poolSize: 1 });
  assert.equal(script.pool.length, 1);
  for (const round of script.rounds) {
    assert.equal(round.moverId, 'BIZ-0001');
    assert.deepEqual(round.orderAfter, ['BIZ-0001']);
    assert.equal(round.focusId, 'BIZ-0001');
    assert.ok(round.selection.end <= round.draft.length);
  }
});

test('参数校验：非法 rounds/poolSize 抛错', () => {
  assert.throws(() => buildReplayScript({ rounds: 0 }));
  assert.throws(() => buildReplayScript({ rounds: -3 }));
  assert.throws(() => buildReplayScript({ poolSize: 0 }));
  assert.throws(() => buildReplayScript({ poolSize: 1.5 }));
});
