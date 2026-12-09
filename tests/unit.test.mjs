/*
 * unit.test.mjs —— 协议层单元测试（node --test，无 DOM、无第三方依赖）
 */

import test from 'node:test';
import assert from 'node:assert/strict';

import { createEditorCore } from '../assets/editor-core.mjs';
import { createSideCore } from '../assets/side-core.mjs';
import { normalizeMarker, planCommit, commitRound } from '../assets/core.mjs';
import { createSharedStorage, storageEvent } from './memory-storage.mjs';

function setup() {
  const shared = createSharedStorage();
  const mainWin = shared.makeWindow('main');
  const sideWin = shared.makeWindow('side');
  const side = createSideCore({ storage: sideWin.storage });
  sideWin.addEventListener('storage', (event) => side.handleEvent(event));
  const core = createEditorCore({
    storage: mainWin.storage,
    clock: () => 1_700_000_000_000,
    txIdFactory: (() => {
      let n = 0;
      return () => `tx-${++n}`;
    })(),
  });
  return { shared, mainWin, sideWin, side, core };
}

test('normalizeMarker：空串/纯空白视为缺席，保留内部内容与换行', () => {
  assert.equal(normalizeMarker(''), null);
  assert.equal(normalizeMarker('   \n\t '), null);
  assert.equal(normalizeMarker(null), null);
  assert.equal(normalizeMarker(undefined), null);
  assert.equal(normalizeMarker('  批注  '), '批注');
  assert.equal(normalizeMarker('第一行\r\n第二行'), '第一行\n第二行');
});

test('planCommit：只返回与已确认值不同的标记', () => {
  assert.deepEqual(planCommit({ a: 'x', b: 'y' }, { a: 'x', b: 'y' }), []);
  assert.deepEqual(planCommit({ a: 'x', b: null }, { a: 'x', b: 'z' }), [
    { key: 'proof:marker:B', value: 'z' },
  ]);
  assert.deepEqual(planCommit({ a: 'x', b: 'y' }, { a: 'x', b: null }), [
    { key: 'proof:marker:B', value: null },
  ]);
});

test('commitRound：值写入在前，确认结束标记最后', () => {
  const shared = createSharedStorage();
  const win = shared.makeWindow('w');
  const writes = [];
  const proxied = {
    getItem: win.storage.getItem,
    setItem(k, v) {
      writes.push(['set', k]);
      win.storage.setItem(k, v);
    },
    removeItem(k) {
      writes.push(['remove', k]);
      win.storage.removeItem(k);
    },
  };

  commitRound({
    storage: proxied,
    committed: { a: null, b: null },
    next: { a: 'A1', b: null },
    round: 1,
    clock: () => 42,
    txId: 't1',
  });

  assert.deepEqual(writes, [
    ['set', 'proof:marker:A'],
    ['set', 'proof:confirm'],
  ]);
  const raw = JSON.parse(win.storage.getItem('proof:confirm'));
  assert.equal(raw.kind, 'round-confirmed');
  assert.equal(raw.round, 1);
  assert.deepEqual(raw.changed, ['proof:marker:A']);
});

test('题面三轮场景：每轮最终值正确，值变更事件总计 ≤ 6，编辑不产生事件', () => {
  const { side, core } = setup();

  // 反向验证：所有事件都只经内存存储派发，编辑期不发生任何写入即可断言“零事件”。  // ---- 第 1 轮：A、B 交错改二十多次，最后一次确认 ----
  const interleaved = [
    ['a', '批注一'], ['b', '批注乙'], ['a', '批注一二'], ['b', '批注乙二'],
    ['a', '批注一三'], ['b', '批注乙三'], ['a', '批注一四'], ['b', '批注乙四'],
    ['a', '批注一五'], ['b', '批注乙五'], ['a', '批注一六'], ['b', '批注乙六'],
    ['a', '批注一七'], ['b', '批注乙七'], ['a', '批注一八'], ['b', '批注乙八'],
    ['a', '批注一九'], ['b', '批注乙九'], ['a', ''], ['b', '批注乙十'],
    ['a', '批注二十'], ['b', '批注乙十一'], ['a', '批注二十一'], ['b', '批注乙十二'],
    ['a', '批注二十二'], ['b', '批注乙十三'],
  ];
  for (const [field, text] of interleaved) core.setDraft(field, text);
  assert.equal(side.snapshot().totalValueEvents, 0, '编辑期间副页不应收到值事件');
  assert.equal(side.snapshot().rounds.length, 0, '编辑期间副页不应归档任何轮次');

  const r1 = core.confirm();
  assert.equal(r1.valueWrites, 2, '第 1 轮应只写 A、B 两个标记');
  assert.equal(r1.markerWrites, 1, '确认结束标记单独写一次');
  const first = side.snapshot();
  assert.equal(first.rounds.length, 1);
  assert.deepEqual(first.rounds[0].final, { a: '批注二十二', b: '批注乙十三' });

  // ---- 第 2 轮：撤掉 B（A 保持不变）----
  core.setDraft('b', '');
  core.setDraft('b', '   '); // 边界：纯空白也算缺席
  const r2 = core.confirm();
  assert.equal(r2.valueWrites, 1, '第 2 轮只应写 B 一个标记');
  assert.equal(r2.ops[0].key, 'proof:marker:B');
  assert.equal(r2.ops[0].value, null);
  const second = side.snapshot();
  assert.equal(second.rounds.length, 2);
  assert.deepEqual(second.rounds[1].final, { a: '批注二十二', b: null }, '第 2 轮 B 必须缺席');

  // ---- 第 3 轮：从空状态重新录入两项 ----
  core.clearDraft();
  assert.equal(side.snapshot().totalValueEvents, second.totalValueEvents, '清空草稿同样不产生存储事件');
  core.setDraft('a', '复核A');
  core.setDraft('b', '复核B');
  const r3 = core.confirm();
  assert.equal(r3.valueWrites, 2, '第 3 轮 A、B 都从缺席变为有值');
  const third = side.snapshot();
  assert.equal(third.rounds.length, 3);
  assert.deepEqual(third.rounds[2].final, { a: '复核A', b: '复核B' });
  assert.equal(third.rounds[2].round, 3);

  // ---- 总计：实际更改事件 ≤ 6；确认结束标记不计入 ----
  const totalValue = r1.valueWrites + r2.valueWrites + r3.valueWrites;
  assert.equal(totalValue, 5);
  assert.ok(totalValue <= 6);
  assert.equal(third.totalValueEvents, 5, '副页实际收到的值事件数应与写入数一致');
  assert.equal(third.totalConfirmEvents, 3, '确认结束标记 3 个，单独计数');
  assert.equal(r1.markerWrites + r2.markerWrites + r3.markerWrites, 3);

  // 每轮归档的“本轮值事件”计数
  assert.equal(third.rounds[0].valueEvents, 2);
  assert.equal(third.rounds[1].valueEvents, 1);
  assert.equal(third.rounds[2].valueEvents, 2);
});

test('确认无变化时：零值写入，只写确认结束标记，副页仍归档正确最终值', () => {
  const { side, core } = setup();
  core.setDraft('a', 'A1');
  core.setDraft('b', 'B1');
  core.confirm();
  const before = side.snapshot();

  const r2 = core.confirm(); // 什么都没改，直接再确认
  assert.equal(r2.valueWrites, 0);
  assert.equal(r2.markerWrites, 1);
  const after = side.snapshot();
  assert.equal(after.rounds.length, 2);
  assert.deepEqual(after.rounds[1].final, { a: 'A1', b: 'B1' });
  assert.equal(after.totalValueEvents, before.totalValueEvents, '无变化确认不产生值事件');
  assert.equal(after.rounds[1].valueEvents, 0);
});

test('边界：同一值重复确认、首轮即缺席、单侧切换都不产生多余事件', () => {
  const { side, core } = setup();

  // 首轮就两项都缺席：零值事件，只有确认标记
  const r1 = core.confirm();
  assert.equal(r1.valueWrites, 0);
  assert.deepEqual(side.snapshot().rounds[0].final, { a: null, b: null });

  // 只设 A
  core.setDraft('a', '仅A');
  const r2 = core.confirm();
  assert.equal(r2.valueWrites, 1);
  assert.deepEqual(side.snapshot().rounds[1].final, { a: '仅A', b: null });

  // 只撤 A
  core.setDraft('a', '');
  const r3 = core.confirm();
  assert.equal(r3.valueWrites, 1);
  assert.deepEqual(side.snapshot().rounds[2].final, { a: null, b: null });

  assert.equal(side.snapshot().totalValueEvents, 2);
  assert.equal(side.snapshot().totalConfirmEvents, 3);
});

test('并发场景：另一窗口已更新存储后再确认，差异基于存储现值', () => {
  const shared = createSharedStorage();
  const win1 = shared.makeWindow('w1');
  const win2 = shared.makeWindow('w2');
  const core1 = createEditorCore({ storage: win1.storage });

  // 模拟“主校样页另一个标签”已经写入 A
  win2.storage.setItem('proof:marker:A', '别的标签写的A');
  core1.setDraft('a', '本标签A');
  const r = core1.confirm();

  // A 与被占用的现值不同 → 写一次；B 缺席到缺席 → 零写入。
  assert.equal(r.valueWrites, 1);
  assert.deepEqual(r.ops, [{ key: 'proof:marker:A', value: '本标签A' }]);
  assert.equal(win1.storage.getItem('proof:marker:B'), null);
});

test('副页晚启动：确认结束后才打开，只会同步当前值，不会伪造轮次', () => {
  const shared = createSharedStorage();
  const mainWin = shared.makeWindow('main');
  const core = createEditorCore({ storage: mainWin.storage });

  core.setDraft('a', 'A1');
  core.setDraft('b', 'B1');
  core.confirm();

  // 副页此刻才创建
  const sideWin = shared.makeWindow('side');
  const side = createSideCore({ storage: sideWin.storage });
  const snap = side.snapshot();
  assert.equal(snap.rounds.length, 0, '晚启动不应归档历史轮次');
  assert.deepEqual(snap.live, { a: 'A1', b: 'B1' }, '但应同步当前存储值');

  // 之后的一轮正常归档
  sideWin.addEventListener('storage', (e) => side.handleEvent(e));
  core.setDraft('b', '');
  core.confirm();
  const after = side.snapshot();
  assert.equal(after.rounds.length, 1);
  assert.deepEqual(after.rounds[0].final, { a: 'A1', b: null });
});

test('classifyStorageEvent：clear() 与未知键不被误计', async () => {
  const { classifyStorageEvent } = await import('../assets/core.mjs');
  assert.equal(classifyStorageEvent(storageEvent('proof:marker:A', null, 'x')), 'value');
  assert.equal(classifyStorageEvent(storageEvent('proof:marker:B', 'x', null)), 'value');
  assert.equal(classifyStorageEvent(storageEvent('proof:confirm', null, '{}')), 'confirm');
  assert.equal(classifyStorageEvent(storageEvent(null, null, null)), 'reset');
  assert.equal(classifyStorageEvent(storageEvent('unrelated', null, 'x')), 'other');
});
