import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as api from '../index.mjs';

test('包入口 index.mjs 导出全部公开 API 且端到端可用', () => {
  for (const name of [
    'SignoffEngine',
    'SignoffError',
    'createSignoffEngine',
    'replaySignoff',
    'restoreSnapshot',
    'evaluateEventLog',
    'judgeConfirmation',
    'computeIssuance',
    'contentDigest',
    'canonicalStringify',
    'buildDependencyGraph',
    'dependencyClosure',
    'DEFAULT_POLICY',
    'SIGN_OFF_FORMAT',
  ]) {
    assert.notEqual(api[name], undefined, `index.mjs 缺少导出 ${name}`);
  }

  const engine = api.createSignoffEngine({
    fields: [
      { id: 'u', label: '上游', value: 'v1', version: 1 },
      { id: 'f', label: '下游', value: 'd1', version: 1 },
    ],
    dependencies: { f: ['u'] },
  });
  engine.recordReview({
    actor: { id: 'p', name: '本人', role: 'self' },
    confirmationId: 'C1',
    viewed: [{ fieldId: 'f', summary: '下游 d1' }],
  });

  // 快照经桶入口恢复，结论一致
  const restored = api.restoreSnapshot(engine.snapshot());
  const decision = restored.evaluate({ fields: ['f'] });
  assert.deepEqual(decision.minimalRereviewFields, []);
  assert.equal(decision.reused[0].reusedConfirmationId, 'C1');

  // evaluateEventLog 便捷入口（不传评估范围 -> 全字段）
  const defs = [
    { id: 'u', value: 'v1', version: 1 },
    { id: 'f', value: 'd1', version: 1 },
  ];
  const deps = { f: ['u'] };
  const events = engine.getEvents();
  const d2 = api.evaluateEventLog(events, { fields: defs, dependencies: deps });
  // u 从未被直接看过 -> 需复核；f 被 C1 精确覆盖
  assert.deepEqual(d2.minimalRereviewFields, ['u']);

  // scope 显式限定评估范围时，只评估 f
  const d3 = api.evaluateEventLog(events, { fields: defs, dependencies: deps, scope: ['f'] });
  assert.deepEqual(d3.minimalRereviewFields, []);
  assert.equal(d3.reused[0].reusedConfirmationId, 'C1');
});

test('桶入口的 SignoffError 带稳定 code', () => {
  assert.throws(
    () =>
      api.createSignoffEngine({
        fields: [{ id: 'a' }],
        dependencies: { a: ['missing'] },
      }),
    (e) => e instanceof api.SignoffError && e.code === 'UNKNOWN_FIELD',
  );
});
