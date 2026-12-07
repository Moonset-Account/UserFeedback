import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createEngine, SELF, AGENT } from './helpers.mjs';

test('从未被本人直接看过的字段进入最小复核集合，原因是 noConfirmation', () => {
  const engine = createEngine();
  // 只复核过 amount；basis/rate/tax 从未被直接看过
  engine.recordReview({ actor: SELF, confirmationId: 'C1', viewed: [{ fieldId: 'amount', summary: '100' }] });
  const decision = engine.issue({ actor: SELF });
  assert.deepEqual(decision.minimalRereviewFields.sort(), ['basis', 'rate', 'tax']);
  const tax = decision.required.find((r) => r.fieldId === 'tax');
  assert.equal(tax.noConfirmation, true);
  assert.equal(tax.reasonCodes.includes('no-confirmation') === false, true); // 无判定原因码
  assert.equal(tax.primaryJudgment, null);
});

test('最近的可复用确认胜出：新版本复核覆盖后旧漂移不再要求复核', () => {
  const engine = createEngine();
  // C1 看过 amount@v1/basis@v1
  engine.recordReview({ actor: SELF, confirmationId: 'C1', viewed: [{ fieldId: 'amount', summary: '100' }] });
  // 代办改 basis
  engine.applyAgentFill({ actor: AGENT, fieldId: 'basis', value: '2000' });
  // 本人重新查看 amount 的最新内容并复核 C2（快照 amount@v1 + basis@v2）
  engine.recordReview({ actor: SELF, confirmationId: 'C2', viewed: [{ fieldId: 'amount', summary: '金额随基数变为 200' }] });
  const decision = engine.evaluate({ fields: ['amount'] });
  assert.deepEqual(decision.minimalRereviewFields, []);
  const reused = decision.reused[0];
  assert.equal(reused.reusedConfirmationId, 'C2');
  assert.equal(reused.basis, 'exact-version');
  // 候选列表保留 C1 的失效判定，便于审计
  const amountExplain = engine.explainField('amount');
  assert.equal(amountExplain.candidates.length, 2);
  const c1Judgment = amountExplain.candidates.find((x) => x.confirmation.id === 'C1').judgment;
  assert.equal(c1Judgment.reusable, false);
  assert.equal(c1Judgment.reason, 'dependency-content-changed');
});

test('依赖级联：tax 间接依赖 basis，basis 漂移会使 tax 的确认失效并沿闭包归因', () => {
  const engine = createEngine();
  // 本人只看过 tax（其闭包 = amount, basis, rate）
  engine.recordReview({
    actor: SELF,
    confirmationId: 'C1',
    viewed: [{ fieldId: 'tax', summary: '税额 10' }],
  });
  // 直接上游 amount 不变；更上游 basis 被改写并经外部确认穿过
  engine.applyAgentFill({ actor: AGENT, fieldId: 'basis', value: '3000' });
  engine.recordReview({
    actor: SELF,
    confirmationId: 'C2',
    external: true,
    externalRef: 'EXT-CASCADE',
    viewed: [{ fieldId: 'basis', summary: '基数 3000' }],
  });
  engine.applyAgentFill({ actor: AGENT, fieldId: 'basis', value: '1000' });
  const decision = engine.evaluate({ fields: ['tax'] });
  assert.deepEqual(decision.minimalRereviewFields, ['tax']);
  const entry = decision.required[0];
  assert.equal(entry.primaryJudgment.reason, 'intervening-external-confirmation');
  assert.equal(entry.rootCause.confirmationId, 'C2');
  // nodeChecks 覆盖整条闭包
  const basisCheck = entry.reasons[0].nodeChecks.find((n) => n.fieldId === 'basis');
  assert.ok(basisCheck && basisCheck.versionMatch === false);
  assert.equal(entry.reasons[0].causes[0].viaFieldId, 'basis');
});

test('最小集合不做依赖方向扩张：复核上游不会替下游字段背书', () => {
  const engine = createEngine();
  // 只对上游 basis 做了复核（外部或内部），amount 从未被直接看过
  engine.recordReview({ actor: SELF, confirmationId: 'C1', viewed: [{ fieldId: 'basis', summary: '基数 1000' }] });
  const decision = engine.evaluate({ fields: ['amount', 'basis'] });
  // basis 已覆盖；amount 仍需本人复核（依赖快照随附不等于看过下游）
  assert.deepEqual(decision.minimalRereviewFields, ['amount']);
  const reusedIds = decision.reused.map((r) => r.fieldId);
  assert.deepEqual(reusedIds, ['basis']);
});

test('显式签发范围只评估指定字段，且未知范围字段报错', () => {
  const engine = createEngine();
  engine.recordReview({ actor: SELF, viewed: [{ fieldId: 'amount', summary: '100' }] });
  const decision = engine.issue({ actor: SELF, fields: ['amount'] });
  assert.deepEqual(decision.scope, ['amount']);
  assert.deepEqual(decision.minimalRereviewFields, []);
  assert.throws(() => engine.evaluate({ fields: ['ghost'] }), /未知字段/);
});

test('同一个终端上本人操作与代办代填交错后，签发归因记录真实操作人', () => {
  const engine = createEngine();
  // 本人先直接操作 rate（本人操作事件）
  engine.applySelfEdit({ actor: SELF, fieldId: 'rate', value: '0.20' });
  // 代办代填 basis
  engine.applyAgentFill({ actor: AGENT, fieldId: 'basis', value: '5000' });
  // 本人复核 tax（闭包含 rate@v2 与 basis@v2）
  engine.recordReview({ actor: SELF, confirmationId: 'C1', viewed: [{ fieldId: 'tax', summary: '税额复核' }] });
  // 之后代办又改 basis
  engine.applyAgentFill({ actor: AGENT, fieldId: 'basis', value: '5000' }); // 同值新版本
  const decision = engine.evaluate({ fields: ['tax'] });
  const entry = decision.required[0];
  // basis 版本漂移（值相同，严格策略）
  assert.equal(entry.primaryJudgment.reason, 'version-drift');
  const trigger = entry.driftTriggers.find((t) => t.fieldId === 'basis');
  assert.equal(trigger.actor.role, 'agent');
  assert.equal(trigger.actor.name, '王代办');
  // rate 未再变化，不产生漂移节点
  assert.ok(!entry.driftTriggers.some((t) => t.fieldId === 'rate'));
});

test('签发决策包含可直接消费的汇总计数', () => {
  const engine = createEngine();
  engine.recordReview({ actor: SELF, viewed: [{ fieldId: 'amount', summary: '100' }] });
  const d = engine.evaluate();
  assert.equal(d.summary.scopeCount, 4);
  assert.equal(d.summary.coveredCount, 1);
  assert.equal(d.summary.requiredCount, 3);
  assert.equal(d.summary.requiredCount + d.summary.coveredCount, d.summary.scopeCount);
});
