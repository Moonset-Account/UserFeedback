import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  SignoffError,
  contentDigest,
  dependencyClosure,
  buildDependencyGraph,
  createSignoffEngine,
} from '../src/signoff.mjs';
import { SELF, AGENT, FIELDS, DEPENDENCIES, createEngine } from './helpers.mjs';

test('字段初始版本与内容摘要被正确装载', () => {
  const engine = createEngine();
  const basis = engine.getField('basis');
  assert.equal(basis.version, 1);
  assert.equal(basis.value, '1000');
  assert.match(basis.digest, /^sha256:[0-9a-f]{64}$/);
  assert.equal(basis.digest, contentDigest('1000'));
  // bootstrap 修订在历史中
  assert.equal(basis.history[0].kind, 'bootstrap');
  assert.equal(basis.history.length, 1);
});

test('依赖闭包包含全部传递上游', () => {
  const graph = buildDependencyGraph(DEPENDENCIES, FIELDS.map((f) => f.id));
  assert.deepEqual(dependencyClosure(graph, 'amount'), ['basis']);
  // tax <- amount, rate；amount 又 <- basis（DFS 顺序）
  assert.deepEqual(dependencyClosure(graph, 'tax'), ['amount', 'basis', 'rate']);
  assert.deepEqual(dependencyClosure(graph, 'basis'), []);
});

test('一次复核的覆盖范围 = 看过字段 + 依赖值快照', () => {
  const engine = createEngine();
  const { confirmation } = engine.recordReview({
    actor: SELF,
    confirmationId: 'C1',
    viewed: [{ fieldId: 'tax', summary: '税额 10 元已核对' }],
  });
  // 直接看过 tax；依赖 amount、rate；amount 的上游 basis 也在快照内
  assert.deepEqual(confirmation.viewedFieldIds, ['tax']);
  assert.deepEqual(confirmation.coverageFieldIds, ['basis', 'rate', 'amount', 'tax']);
  assert.deepEqual(Object.keys(confirmation.bindings).sort(), ['amount', 'basis', 'rate', 'tax']);
  // 绑定的是确认时刻的版本/摘要
  assert.equal(confirmation.bindings.basis.version, 1);
  assert.equal(confirmation.bindings.basis.digest, engine.getField('basis').digest);
  assert.equal(confirmation.bindings.tax.version, 1);
});

test('三类事件角色强制：代办人不能做本人复核，角色错配被拒绝', () => {
  const engine = createEngine();
  assert.throws(
    () => engine.recordReview({ actor: AGENT, viewed: [{ fieldId: 'amount', summary: 'x' }] }),
    (e) => e instanceof SignoffError && e.code === 'FORBIDDEN_ROLE',
  );
  assert.throws(
    () => engine.applySelfEdit({ actor: AGENT, fieldId: 'basis', value: 'x' }),
    (e) => e.code === 'FORBIDDEN_ROLE',
  );
  assert.throws(
    () => engine.applyAgentFill({ actor: SELF, fieldId: 'basis', value: 'x' }),
    (e) => e.code === 'FORBIDDEN_ROLE',
  );
  // 缺操作人
  assert.throws(() => engine.applyAgentFill({ fieldId: 'basis', value: 'x' }), /操作人/);
});

test('未知字段、空看过列表、重复看过字段均被防御性拒绝', () => {
  const engine = createEngine();
  assert.throws(
    () => engine.applyAgentFill({ actor: AGENT, fieldId: 'nope', value: 1 }),
    (e) => e.code === 'UNKNOWN_FIELD',
  );
  assert.throws(
    () => engine.recordReview({ actor: SELF, viewed: [] }),
    (e) => e.code === 'EMPTY_VIEWED',
  );
  assert.throws(
    () =>
      engine.recordReview({
        actor: SELF,
        viewed: [
          { fieldId: 'amount', summary: 'a' },
          { fieldId: 'amount', summary: 'b' },
        ],
      }),
    (e) => e.code === 'DUPLICATE_VIEWED_FIELD',
  );
});

test('依赖定义引用未定义字段或成环时构造失败', () => {
  assert.throws(
    () => createSignoffEngine({ fields: [{ id: 'a' }], dependencies: { a: ['ghost'] } }),
    (e) => e.code === 'UNKNOWN_FIELD',
  );
  assert.throws(
    () =>
      createSignoffEngine({
        fields: [{ id: 'a' }, { id: 'b' }],
        dependencies: { a: ['b'], b: ['a'] },
      }),
    (e) => e.code === 'DEPENDENCY_CYCLE' && /a -> b -> a/.test(e.message),
  );
});

test('提交式改写推进版本并留下带操作人的修订历史', () => {
  const engine = createEngine();
  const ev = engine.applyAgentFill({ actor: AGENT, fieldId: 'basis', value: '2000' });
  assert.equal(ev.seq, 1);
  const basis = engine.getField('basis');
  assert.equal(basis.version, 2);
  assert.equal(basis.value, '2000');
  assert.equal(basis.history.length, 2);
  const rev = basis.history[1];
  assert.equal(rev.version, 2);
  assert.equal(rev.eventId, ev.id);
  assert.equal(rev.actor.id, AGENT.id);
  assert.equal(rev.actor.role, 'agent');
  assert.equal(rev.kind, 'agent-fill');
});

test('内容摘要对对象键序与等价 JSON 稳定，对内容变化敏感', () => {
  assert.equal(contentDigest({ a: 1, b: 2 }), contentDigest({ b: 2, a: 1 }));
  assert.notEqual(contentDigest({ a: 1 }), contentDigest({ a: 2 }));
  assert.equal(contentDigest([1, 2, 3]), contentDigest([1, 2, 3]));
  assert.notEqual(contentDigest([1, 2]), contentDigest([1, 2, 3]));
  // 数字 1 与字符串 "1" 摘要不同（类型敏感）
  assert.notEqual(contentDigest(1), contentDigest('1'));
});

test('复核时提供的看过摘要 digest 与实际内容不符会被标记为证据不自洽', () => {
  const engine = createEngine();
  const { confirmation } = engine.recordReview({
    actor: SELF,
    viewed: [{ fieldId: 'amount', summary: '我看到的是 999', digest: contentDigest('999') }],
  });
  assert.equal(confirmation.viewChecks[0].digestMatches, false);
  const judgment = engine.explainField('amount').candidates[0].judgment;
  assert.equal(judgment.reusable, false);
  assert.equal(judgment.reason, 'view-summary-mismatch');

  // 提供正确 digest 时通过
  const engine2 = createEngine();
  const { confirmation: c2 } = engine2.recordReview({
    actor: SELF,
    viewed: [{ fieldId: 'amount', summary: '应缴金额 100', digest: contentDigest('100') }],
  });
  assert.equal(c2.viewChecks[0].digestMatches, true);
  assert.equal(engine2.explainField('amount').candidates[0].judgment.reusable, true);
});

test('重复事件 id 与重复确认编号被拒绝', () => {
  const engine = createEngine();
  engine.applyAgentFill({ actor: AGENT, fieldId: 'basis', value: '1', id: 'EV-1' });
  assert.throws(
    () => engine.applyAgentFill({ actor: AGENT, fieldId: 'basis', value: '2', id: 'EV-1' }),
    (e) => e.code === 'DUPLICATE_EVENT_ID',
  );
  engine.recordReview({ actor: SELF, confirmationId: 'C-X', viewed: [{ fieldId: 'amount', summary: 'a' }] });
  assert.throws(
    () =>
      engine.recordReview({
        actor: SELF,
        confirmationId: 'C-X',
        viewed: [{ fieldId: 'amount', summary: 'b' }],
      }),
    (e) => e.code === 'DUPLICATE_CONFIRMATION',
  );
});
