// examples/roundtrip-demo.mjs
// 离线合成数据演示：题面核心交错场景的两个分支。
// 运行：node examples/roundtrip-demo.mjs   （或 npm run demo）
import { createSignoffEngine } from '../src/signoff.mjs';

const SELF = { id: 'P-001', name: '林自清', role: 'self' };
const AGENT = { id: 'A-007', name: '王代办', role: 'agent' };

const fields = [
  { id: 'basis', label: '申报基数', value: '1000', version: 1 },
  { id: 'amount', label: '应缴金额', value: '100', version: 1 },
];
const dependencies = { amount: ['basis'] };

function line(title) {
  console.log(`\n===== ${title} =====`);
}

function printDecision(decision) {
  console.log('签发范围:', decision.scope.join(', '));
  console.log('仍需本人复核的最小字段集合:', decision.minimalRereviewFields.length
    ? decision.minimalRereviewFields.join(', ')
    : '（空：全部可沿用）');
  for (const r of decision.required) {
    console.log(`  [需复核] ${r.fieldId}（${r.label}）原因码: ${r.reasonCodes.join('|') || '无确认'}`);
    if (r.rootCause) {
      const c = r.rootCause;
      console.log(`      归因 -> 人: ${c.person.name}(${c.person.id})；确认: ${c.confirmationId}（事件 ${c.eventId} / seq ${c.eventSeq}）`);
      console.log(`             外部凭证: ${c.externalRef ?? '（内部确认）'}；命中漂移字段: ${c.viaFieldId ?? c.coveredFieldIds?.join(',')}`);
      console.log(`      说明: ${r.reasons[0].message}`);
    }
    for (const t of r.driftTriggers ?? []) {
      console.log(`      漂移触发: 字段 ${t.fieldId} ${t.fromVersion}->${t.toVersion} 由 ${t.actor?.name ?? '系统'}(${t.actor?.id ?? '-'}) 在事件 ${t.eventId} 改写`);
    }
  }
  for (const u of decision.reused) {
    console.log(`  [可沿用] ${u.fieldId} <- 确认 ${u.reusedConfirmationId}（依据 ${u.basis}，确认人 ${u.confirmer.name}）`);
  }
  for (const w of decision.warnings) console.log(`  [警告] ${w.code}: ${w.message}`);
}

// 分支 A：改写上游 -> 其间有外部效力确认 C2 -> 改回原值
line('分支 A：往返区间内存在具有外部效力的确认（旧确认不可复用）');
{
  const engine = createSignoffEngine({ fields, dependencies });
  engine.recordReview({
    actor: SELF,
    confirmationId: 'C1',
    at: '2026-12-08T08:01:00Z',
    viewed: [{ fieldId: 'amount', summary: '应缴金额 100 元，与申报基数 1000 核对一致' }],
  });
  engine.applyAgentFill({ actor: AGENT, at: '2026-12-08T08:02:00Z', fieldId: 'basis', value: '2000' });
  engine.recordReview({
    actor: SELF,
    confirmationId: 'C2',
    at: '2026-12-08T08:03:00Z',
    external: true,
    externalRef: 'EXT-CONF-20261208-001',
    viewed: [{ fieldId: 'basis', summary: '申报基数 2000 元，本人复核后提交外部受理' }],
  });
  engine.applyAgentFill({ actor: AGENT, at: '2026-12-08T08:04:00Z', fieldId: 'basis', value: '1000' });
  const decision = engine.issue({ actor: SELF, fields: ['amount'], at: '2026-12-08T08:10:00Z' });
  printDecision(decision);
  console.log('可重放快照事件数:', engine.snapshot().events.length);
}

// 分支 B：纯草稿撤销（权威版本从未推进，C1 允许沿用）
line('分支 B：纯草稿改写后撤销（旧确认允许沿用）');
{
  const engine = createSignoffEngine({ fields, dependencies });
  engine.recordReview({
    actor: SELF,
    confirmationId: 'C1',
    at: '2026-12-08T08:01:00Z',
    viewed: [{ fieldId: 'amount', summary: '应缴金额 100 元，与申报基数 1000 核对一致' }],
  });
  engine.recordDraftEdit({ actor: AGENT, at: '2026-12-08T08:02:00Z', fieldId: 'basis', value: '2000' });
  engine.undoDraft({ actor: AGENT, at: '2026-12-08T08:03:00Z', fieldId: 'basis' });
  const decision = engine.issue({ actor: SELF, fields: ['amount'], at: '2026-12-08T08:10:00Z' });
  printDecision(decision);
  console.log('basis 当前版本（应仍为 1）:', engine.getField('basis').version);
}

line('演示结束：全部数据为本地合成数据，模块不发起任何网络访问');
