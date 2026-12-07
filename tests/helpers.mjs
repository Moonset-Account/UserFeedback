// 测试共用的本地合成数据与场景编排（全部为虚构人物/字段，离线运行）。
import { SignoffEngine } from '../src/signoff.mjs';

export const SELF = Object.freeze({ id: 'P-SELF-01', name: '林自清', role: 'self' });
export const AGENT = Object.freeze({ id: 'A-AGENT-02', name: '王代办', role: 'agent' });
export const SELF2 = Object.freeze({ id: 'P-SELF-03', name: '沈知微', role: 'self' });

// 版本化表单字段（合成）
export const FIELDS = Object.freeze([
  { id: 'basis', label: '申报基数', value: '1000', version: 1 },
  { id: 'rate', label: '适用费率', value: '0.10', version: 1 },
  { id: 'amount', label: '应缴金额', value: '100', version: 1 },
  { id: 'tax', label: '应纳税额', value: '10', version: 1 },
]);

// 依赖方向：amount 依赖 basis；tax 依赖 amount 与 rate（传递依赖含 basis）
export const DEPENDENCIES = Object.freeze({
  amount: ['basis'],
  tax: ['amount', 'rate'],
});

export const T = Object.freeze({
  t1: '2026-12-08T08:01:00.000Z',
  t2: '2026-12-08T08:02:00.000Z',
  t3: '2026-12-08T08:03:00.000Z',
  t4: '2026-12-08T08:04:00.000Z',
  t5: '2026-12-08T08:05:00.000Z',
  t6: '2026-12-08T08:06:00.000Z',
});

export function createEngine(overrides = {}) {
  return new SignoffEngine({
    fields: FIELDS.map((f) => ({ ...f })),
    dependencies: { ...DEPENDENCIES },
    clock: () => '2026-12-08T08:00:00.000Z',
    ...overrides,
  });
}

/**
 * 题面核心交错场景：
 *   C1 本人复核 amount（看过“应缴金额=100”），快照绑定 amount@v1 + 依赖 basis@v1；
 *   代办人把上游 basis 改写为 2000（basis@v2）；
 *   - mode='external-taint'：其间本人对 basis@v2 做了一次“具有外部效力”的复核 C2；
 *     随后 basis 改回 '1000'（basis@v3，值与 v1 相同、版本不同）。
 *   - mode='clean-roundtrip'：中间没有任何确认，直接改回。
 *   - mode='draft-undo'：改写只走草稿，随后纯草稿撤销，权威版本始终是 basis@v1。
 * 返回关键确认编号与事件编号，便于断言归因。
 */
export function runHeadline(engine, mode) {
  const first = engine.recordReview({
    actor: SELF,
    at: T.t1,
    confirmationId: 'C1',
    viewed: [{ fieldId: 'amount', summary: '应缴金额 100 元，与申报基数 1000 核对一致' }],
  });

  let c2Id = null;
  let c2EventId = null;
  let revertEventId = null;
  let draftEventId = null;
  let undoEventId = null;

  if (mode === 'draft-undo') {
    const d = engine.recordDraftEdit({ actor: AGENT, at: T.t2, fieldId: 'basis', value: '2000' });
    draftEventId = d.id;
    const u = engine.undoDraft({ actor: AGENT, at: T.t3, fieldId: 'basis' });
    undoEventId = u.id;
  } else {
    engine.applyAgentFill({ actor: AGENT, at: T.t2, fieldId: 'basis', value: '2000' });
    if (mode === 'external-taint') {
      const r2 = engine.recordReview({
        actor: SELF,
        at: T.t3,
        confirmationId: 'C2',
        external: true,
        externalRef: 'EXT-CONF-20261208-001',
        viewed: [{ fieldId: 'basis', summary: '申报基数 2000 元（代办人代填后本人复核，已提交外部受理）' }],
      });
      c2Id = r2.confirmation.id;
      c2EventId = r2.event.id;
    }
    const r = engine.applyAgentFill({ actor: AGENT, at: T.t4, fieldId: 'basis', value: '1000' });
    revertEventId = r.id;
  }

  return {
    c1Id: first.confirmation.id,
    c1EventId: first.event.id,
    c2Id,
    c2EventId,
    revertEventId,
    draftEventId,
    undoEventId,
  };
}

/** 从签发决策中取出某字段的 required 条目（不存在则 null）。 */
export function requiredEntry(decision, fieldId) {
  return decision.required.find((r) => r.fieldId === fieldId) ?? null;
}

export function reusedEntry(decision, fieldId) {
  return decision.reused.find((r) => r.fieldId === fieldId) ?? null;
}
