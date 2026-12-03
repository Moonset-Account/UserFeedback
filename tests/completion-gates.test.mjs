import { test } from 'node:test';
import assert from 'node:assert/strict';

import { Reason } from '../src/index.js';
import { createVerifier } from './helpers.js';

/**
 * 完成阶段的防御纵深门禁：即使状态变更绕过了事件应用
 * （例如共享存储被外部改写、事件流尚未投递），
 * 正确的挑战码也不能完成已经漂移/被重新分配的旧绑定。
 * 这里通过直接操作验证器内部状态来模拟这类带外交互。
 */
test('完成门禁：分配主体被带外改写后，正确旧码仍被 ALIAS_REASSIGNED 拒绝', () => {
  const { verifier } = createVerifier();
  const issued = verifier.createChallenge({
    alias: 'hr@team.example',
    principalId: 'p1-alice',
    code: '135790',
    challengeId: 'chg-gate-assign',
  });
  assert.equal(issued.ok, true);

  // 绕过 applyEvent，直接改变当前分配关系（模拟共享状态已换人）
  verifier.state.assignments.set('hr@team.example', 'p2-bob');

  const resp = verifier.submitResponse('chg-gate-assign', '135790');
  assert.equal(resp.ok, false);
  assert.equal(resp.code, Reason.ALIAS_REASSIGNED);
  assert.equal(resp.boundPrincipal, 'p1-alice');
  assert.equal(resp.currentPrincipal, 'p2-bob');
  assert.equal(verifier.getChallenge('chg-gate-assign').status, 'invalidated');

  const rejected = verifier.getAuditLog({ challengeId: 'chg-gate-assign' })
    .filter((e) => e.kind === 'response.rejected');
  assert.ok(rejected.some((e) => e.details.reason === Reason.ALIAS_REASSIGNED));
  assert.equal(verifier.verifyAuditChain().ok, true);
});

test('完成门禁：可达子图被带外改投后，正确旧码被 BINDING_DRIFT 拒绝', () => {
  const { verifier } = createVerifier();
  const issued = verifier.createChallenge({
    alias: 'rr@team.example',
    principalId: 'p1-alice',
    code: '246813',
    challengeId: 'chg-gate-drift',
  });
  assert.equal(issued.ok, true);

  // 直接改写转发边到另一个已验证主体的邮箱（快照哈希必然漂移）
  verifier.state.nodes.get('rr@team.example').forwards = ['bob@team.example'];

  const resp = verifier.submitResponse('chg-gate-drift', '246813');
  assert.equal(resp.ok, false);
  assert.equal(resp.code, Reason.BINDING_DRIFT);
  assert.match(resp.boundHash, /^[0-9a-f]{64}$/);
  assert.match(resp.currentHash, /^[0-9a-f]{64}$/);
  assert.notEqual(resp.boundHash, resp.currentHash);
  assert.equal(verifier.getChallenge('chg-gate-drift').status, 'invalidated');
});

test('完成门禁：带外引入外部目的地后，正确旧码被 GRAPH_INELIGIBLE_NOW 拒绝', () => {
  const { verifier } = createVerifier();
  const issued = verifier.createChallenge({
    alias: 'rr@team.example',
    principalId: 'p1-alice',
    code: '975310',
    challengeId: 'chg-gate-external',
  });
  assert.equal(issued.ok, true);

  verifier.state.nodes.get('rr@team.example').forwards = ['vendor@external-mail.example'];

  const resp = verifier.submitResponse('chg-gate-external', '975310');
  assert.equal(resp.ok, false);
  assert.equal(resp.code, Reason.GRAPH_INELIGIBLE_NOW);
  assert.equal(resp.currentCode, Reason.EXTERNAL_DESTINATION);
});

test('默认路径：不传 code 时生成 6 位数字码，用返回的明文码可完成', () => {
  const { verifier } = createVerifier();
  const issued = verifier.createChallenge({
    alias: 'alias@team.example',
    principalId: 'p1-alice',
  });
  assert.equal(issued.ok, true, issued.message);
  assert.match(issued.challenge.code, /^\d{6}$/);
  assert.equal(issued.challenge.codeHash, undefined);

  const resp = verifier.submitResponse(issued.challenge.challengeId, issued.challenge.code);
  assert.equal(resp.ok, true, JSON.stringify(resp));
  assert.equal(resp.verification.principalId, 'p1-alice');
});
