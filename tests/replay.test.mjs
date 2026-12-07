import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  SignoffEngine,
  replaySignoff,
  restoreSnapshot,
  evaluateEventLog,
  SignoffError,
} from '../src/signoff.mjs';
import { FIELDS, DEPENDENCIES, SELF, AGENT, createEngine, runHeadline } from './helpers.mjs';

function assertDecisionEqual(a, b) {
  // 去掉签发后才挂的运行时字段不影响比较；这里比较核心结论
  assert.deepEqual(b.minimalRereviewFields, a.minimalRereviewFields);
  assert.deepEqual(b.scope, a.scope);
  assert.equal(b.summary.requiredCount, a.summary.requiredCount);
  assert.equal(b.summary.coveredCount, a.summary.coveredCount);
  assert.deepEqual(
    b.required.map((r) => ({ fieldId: r.fieldId, codes: r.reasonCodes, root: r.rootCause?.confirmationId ?? null })),
    a.required.map((r) => ({ fieldId: r.fieldId, codes: r.reasonCodes, root: r.rootCause?.confirmationId ?? null })),
  );
  assert.deepEqual(
    b.reused.map((r) => [r.fieldId, r.reusedConfirmationId, r.basis]),
    a.reused.map((r) => [r.fieldId, r.reusedConfirmationId, r.basis]),
  );
}

test('快照导出 -> restoreSnapshot 重放后字段、确认、事件与签发结论完全一致', () => {
  const live = createEngine();
  runHeadline(live, 'external-taint');
  const liveDecision = live.issue({ actor: SELF, fields: ['amount', 'basis'], at: '2026-12-08T09:00:00.000Z' });

  const snapshot = live.snapshot();
  assert.equal(snapshot.format, 'replayable-signoff/1');
  assert.equal(snapshot.events.length, live.getEvents().length);

  const restored = restoreSnapshot(snapshot);
  assert.equal(restored.sequence, live.sequence);
  assert.deepEqual(restored.snapshot().events, snapshot.events, '重放产出的事件日志逐字节级结构一致');

  // 字段版本/值/历史一致
  for (const id of ['basis', 'amount']) {
    assert.deepEqual(restored.getField(id), live.getField(id));
  }
  // 确认一致
  assert.deepEqual(restored.listConfirmations(), live.listConfirmations());

  const restoredDecision = restored.evaluate({ fields: ['amount', 'basis'] });
  assertDecisionEqual(liveDecision, restoredDecision);
  assert.deepEqual(restoredDecision.minimalRereviewFields, ['amount', 'basis']);
  assert.equal(restoredDecision.required[0].rootCause.confirmationId, 'C2');
});

test('独立重放同一事件数组得到确定性结果（两次重放互相对齐）', () => {
  const live = createEngine();
  runHeadline(live, 'draft-undo');
  const events = live.getEvents();
  const opts = { fields: FIELDS, dependencies: DEPENDENCIES };

  const d1 = replaySignoff(events, opts).evaluate({ fields: ['amount'] });
  const d2 = replaySignoff(events, opts).evaluate({ fields: ['amount'] });
  assertDecisionEqual(d1, d2);
  assert.deepEqual(d1.minimalRereviewFields, []);
  assert.equal(d1.reused[0].reusedConfirmationId, 'C1');

  // 便捷入口 evaluateEventLog 全范围评估同样确定（C1 只看过 amount，
  // 因此未被直接看过的 basis/rate/tax 仍在集合中——这是预期的最小集合语义）
  const d3 = evaluateEventLog(events, opts);
  const d4 = evaluateEventLog(events, opts);
  assert.deepEqual(d3.minimalRereviewFields, d4.minimalRereviewFields);
  assert.deepEqual(d3.minimalRereviewFields.sort(), ['basis', 'rate', 'tax']);
});

test('裸事件日志可直接按顺序 ingest 重放，seq 缺失时按顺序编号', () => {
  const engine = new SignoffEngine({ fields: [{ id: 'f1', value: 'a', version: 1 }] });
  const events = [
    { type: 'self.edit', actor: SELF, payload: { fieldId: 'f1', value: 'b' } },
    { type: 'review.confirm', actor: SELF, payload: { viewed: [{ fieldId: 'f1', summary: 'b' }] } },
  ];
  for (const e of events) engine.ingest(e);
  assert.equal(engine.sequence, 2);
  assert.equal(engine.getField('f1').version, 2);
  const decision = engine.evaluate({ fields: ['f1'] });
  assert.deepEqual(decision.minimalRereviewFields, []);
  assert.equal(decision.reused[0].reusedConfirmationId, 'C2'); // seq=2 -> C2
});

test('重放时角色守卫同样生效：伪造的 agent 复核事件不能被重放接受', () => {
  const badEvents = [
    {
      type: 'review.confirm',
      seq: 1,
      id: 'E1',
      at: '2026-12-08T00:00:00Z',
      actor: AGENT,
      payload: { viewed: [{ fieldId: 'amount', summary: '代办冒充复核' }] },
    },
  ];
  assert.throws(
    () => replaySignoff(badEvents, { fields: FIELDS, dependencies: DEPENDENCIES }),
    (e) => e instanceof SignoffError && e.code === 'FORBIDDEN_ROLE',
  );
});

test('快照格式错误被拒绝', () => {
  assert.throws(
    () => restoreSnapshot(null),
    (e) => e instanceof SignoffError && e.code === 'INVALID_SNAPSHOT',
  );
  assert.throws(
    () => restoreSnapshot({ format: 'something-else' }),
    (e) => e.code === 'INVALID_SNAPSHOT',
  );
});

test('完整生命周期（含签发事件）重放后签发记录与决策可查', () => {
  const engine = createEngine();
  runHeadline(engine, 'external-taint');
  const d = engine.issue({ actor: SELF, fields: ['amount'] });
  const snap = engine.snapshot();
  const restored = restoreSnapshot(snap);
  const records = restored.getIssuanceRecords();
  assert.equal(records.length, 1);
  assert.equal(records[0].decision.issuanceEventId ?? d.issuanceEventId, d.issuanceEventId);
  assert.deepEqual(records[0].decision.minimalRereviewFields, ['amount']);
  // 重放引擎再签发一次：序号继续递增，日志不冲突
  const d2 = restored.issue({ actor: SELF, fields: ['amount'] });
  assert.equal(d2.issuanceSeq, engine.sequence + 1);
});

test('事件序号乱序/重复在摄入时被拒绝', () => {
  const engine = createEngine();
  engine.ingest({ type: 'draft.edit', actor: AGENT, seq: 5, payload: { fieldId: 'basis', value: 'x' } });
  assert.throws(
    () => engine.ingest({ type: 'draft.undo', actor: AGENT, seq: 5, payload: { fieldId: 'basis' } }),
    (e) => e instanceof SignoffError && e.code === 'DUPLICATE_SEQ',
  );
  assert.throws(
    () => engine.ingest({ type: 'draft.undo', actor: AGENT, seq: 3, payload: { fieldId: 'basis' } }),
    (e) => e.code === 'EVENT_ORDER',
  );
});
