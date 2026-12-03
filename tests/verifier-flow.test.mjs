import { test } from 'node:test';
import assert from 'node:assert/strict';

import { AliasFactorVerifier, Reason } from '../src/index.js';
import { createClock, createVerifier, issueDeterministic, FIXED_START_MS } from './helpers.js';

test('正常场景：多邮箱同一主体 -> 发起 -> 正确回包完成，产出验证结论', () => {
  const { verifier } = createVerifier();
  const { result, code, challengeId } = issueDeterministic(
    verifier,
    'alias@team.example',
    'p1-alice',
    '246810',
    { challengeId: 'chg-happy' },
  );

  assert.equal(result.ok, true);
  const challenge = result.challenge;
  assert.equal(challenge.status, 'issued');
  assert.equal(challenge.applicantPrincipal, 'p1-alice');
  assert.equal(challenge.code, '246810'); // 明文码仅在签发返回值中出现一次
  assert.equal(challenge.codeHash, undefined); // 公开视图不泄露哈希
  assert.equal(challenge.graphVersionAtIssue, 0);
  assert.match(challenge.binding.bindingHash, /^[0-9a-f]{64}$/);
  assert.deepEqual(
    challenge.binding.reachableEndpoints.map((e) => e.address).sort(),
    ['alice-second@team.example', 'alice@team.example'],
  );

  // 错误码先失败一次，计数但不锁定
  const wrong = verifier.submitResponse(challengeId, '000000');
  assert.equal(wrong.ok, false);
  assert.equal(wrong.code, Reason.CODE_MISMATCH);
  assert.equal(verifier.getChallenge(challengeId).attempts, 1);

  // 非字符串回包同样按不匹配处理，不抛异常
  const nonString = verifier.submitResponse(challengeId, undefined);
  assert.equal(nonString.code, Reason.CODE_MISMATCH);

  const ok = verifier.submitResponse(challengeId, code);
  assert.equal(ok.ok, true, JSON.stringify(ok));
  assert.equal(ok.verification.factorType, 'email-alias');
  assert.equal(ok.verification.alias, 'alias@team.example');
  assert.equal(ok.verification.principalId, 'p1-alice');
  assert.equal(ok.verification.boundGraphVersion, 0);
  assert.match(ok.verification.grantId, /^grant_/);

  const done = verifier.getChallenge(challengeId);
  assert.equal(done.status, 'completed');
  assert.ok(done.completedAt > 0);

  // 挑战码单次有效：重放不能再次完成
  const replay = verifier.submitResponse(challengeId, code);
  assert.equal(replay.ok, false);
  assert.equal(replay.code, Reason.CHALLENGE_ALREADY_COMPLETED);

  assert.equal(verifier.verifyAuditChain().ok, true);
});

test('边界：各类不合格图均拒绝发起且不产生挑战记录', () => {
  const cases = [
    ['external@team.example', 'p1-alice', Reason.EXTERNAL_DESTINATION],
    ['empty@team.example', 'p1-alice', Reason.EMPTY_ENDPOINT],
    ['chain-empty@team.example', 'p1-alice', Reason.EMPTY_ENDPOINT],
    ['ghost-chain@team.example', 'p1-alice', Reason.UNVERIFIED_ENDPOINT],
    ['loop-a@team.example', 'p1-alice', Reason.REACHABLE_CYCLE],
    ['selfloop@team.example', 'p1-alice', Reason.REACHABLE_CYCLE],
    ['split@team.example', 'p1-alice', Reason.PRINCIPAL_SPLIT],
    ['missing@team.example', 'p1-alice', Reason.ALIAS_NOT_FOUND],
  ];
  for (const [alias, principal, expectedCode] of cases) {
    const { verifier } = createVerifier();
    const res = verifier.createChallenge({ alias, principalId: principal, code: '123456' });
    assert.equal(res.ok, false, `${alias} 应被拒绝`);
    assert.equal(res.code, expectedCode, `${alias} 的原因码应为 ${expectedCode}，实际 ${res.code}`);
    assert.equal(verifier.listChallenges().length, 0, `${alias} 被拒后不应留下挑战`);
  }

  // 申请人与终点主体不一致
  const { verifier } = createVerifier();
  const mismatch = verifier.createChallenge({ alias: 'alias@team.example', principalId: 'p9-stranger' });
  assert.equal(mismatch.ok, false);
  assert.equal(mismatch.code, Reason.APPLICANT_MISMATCH);
});

test('边界：别名当前分配给他人时，即使终点一致也拒绝为该申请人发起', () => {
  const verifier = new AliasFactorVerifier({
    domains: ['team.example'],
    graph: { 'hr@team.example': ['bob@team.example'] },
    endpoints: { 'bob@team.example': 'p2-bob' },
    assignments: { 'hr@team.example': 'p1-alice' },
    now: () => FIXED_START_MS,
  });
  const res = verifier.createChallenge({ alias: 'hr@team.example', principalId: 'p2-bob', code: '1' });
  assert.equal(res.ok, false);
  assert.equal(res.code, Reason.ALIAS_ASSIGNED_TO_OTHER);
});

test('时效：超过 TTL 的回包被拒绝并标记 expired；sweepExpired 可批量清理', () => {
  const clock = createClock();
  const verifier = new AliasFactorVerifier({
    domains: ['team.example'],
    graph: { 'a@team.example': ['alice@team.example'] },
    endpoints: { 'alice@team.example': 'p1' },
    assignments: { 'a@team.example': 'p1' },
    now: clock.now,
    challengeTtlMs: 60_000,
  });
  const issued = verifier.createChallenge({ alias: 'a@team.example', principalId: 'p1', code: '123456' });
  assert.equal(issued.ok, true);
  const id = issued.challenge.challengeId;

  clock.advance(60_001);
  const late = verifier.submitResponse(id, '123456');
  assert.equal(late.ok, false);
  assert.equal(late.code, Reason.CHALLENGE_EXPIRED);
  assert.equal(verifier.getChallenge(id).status, 'expired');

  // 另一个挑战交给 sweep 清理
  const other = verifier.createChallenge({ alias: 'a@team.example', principalId: 'p1', code: '654321', challengeId: 'chg-sweep' });
  assert.equal(other.ok, true);
  clock.advance(60_001);
  const swept = verifier.sweepExpired();
  assert.deepEqual(swept.expiredChallengeIds, ['chg-sweep']);
  assert.equal(verifier.getChallenge('chg-sweep').status, 'expired');
});

test('安全：错误次数达到上限后锁定，正确码也不能完成', () => {
  const { verifier } = createVerifier({ maxAttempts: 3 });
  const { challengeId } = issueDeterministic(verifier, 'alias@team.example', 'p1-alice', '246810', {
    challengeId: 'chg-lock',
  });

  assert.equal(verifier.submitResponse(challengeId, '000001').code, Reason.CODE_MISMATCH);
  assert.equal(verifier.submitResponse(challengeId, '000002').code, Reason.CODE_MISMATCH);
  const third = verifier.submitResponse(challengeId, '000003');
  assert.equal(third.code, Reason.CHALLENGE_LOCKED);
  assert.equal(verifier.getChallenge(challengeId).status, 'locked');

  const withCorrectCode = verifier.submitResponse(challengeId, '246810');
  assert.equal(withCorrectCode.ok, false);
  assert.equal(withCorrectCode.code, Reason.CHALLENGE_LOCKED);

  const unknown = verifier.submitResponse('chg-does-not-exist', '246810');
  assert.equal(unknown.code, Reason.CHALLENGE_NOT_FOUND);
});

test('交错：无关分支的版本事件不影响已发起挑战，正确回包仍可完成', () => {
  const { verifier } = createVerifier();
  const { code, challengeId } = issueDeterministic(verifier, 'alias@team.example', 'p1-alice', '333333', {
    challengeId: 'chg-unrelated',
  });

  // 无关分支 branch 的改投与新终点验证
  const r1 = verifier.applyEvent({
    id: 'evt-branch-route',
    type: 'alias.forwarding.updated',
    version: 1,
    alias: 'branch@team.example',
    forwards: ['carol@team.example', 'dave@team.example'],
    actor: 'admin@team.example',
  });
  assert.deepEqual(r1.invalidatedChallengeIds, []);

  const r2 = verifier.applyEvent({
    id: 'evt-dave-verify',
    type: 'endpoint.verified',
    version: 2,
    address: 'dave@team.example',
    principalId: 'p3-carol',
  });
  assert.deepEqual(r2.invalidatedChallengeIds, []);

  // 连无关终点 carol 的主体被改，也不触碰 alias 的绑定闭包
  verifier.applyEvent({
    type: 'endpoint.verified',
    version: 3,
    address: 'carol@team.example',
    principalId: 'p9-elsewhere',
  });

  assert.equal(verifier.getChallenge(challengeId).status, 'issued');
  const resp = verifier.submitResponse(challengeId, code);
  assert.equal(resp.ok, true, JSON.stringify(resp));
  assert.equal(resp.verification.principalId, 'p1-alice');

  const invalidations = verifier.getAuditLog({ challengeId }).filter((e) => e.kind === 'challenge.invalidated');
  assert.equal(invalidations.length, 0);
  assert.equal(verifier.verifyAuditChain().ok, true);
});

test('核心规则：相关改投即使随后改回，旧挑战也永久失效，必须重新验证', () => {
  const { verifier } = createVerifier();
  const c1 = issueDeterministic(verifier, 'rr@team.example', 'p1-alice', '111111', {
    challengeId: 'chg-revert-old',
  });
  const oldHash = verifier.getChallenge('chg-revert-old').binding.bindingHash;

  // v1：相关改投到 bob（同一时刻图已变化，旧绑定立即作废）
  const v1 = verifier.applyEvent({
    id: 'evt-rr-to-bob',
    type: 'alias.forwarding.updated',
    version: 1,
    alias: 'rr@team.example',
    forwards: ['bob@team.example'],
    reason: '临时改投',
  });
  assert.deepEqual(v1.invalidatedChallengeIds, ['chg-revert-old']);

  // v2：改回原始终点 —— 即使语义子图恢复，旧挑战也不会复活
  const v2 = verifier.applyEvent({
    id: 'evt-rr-revert',
    type: 'alias.forwarding.updated',
    version: 2,
    alias: 'rr@team.example',
    forwards: ['alice@team.example'],
    reason: '改回原投递',
  });
  assert.deepEqual(v2.invalidatedChallengeIds, []); // 旧挑战已是 invalidated，不重复处理

  const oldView = verifier.getChallenge('chg-revert-old');
  assert.equal(oldView.status, 'invalidated');
  assert.equal(oldView.invalidation.eventVersion, 1); // 保留首次相关变更依据
  assert.equal(oldView.invalidation.eventId, 'evt-rr-to-bob');

  // 旧回包不能完成旧绑定
  const oldResp = verifier.submitResponse('chg-revert-old', '111111');
  assert.equal(oldResp.ok, false);
  assert.equal(oldResp.code, Reason.CHALLENGE_INVALIDATED);

  // 重新验证：基于恢复后的子图签发新挑战；快照语义哈希与旧快照相同
  const c2 = verifier.createChallenge({
    alias: 'rr@team.example',
    principalId: 'p1-alice',
    code: '222222',
    challengeId: 'chg-revert-new',
  });
  assert.equal(c2.ok, true, c2.message);
  assert.equal(c2.challenge.binding.bindingHash, oldHash); // 图确实改回
  assert.equal(c2.challenge.graphVersionAtIssue, 2);

  const newResp = verifier.submitResponse('chg-revert-new', '222222');
  assert.equal(newResp.ok, true, JSON.stringify(newResp));
  assert.equal(newResp.verification.boundGraphVersion, 2);

  // 审计可查两次改投事件
  const evidence = verifier.getChangeEvidence('rr@team.example');
  assert.deepEqual(
    evidence.changeEvents.map((e) => e.details.eventVersion).sort((a, b) => a - b),
    [1, 2],
  );
  assert.equal(verifier.verifyAuditChain().ok, true);
});

test('核心场景：别名再次分配给另一主体后，旧账号回包不能完成旧绑定，审计保留依据', () => {
  const { verifier } = createVerifier();

  // 旧账号 p1-alice 发起挑战并已拿到挑战码（模拟邮件已送达其邮箱）
  const old = issueDeterministic(verifier, 'hr@team.example', 'p1-alice', '654321', {
    challengeId: 'chg-hr-p1',
  });
  const oldId = old.challengeId;

  // 变更事件流：换人 -> 改投新负责人邮箱 -> 新邮箱完成主体验证（均带版本号）
  const assign = verifier.applyEvent({
    id: 'evt-hr-assign',
    type: 'alias.assigned',
    version: 1,
    alias: 'hr@team.example',
    toPrincipal: 'p2-bob',
    actor: 'admin@team.example',
    reason: '岗位轮换：hr 别名移交 Bob',
  });
  assert.deepEqual(assign.invalidatedChallengeIds, [oldId]);

  verifier.applyEvent({
    id: 'evt-hr-route',
    type: 'alias.forwarding.updated',
    version: 2,
    alias: 'hr@team.example',
    forwards: ['bob@team.example'],
    actor: 'admin@team.example',
    reason: '改投新负责人已验证邮箱',
  });
  verifier.applyEvent({
    id: 'evt-bob-verify',
    type: 'endpoint.verified',
    version: 3,
    address: 'bob@team.example',
    principalId: 'p2-bob',
    actor: 'mail-admin@team.example',
    reason: 'Bob 邮箱验证通过',
  });

  // 旧账号提交旧挑战码 -> 被拒，且原因是绑定失效（携带变更证据）
  const oldResp = verifier.submitResponse(oldId, '654321');
  assert.equal(oldResp.ok, false);
  assert.equal(oldResp.code, Reason.CHALLENGE_INVALIDATED);
  assert.equal(oldResp.invalidation.eventVersion, 1);
  assert.equal(oldResp.invalidation.eventType, 'alias.assigned');

  // 旧账号试图在换人后直接发起新挑战也被拒（终点主体已是 p2）
  const p1New = verifier.createChallenge({
    alias: 'hr@team.example',
    principalId: 'p1-alice',
    code: '000001',
    challengeId: 'chg-hr-p1-retry',
  });
  assert.equal(p1New.ok, false);
  assert.equal(p1New.code, Reason.APPLICANT_MISMATCH);

  // 新主体 p2 走全新验证：发起 -> 回包 -> 完成
  const p2Issue = verifier.createChallenge({
    alias: 'hr@team.example',
    principalId: 'p2-bob',
    code: '222222',
    challengeId: 'chg-hr-p2',
  });
  assert.equal(p2Issue.ok, true, p2Issue.message);
  assert.equal(p2Issue.challenge.graphVersionAtIssue, 3);
  const p2Resp = verifier.submitResponse('chg-hr-p2', '222222');
  assert.equal(p2Resp.ok, true, JSON.stringify(p2Resp));
  assert.equal(p2Resp.verification.principalId, 'p2-bob');
  assert.equal(p2Resp.verification.alias, 'hr@team.example');
  assert.equal(p2Resp.verification.boundGraphVersion, 3);

  // 旧绑定始终没有被完成
  assert.equal(verifier.getChallenge(oldId).status, 'invalidated');
  assert.equal(verifier.getChallenge(oldId).completedAt, null);

  // —— 审计方证据 ——
  const chain = verifier.verifyAuditChain();
  assert.equal(chain.ok, true, JSON.stringify(chain));

  const evidence = verifier.getChangeEvidence('hr@team.example');
  assert.equal(evidence.current.assignedPrincipal, 'p2-bob');
  assert.deepEqual(evidence.current.forwards, ['bob@team.example']);
  assert.deepEqual(
    evidence.changeEvents.map((e) => e.details.eventVersion).sort((a, b) => a - b),
    [1, 2, 3],
  );
  const assignEntry = evidence.changeEvents.find((e) => e.details.eventType === 'alias.assigned');
  assert.equal(assignEntry.details.before.assignment, 'p1-alice');
  assert.equal(assignEntry.details.after.assignment, 'p2-bob');
  assert.equal(assignEntry.details.event.actor, 'admin@team.example');
  assert.match(assignEntry.details.event.reason, /岗位轮换/);

  const rejected = verifier.getAuditLog({ challengeId: oldId }).filter((e) => e.kind === 'response.rejected');
  assert.equal(rejected.length, 1);
  assert.equal(rejected[0].details.reason, Reason.CHALLENGE_INVALIDATED);

  const invalidated = verifier.getAuditLog({ kind: 'challenge.invalidated' });
  assert.ok(invalidated.some((e) => e.details.challengeId === oldId && e.details.eventVersion === 1));
  assert.ok(verifier.getAuditLog({ kind: 'challenge.completed' }).some((e) => e.details.challengeId === 'chg-hr-p2'));

  // 审计日志中绝不出现挑战码明文
  const auditJson = JSON.stringify(verifier.getAuditLog());
  assert.ok(!auditJson.includes('654321'));
  assert.ok(!auditJson.includes('222222'));
});

test('交错：同一别名上两个并存挑战，无关事件放行旧挑战，相关事件只作废未完成的那个', () => {
  const { verifier } = createVerifier();

  const c1 = issueDeterministic(verifier, 'alias@team.example', 'p1-alice', '111111', {
    challengeId: 'chg-interleave-1',
  });
  // 无关事件 v1
  verifier.applyEvent({ type: 'alias.forwarding.updated', version: 1, alias: 'branch@team.example', forwards: ['carol@team.example'] });

  // 同一别名的第二个挑战（基于 v1，但闭包语义未变）
  const c2 = verifier.createChallenge({
    alias: 'alias@team.example',
    principalId: 'p1-alice',
    code: '222222',
    challengeId: 'chg-interleave-2',
  });
  assert.equal(c2.ok, true, c2.message);

  // C1 不受无关事件影响，先完成
  const r1 = verifier.submitResponse('chg-interleave-1', '111111');
  assert.equal(r1.ok, true, JSON.stringify(r1));

  // 相关改投 v2：C1 已完成不再被触碰；C2 被作废
  const hit = verifier.applyEvent({
    type: 'alias.forwarding.updated',
    version: 2,
    alias: 'alias@team.example',
    forwards: ['alice@team.example'],
  });
  assert.deepEqual(hit.invalidatedChallengeIds, ['chg-interleave-2']);

  const r2 = verifier.submitResponse('chg-interleave-2', '222222');
  assert.equal(r2.ok, false);
  assert.equal(r2.code, Reason.CHALLENGE_INVALIDATED);

  // 已完成的 C1 重放仍被拒（单次有效）
  const replay = verifier.submitResponse('chg-interleave-1', '111111');
  assert.equal(replay.code, Reason.CHALLENGE_ALREADY_COMPLETED);
});
