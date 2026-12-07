import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createEngine, runHeadline, requiredEntry, reusedEntry, SELF, AGENT } from './helpers.mjs';
import { judgeConfirmation } from '../src/signoff.mjs';

// ---------------------------------------------------------------------------
// 题面主场景 1：改写上游 -> 其间发生具有外部效力的确认 -> 改回原值
// 旧确认 C1 不可复用，签发最小集合包含 amount，并归因到“谁的哪次确认”。
// ---------------------------------------------------------------------------

test('主场景：外部效力确认穿过改写区间后，旧确认 C1 被判 external-chain-taint 且不可复用', () => {
  const engine = createEngine();
  const ids = runHeadline(engine, 'external-taint');

  // 血缘事实：basis 经历 v1(1000) -> v2(2000) -> v3(1000，值同 v1、版本不同)
  const basis = engine.getField('basis');
  assert.deepEqual(basis.history.map((h) => [h.version, h.value]), [
    [1, '1000'],
    [2, '2000'],
    [3, '1000'],
  ]);
  assert.equal(basis.version, 3);
  assert.equal(basis.digest, basis.history[0].digest, '改回后值摘要应与 v1 相同');

  const c1 = engine.getConfirmation(ids.c1Id);
  const c2 = engine.getConfirmation(ids.c2Id);
  assert.equal(c2.external, true);
  assert.equal(c2.externalRef, 'EXT-CONF-20261208-001');
  assert.equal(c2.confirmer.id, SELF.id);

  // 直接判定 C1 对 amount 的复用结论
  const judgment = judgeConfirmation(c1, 'amount', engine.state, engine.state.policy);
  assert.equal(judgment.reusable, false);
  assert.equal(judgment.reason, 'intervening-external-confirmation');
  assert.equal(judgment.causes.length, 1);
  const cause = judgment.causes[0];
  assert.equal(cause.confirmationId, 'C2');
  assert.equal(cause.eventId, ids.c2EventId);
  assert.equal(cause.person.id, SELF.id);
  assert.equal(cause.person.name, SELF.name);
  assert.equal(cause.externalRef, 'EXT-CONF-20261208-001');
  assert.deepEqual(cause.viaFieldId, 'basis');
  // 区间定位：C2(seq=3) 严格位于改写事件(seq=2)与改回事件(seq=4)之间
  const trigger = judgment.driftTriggers[0];
  assert.equal(trigger.fieldId, 'basis');
  assert.equal(trigger.roundTripInterval.departSeq, 2);
  assert.equal(trigger.roundTripInterval.restoreSeq, 4);

  // 签发（范围仅 amount，即本次签认页面实际要签发的最小业务字段）
  const decision = engine.issue({ actor: SELF, fields: ['amount'], at: '2026-12-08T08:10:00.000Z' });
  assert.deepEqual(decision.minimalRereviewFields, ['amount']);
  const entry = requiredEntry(decision, 'amount');
  assert.ok(entry, 'amount 必须出现在仍需本人复核集合中');
  assert.equal(entry.noConfirmation, false);
  assert.deepEqual(entry.reasonCodes, ['intervening-external-confirmation']);

  // 归因入口：rootCause 即题面要求的“哪个人、哪次确认”
  assert.equal(entry.rootCause.confirmationId, 'C2');
  assert.equal(entry.rootCause.person.name, '林自清');
  assert.equal(entry.rootCause.person.id, 'P-SELF-01');
  assert.match(entry.reasons[0].message, /林自清\(P-SELF-01\) 的确认 C2/);

  // 签发事件已入日志且携带决策，可重放
  assert.equal(decision.issuanceSeq, engine.sequence);
  const issuanceEvents = engine.getEvents().filter((e) => e.type === 'issuance');
  assert.equal(issuanceEvents.length, 1);
  assert.equal(issuanceEvents[0].payload.decision.minimalRereviewFields[0], 'amount');
});

test('主场景（全字段范围）：amount 与 basis 进入最小集合且归因清晰；从未被看过的 rate/tax 同样在集合中', () => {
  const engine = createEngine();
  runHeadline(engine, 'external-taint');
  const decision = engine.issue({ actor: SELF }); // 默认全部字段
  // C1 只直接看过 amount、C2 只直接看过 basis；rate/tax 从未被本人直接看过
  assert.deepEqual(decision.minimalRereviewFields.sort(), ['amount', 'basis', 'rate', 'tax']);

  const amount = requiredEntry(decision, 'amount');
  assert.equal(amount.rootCause.confirmationId, 'C2');

  const basisEntry = requiredEntry(decision, 'basis');
  // basis 的候选确认只有 C2（外部复核看过 basis@v2=2000）；改回 1000 后，
  // 对 C2 而言绑定内容已实质变化 -> dependency-content-changed
  assert.equal(basisEntry.candidateConfirmations.length, 1);
  assert.equal(basisEntry.candidateConfirmations[0].confirmationId, 'C2');
  assert.equal(basisEntry.primaryJudgment.reason, 'dependency-content-changed');
  // 改回动作来自代办人（v2->v3），作为漂移触发者被记录
  assert.ok(basisEntry.driftTriggers.some((t) => t.actor?.id === AGENT.id && t.toVersion === 3));

  const rateEntry = requiredEntry(decision, 'rate');
  assert.equal(rateEntry.noConfirmation, true);
  const taxEntry = requiredEntry(decision, 'tax');
  assert.equal(taxEntry.noConfirmation, true);
});

// ---------------------------------------------------------------------------
// 题面主场景 2：纯草稿撤销 -> 权威版本从未推进，C1 允许沿用
// ---------------------------------------------------------------------------

test('纯草稿撤销：草稿改写再撤销不产生新版本，C1 对 amount 仍可沿用，签发集合为空', () => {
  const engine = createEngine();
  const ids = runHeadline(engine, 'draft-undo');

  const basis = engine.getField('basis');
  assert.equal(basis.version, 1, '草稿不得推进权威版本');
  assert.equal(basis.value, '1000');
  assert.equal(basis.draft, null, '撤销后草稿工作区清空');
  assert.equal(basis.history.length, 1, '只有 bootstrap，没有新增修订');

  const c1 = engine.getConfirmation(ids.c1Id);
  const judgment = judgeConfirmation(c1, 'amount', engine.state, engine.state.policy);
  assert.equal(judgment.reusable, true);
  assert.equal(judgment.basis, 'exact-version');
  assert.equal(judgment.nodeChecks.every((n) => n.versionMatch), true);

  const decision = engine.issue({ actor: SELF, fields: ['amount'] });
  assert.deepEqual(decision.minimalRereviewFields, []);
  assert.equal(requiredEntry(decision, 'amount'), null);
  const reused = reusedEntry(decision, 'amount');
  assert.ok(reused);
  assert.equal(reused.reusedConfirmationId, 'C1');
  assert.equal(reused.basis, 'exact-version');
  // 无外部污染归因
  assert.deepEqual(decision.required, []);
});

test('草稿仍存活时签发给出 ACTIVE_DRAFT 警告，但评估仍以权威版本为准', () => {
  const engine = createEngine();
  engine.recordReview({ actor: SELF, confirmationId: 'C1', viewed: [{ fieldId: 'amount', summary: '100' }] });
  engine.recordDraftEdit({ actor: AGENT, fieldId: 'basis', value: '2000' });
  const decision = engine.evaluate({ fields: ['amount'] });
  assert.deepEqual(decision.minimalRereviewFields, []); // 权威快照仍一致
  assert.ok(decision.warnings.some((w) => w.code === 'ACTIVE_DRAFT' && w.fieldId === 'basis'));
});

// ---------------------------------------------------------------------------
// 策略矩阵：证明“外部效力确认”的污染否决在两种复用策略下都成立
// ---------------------------------------------------------------------------

test('矩阵：无外部确认的提交式往返——严格策略要求复核，内容恢复策略允许干净沿用', () => {
  // 严格版本绑定（默认）
  const strict = createEngine();
  runHeadline(strict, 'clean-roundtrip');
  const dStrict = strict.evaluate({ fields: ['amount'] });
  const eStrict = requiredEntry(dStrict, 'amount');
  assert.equal(eStrict.primaryJudgment.reusable, false);
  assert.equal(eStrict.primaryJudgment.reason, 'version-drift');
  assert.deepEqual(eStrict.causes, []); // 没有外部确认，不归因污染
  assert.deepEqual(dStrict.minimalRereviewFields, ['amount']);

  // 允许值恢复 + 干净血缘
  const lenient = createEngine({ policy: { allowValueRestore: true } });
  runHeadline(lenient, 'clean-roundtrip');
  const dLenient = lenient.evaluate({ fields: ['amount'] });
  assert.deepEqual(dLenient.minimalRereviewFields, []);
  const reused = reusedEntry(dLenient, 'amount');
  assert.equal(reused.basis, 'value-restored-clean-lineage');
});

test('矩阵：外部污染优先于值恢复策略——即使 allowValueRestore=true，C1 仍被否决并归因 C2', () => {
  const engine = createEngine({ policy: { allowValueRestore: true } });
  runHeadline(engine, 'external-taint');
  const decision = engine.evaluate({ fields: ['amount'] });
  assert.deepEqual(decision.minimalRereviewFields, ['amount']);
  const entry = requiredEntry(decision, 'amount');
  assert.equal(entry.primaryJudgment.reason, 'intervening-external-confirmation');
  assert.equal(entry.rootCause.confirmationId, 'C2');
  // 判定层直接验证：污染原因先于值恢复分支
  const c1 = engine.listConfirmations().find((c) => c.id === 'C1');
  const j = judgeConfirmation(c1, 'amount', engine.state, { allowValueRestore: true });
  assert.equal(j.reusable, false);
  assert.equal(j.reason, 'intervening-external-confirmation');
});

test('矩阵：上游值实质改变且未改回时，旧确认按内容变化失效且不产生污染归因', () => {
  const engine = createEngine();
  engine.recordReview({ actor: SELF, confirmationId: 'C1', viewed: [{ fieldId: 'amount', summary: '100' }] });
  engine.applyAgentFill({ actor: AGENT, fieldId: 'basis', value: '9999' }); // 不改回
  const decision = engine.evaluate({ fields: ['amount'] });
  const entry = requiredEntry(decision, 'amount');
  assert.equal(entry.primaryJudgment.reason, 'dependency-content-changed');
  assert.deepEqual(entry.causes, []);
  assert.equal(entry.driftTriggers[0].valueChanged, true);
});

test('污染确认必须覆盖被漂移的上游字段：无关外部确认不构成归因', () => {
  const engine = createEngine();
  engine.recordReview({ actor: SELF, confirmationId: 'C1', viewed: [{ fieldId: 'amount', summary: '100' }] });
  engine.applyAgentFill({ actor: AGENT, fieldId: 'basis', value: '2000' });
  // 外部确认只看过无关字段 rate（rate 与 basis 无依赖关系）
  engine.recordReview({
    actor: SELF,
    external: true,
    externalRef: 'EXT-OTHER',
    viewed: [{ fieldId: 'rate', summary: '费率 0.10' }],
  });
  engine.applyAgentFill({ actor: AGENT, fieldId: 'basis', value: '1000' });
  const decision = engine.evaluate({ fields: ['amount'] });
  const entry = requiredEntry(decision, 'amount');
  // 严格策略下仍需复核（版本漂移），但原因不是外部污染，且无 C2 归因
  assert.equal(entry.primaryJudgment.reason, 'version-drift');
  assert.deepEqual(entry.causes, []);
});

test('区间外的外部确认不触发“其间”污染：C2 在改回之后才发生', () => {
  const engine = createEngine();
  engine.recordReview({ actor: SELF, confirmationId: 'C1', viewed: [{ fieldId: 'amount', summary: '100' }] });
  engine.applyAgentFill({ actor: AGENT, fieldId: 'basis', value: '2000' }); // seq2 depart
  engine.applyAgentFill({ actor: AGENT, fieldId: 'basis', value: '1000' }); // seq3 restore
  engine.recordReview({
    actor: SELF,
    external: true,
    viewed: [{ fieldId: 'basis', summary: '回到 1000 后的外部确认' }],
  }); // seq4，在区间 (2,3) 之外
  const decision = engine.evaluate({ fields: ['amount'] });
  const entry = requiredEntry(decision, 'amount');
  assert.equal(entry.primaryJudgment.reason, 'version-drift');
  assert.deepEqual(entry.causes, []);
});
