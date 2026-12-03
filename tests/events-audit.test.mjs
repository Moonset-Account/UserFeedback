import { test } from 'node:test';
import assert from 'node:assert/strict';

import { AliasFactorVerifier, VerifierError, Reason } from '../src/index.js';
import { createClock, DOMAINS } from './helpers.js';

function minimalOptions(overrides = {}) {
  const clock = createClock();
  return {
    domains: DOMAINS,
    graph: { 'a@team.example': ['alice@team.example'] },
    endpoints: { 'alice@team.example': 'p1' },
    assignments: { 'a@team.example': 'p1' },
    now: clock.now,
    ...overrides,
    clock,
  };
}

test('事件版本必须严格递增：重复/回退版本抛 EVENT_VERSION_CONFLICT', () => {
  const opts = minimalOptions();
  const verifier = new AliasFactorVerifier(opts);

  verifier.applyEvent({ type: 'alias.forwarding.updated', version: 1, alias: 'a@team.example', forwards: ['alice@team.example'] });
  assert.equal(verifier.currentVersion, 1);

  assert.throws(
    () => verifier.applyEvent({ type: 'alias.forwarding.updated', version: 1, alias: 'a@team.example', forwards: [] }),
    (err) => err instanceof VerifierError && err.code === Reason.EVENT_VERSION_CONFLICT,
  );
  assert.throws(
    () => verifier.applyEvent({ type: 'alias.assigned', version: 0, alias: 'a@team.example', toPrincipal: 'p2' }),
    (err) => err.code === Reason.INVALID_EVENT,
  );
  assert.throws(
    () => verifier.applyEvent({ type: 'alias.assigned', version: -3, alias: 'a@team.example', toPrincipal: 'p2' }),
    (err) => err.code === Reason.INVALID_EVENT,
  );
  assert.throws(
    () => verifier.applyEvent({ type: 'unknown.event', version: 2 }),
    (err) => err.code === Reason.INVALID_EVENT,
  );
  assert.throws(
    () => verifier.applyEvent({ type: 'alias.assigned', version: 2, alias: 'a@team.example' }), // 缺 toPrincipal
    (err) => err.code === Reason.INVALID_EVENT,
  );

  // 版本允许跳号
  const jumped = verifier.applyEvent({ type: 'alias.assigned', version: 9, alias: 'a@team.example', toPrincipal: 'p2' });
  assert.equal(jumped.version, 9);
  assert.equal(verifier.state.assignments.get('a@team.example'), 'p2');
});

test('构造时传入事件流会按版本顺序重放，状态与审计链一致', () => {
  const clock = createClock('2026-12-04T10:00:00.000Z');
  const events = [
    { id: 'e1', type: 'alias.forwarding.updated', version: 1, alias: 'a@team.example', forwards: ['alice@team.example', 'bob@team.example'] },
    { id: 'e2', type: 'endpoint.verified', version: 2, address: 'bob@team.example', principalId: 'p1' },
    { id: 'e3', type: 'alias.assigned', version: 3, alias: 'a@team.example', toPrincipal: 'p1' },
  ];
  const verifier = new AliasFactorVerifier({
    domains: DOMAINS,
    graph: { 'a@team.example': ['alice@team.example'] },
    endpoints: { 'alice@team.example': 'p1' },
    now: clock.now,
    events,
  });

  assert.equal(verifier.currentVersion, 3);
  assert.deepEqual(verifier.state.nodes.get('a@team.example').forwards, ['alice@team.example', 'bob@team.example']);
  assert.equal(verifier.state.principals.get('bob@team.example').principalId, 'p1');
  assert.equal(verifier.state.assignments.get('a@team.example'), 'p1');

  const applied = verifier.getAuditLog({ kind: 'change.event.applied' });
  assert.deepEqual(applied.map((e) => e.details.eventVersion), [1, 2, 3]);
  assert.equal(verifier.verifyAuditChain().ok, true);

  // 重放后即可基于 v3 发起并完成挑战
  const issued = verifier.createChallenge({ alias: 'a@team.example', principalId: 'p1', code: '777777' });
  assert.equal(issued.ok, true, issued.message);
  assert.equal(issued.challenge.graphVersionAtIssue, 3);
  const done = verifier.submitResponse(issued.challenge.challengeId, '777777');
  assert.equal(done.ok, true, JSON.stringify(done));
});

test('审计哈希链可检测事后篡改', () => {
  const { verifier } = (() => {
    const opts = minimalOptions();
    const v = new AliasFactorVerifier(opts);
    return { verifier: v };
  })();

  verifier.applyEvent({ type: 'alias.forwarding.updated', version: 1, alias: 'a@team.example', forwards: ['alice@team.example'] });
  verifier.createChallenge({ alias: 'a@team.example', principalId: 'p1', code: '123456' });
  assert.equal(verifier.verifyAuditChain().ok, true);

  // 篡改第一条审计记录的 kind
  const first = verifier.audit.entries[0];
  first.kind = 'verifier.tampered';
  const result = verifier.verifyAuditChain();
  assert.equal(result.ok, false);
  assert.equal(result.brokenSeq, 1);

  // 篡改事件载荷也会被发现（在新的验证器上）
  const opts2 = minimalOptions();
  const v2 = new AliasFactorVerifier(opts2);
  v2.applyEvent({ type: 'alias.assigned', version: 1, alias: 'a@team.example', toPrincipal: 'p1' });
  v2.audit.entries[1].details.after.assignment = 'intruder';
  const tampered = v2.verifyAuditChain();
  assert.equal(tampered.ok, false);
  assert.ok([1, 2].includes(tampered.brokenSeq));
});

test('审计查询过滤器按 challengeId / alias / eventVersion 工作', () => {
  const { verifier } = (() => {
    const opts = minimalOptions();
    const v = new AliasFactorVerifier(opts);
    return { verifier: v };
  })();
  const issued = verifier.createChallenge({ alias: 'a@team.example', principalId: 'p1', code: '123456', challengeId: 'chg-a' });
  assert.equal(issued.ok, true);
  verifier.applyEvent({ type: 'alias.assigned', version: 1, alias: 'a@team.example', toPrincipal: 'p2' });

  assert.equal(verifier.getAuditLog({ challengeId: 'chg-a', kind: 'challenge.issued' }).length, 1);
  // 随后的分配事件命中该挑战闭包，产生一条 challenge.invalidated（同 challengeId）
  assert.equal(verifier.getAuditLog({ challengeId: 'chg-a' }).length, 2);
  const byVersion = verifier.getAuditLog({ eventVersion: 1 });
  assert.ok(byVersion.some((e) => e.kind === 'change.event.applied'));
  assert.ok(byVersion.some((e) => e.kind === 'challenge.invalidated'));
  const byAlias = verifier.getAuditLog({ alias: 'A@Team.Example' }); // 大小写不敏感
  assert.ok(byAlias.length >= 3);
  assert.equal(verifier.getAuditLog({ kind: 'nope' }).length, 0);
});

test('图输入支持边表形态与多种终点映射形态', () => {
  const verifier = new AliasFactorVerifier({
    domains: ['team.example'],
    graph: { edges: [{ from: 'a@team.example', to: 'alice@team.example' }] },
    endpoints: {
      'alice@team.example': { principalId: 'p1', verified: true },
    },
    assignments: { 'a@team.example': 'p1' },
    now: () => createClock().now(),
  });
  const res = verifier.createChallenge({ alias: 'a@team.example', principalId: 'p1', code: '1' });
  assert.equal(res.ok, true, res.message ?? '');
});
