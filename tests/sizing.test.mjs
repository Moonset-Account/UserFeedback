import test from 'node:test';
import assert from 'node:assert/strict';
import { computeLayout, selectTier, isConsistentReceipt, TIER_THRESHOLD } from '../public/shared/sizing.js';
import { ReceiptLedger } from '../public/shared/receipt-ledger.js';
import { PanelEngine } from '../public/shared/panel-engine.js';

const receiptFor = (engine, w, h, seqBase = 100) => {
  const e = engine ?? new PanelEngine({ seqStart: seqBase });
  e.pushFrame(w, h);
  return e.flushFrame(0);
};

test('200px 分界：199 紧凑 / 200 宽版', () => {
  assert.equal(selectTier(199), 'compact');
  assert.equal(selectTier(200), 'wide');
  assert.equal(TIER_THRESHOLD, 200);
});

test('题面样例：216×60 宽版，内边距 16，内容 184×28', () => {
  const l = computeLayout(216, 60);
  assert.deepEqual(
    { tier: l.tier, padding: l.padding, contentW: l.contentW, contentH: l.contentH },
    { tier: 'wide', padding: 16, contentW: 184, contentH: 28 },
  );
  assert.ok(isConsistentReceipt({ outerW: 216, outerH: 60, tier: 'wide', padding: 16, contentW: 184, contentH: 28 }));
});

test('高度改为 70 后仍宽版，内容 184×38', () => {
  const l = computeLayout(216, 70);
  assert.deepEqual(
    { tier: l.tier, padding: l.padding, contentW: l.contentW, contentH: l.contentH },
    { tier: 'wide', padding: 16, contentW: 184, contentH: 38 },
  );
});

test('192×60 紧凑，内边距 8，内容 176×44', () => {
  const l = computeLayout(192, 60);
  assert.deepEqual(
    { tier: l.tier, padding: l.padding, contentW: l.contentW, contentH: l.contentH },
    { tier: 'compact', padding: 8, contentW: 176, contentH: 44 },
  );
});

test('内容宽不能用于选版：216 外框无论内边距取哪档都必须一直宽版', () => {
  // 若错误地用内容宽选版：216 外框紧凑内边距 → 内容 200 → 选宽版；
  // 宽版内边距 → 内容 184 → 又选紧凑，于是同一外框在两档之间交替。
  const byContentCompact = selectTier(216 - 8 * 2); // 200 → wide
  const byContentWide = selectTier(216 - 16 * 2); // 184 → compact
  assert.equal(byContentCompact, 'wide');
  assert.equal(byContentWide, 'compact');
  assert.notEqual(byContentCompact, byContentWide, '内容宽选版会自相矛盾（这正是旧缺陷根因）');
  for (const frame of [200, 216, 232, 260]) {
    assert.equal(computeLayout(frame, 60).tier, 'wide', `外框 ${frame} 必须稳定为宽版`);
    assert.equal(computeLayout(frame - 1, 60).tier, selectTier(frame - 1));
  }
  // 外框小于 200 时，任何内边距下的内容宽都更小，也不会误选宽版。
  for (const frame of [0, 8, 80, 192, 199]) {
    assert.equal(computeLayout(frame, 60).tier, 'compact', `外框 ${frame} 必须为紧凑版`);
  }
});

test('边界：负值/非有限值被钳制为零，不放宽阈值', () => {
  const l = computeLayout(-5, NaN);
  assert.deepEqual([l.outerW, l.outerH, l.contentW, l.contentH], [0, 0, 0, 0]);
  assert.equal(l.tier, 'compact');
  assert.equal(computeLayout(8, 8).contentW, 0);
  assert.equal(computeLayout(200, 0).contentW, 168);
  assert.equal(computeLayout(200, 0).contentH, 0);
});

test('小数外框取整后再判定与计算', () => {
  assert.equal(selectTier(199.6), 'wide');
  assert.equal(selectTier(199.4), 'compact');
  assert.equal(computeLayout(216.4, 60.4).contentW, 184);
});

test('回执自洽校验拒绝被篡改的尺寸', () => {
  assert.equal(isConsistentReceipt({ outerW: 216, outerH: 60, tier: 'compact', padding: 8, contentW: 200, contentH: 44 }), false);
  assert.equal(isConsistentReceipt({ outerW: 216, outerH: 60, tier: 'wide', padding: 16, contentW: 184, contentH: 30 }), false);
  assert.equal(isConsistentReceipt(null), false);
});

test('一帧内 192→216 只按最终外框出一份宽版回执', () => {
  const engine = new PanelEngine();
  engine.pushFrame(192, 60);
  engine.pushFrame(216, 60);
  const receipt = engine.flushFrame(16);
  assert.equal(receipt.tier, 'wide');
  assert.deepEqual([receipt.outerW, receipt.outerH, receipt.contentW, receipt.contentH], [216, 60, 184, 28]);
  assert.equal(engine.emittedCount, 1);
  assert.equal(engine.drainOutbox().length, 1);
});

test('同一稳定外框重复推送不再产生回执', () => {
  const engine = new PanelEngine();
  engine.pushFrame(216, 60);
  assert.ok(engine.flushFrame(16));
  engine.pushFrame(216, 60);
  assert.equal(engine.flushFrame(32), null);
  engine.pushFrame(216, 60);
  engine.pushFrame(216, 60);
  assert.equal(engine.flushFrame(48), null);
  assert.equal(engine.emittedCount, 1);
});

test('仅高度变化会产生一份新回执', () => {
  const engine = new PanelEngine();
  engine.pushFrame(216, 60);
  const first = engine.flushFrame(16);
  engine.pushFrame(216, 70);
  const second = engine.flushFrame(32);
  assert.ok(second);
  assert.equal(second.contentH, 38);
  assert.equal(second.contentW, 184);
  assert.equal(second.seq, first.seq + 1);
  assert.equal(engine.emittedCount, 2);
});

test('同一帧内高度连续变化也只产出最终一份', () => {
  const engine = new PanelEngine();
  engine.pushFrame(216, 60);
  engine.pushFrame(216, 70);
  engine.pushFrame(216, 74);
  const receipt = engine.flushFrame(16);
  assert.equal(receipt.contentH, 42);
  assert.equal(engine.emittedCount, 1);
});

test('账本接受最终外框的一份回执', () => {
  const ledger = new ReceiptLedger();
  const receipt = receiptFor(null, 216, 60);
  const result = ledger.receive(receipt, { w: 216, h: 60 }, 16);
  assert.equal(result.status, 'applied');
  assert.equal(ledger.appliedCount, 1);
  assert.equal(result.layout.contentW, 184);
});

test('账本丢弃旧帧（192 宽）迟到回执', () => {
  const ledger = new ReceiptLedger();
  const old = receiptFor(null, 192, 60, 1);
  assert.equal(ledger.receive(old, { w: 216, h: 60 }, 16).reason, 'stale-frame');
  assert.equal(ledger.appliedCount, 0);
});

test('账本丢弃版别不自洽的旧模板回执（紧凑 216）', () => {
  const ledger = new ReceiptLedger();
  const bogus = {
    type: 'panel-receipt',
    seq: 5,
    outerW: 216,
    outerH: 60,
    tier: 'compact',
    padding: 8,
    contentW: 200,
    contentH: 44,
  };
  // 若只按外框判断而放过，宿主会显示紧凑版，与外框宽冲突。
  assert.equal(ledger.receive(bogus, { w: 216, h: 60 }, 16).reason, 'inconsistent');
});

test('同一稳定外框重复回执再来的第二份被去重', () => {
  const ledger = new ReceiptLedger();
  const a = receiptFor(null, 216, 60, 10);
  const b = { ...a, seq: 11 };
  assert.equal(ledger.receive(a, { w: 216, h: 60 }, 16).status, 'applied');
  const second = ledger.receive(b, { w: 216, h: 60 }, 32);
  assert.equal(second.reason, 'duplicate');
  assert.equal(ledger.appliedCount, 1);
});

test('高度单独变化时账本接受新回执', () => {
  const ledger = new ReceiptLedger();
  const a = receiptFor(null, 216, 60, 10);
  const b = receiptFor(null, 216, 70, 11);
  assert.equal(ledger.receive(a, { w: 216, h: 60 }, 16).status, 'applied');
  assert.equal(ledger.receive(b, { w: 216, h: 70 }, 32).status, 'applied');
  assert.equal(ledger.appliedCount, 2);
});

test('迟到且序号更小的回执被拒绝', () => {
  const ledger = new ReceiptLedger();
  const a = receiptFor(null, 216, 60, 20);
  const late = receiptFor(null, 216, 70, 19);
  assert.equal(ledger.receive(a, { w: 216, h: 60 }, 16).status, 'applied');
  assert.equal(ledger.receive(late, { w: 216, h: 70 }, 32).reason, 'stale-seq');
});

test('外框回到旧尺寸时，旧外框的迟到回执仍被序号拒绝', () => {
  const ledger = new ReceiptLedger();
  const narrow = receiptFor(null, 192, 60, 30);
  const wide = receiptFor(null, 216, 60, 31);
  const back = receiptFor(null, 192, 60, 32);
  assert.equal(ledger.receive(narrow, { w: 192, h: 60 }, 16).status, 'applied');
  assert.equal(ledger.receive(wide, { w: 216, h: 60 }, 32).status, 'applied');
  assert.equal(ledger.receive(back, { w: 192, h: 60 }, 48).status, 'applied');
  // 但旧帧 192 的「迟到且序号 30」的副本不能再应用一次。
  assert.equal(ledger.receive({ ...narrow, seq: 30 }, { w: 192, h: 60 }, 64).reason, 'duplicate');
});

test('畸形回执不会污染账本状态', () => {
  const ledger = new ReceiptLedger();
  for (const bad of [null, {}, { type: 'panel-receipt' }, { type: 'panel-receipt', seq: 0 }]) {
    assert.equal(ledger.receive(bad, { w: 216, h: 60 }, 0).reason, 'malformed');
  }
  const ok = receiptFor(null, 216, 60, 1);
  assert.equal(ledger.receive(ok, { w: 216, h: 60 }, 16).status, 'applied');
  assert.equal(ledger.receivedCount, 5);
});
