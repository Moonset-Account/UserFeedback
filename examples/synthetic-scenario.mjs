#!/usr/bin/env node
/**
 * 本地合成数据演示：别名换人 + 改投后，旧账号挑战回包被拒，新主体重新验证成功。
 * 运行：node examples/synthetic-scenario.mjs
 * 所有地址与主体均为虚构合成数据；不访问网络、不发送真实邮件。
 */
import { AliasFactorVerifier, Reason } from '../src/index.js';

const clock = (() => {
  let t = Date.parse('2026-12-04T09:00:00.000Z');
  return { now: () => t, advance: (ms) => { t += ms; } };
})();

const verifier = new AliasFactorVerifier({
  domains: ['team.example'],
  graph: { 'hr@team.example': ['alice@team.example'] },
  endpoints: { 'alice@team.example': 'p1-alice' },
  assignments: { 'hr@team.example': 'p1-alice' },
  now: clock.now,
});

const line = (label, value) => console.log(`  ${label}: ${value}`);

console.log('== 1. 旧主体 p1-alice 为 hr@team.example 发起挑战 ==');
const oldChallenge = verifier.createChallenge({
  alias: 'hr@team.example',
  principalId: 'p1-alice',
  code: '654321', // 合成环境下由“邮件投递适配器”送达；此处直接模拟回包持有
  challengeId: 'chg-hr-p1',
});
console.log('  发起结果:', oldChallenge.ok ? 'OK' : `REJECT ${oldChallenge.code}`);
line('challengeId', oldChallenge.challenge.challengeId);
line('bindingHash', oldChallenge.challenge.binding.bindingHash.slice(0, 24) + '…');

console.log('\n== 2. 变更事件流：换人(v1) -> 改投(v2) -> 新邮箱验证(v3) ==');
const events = [
  { id: 'evt-hr-assign', type: 'alias.assigned', version: 1, alias: 'hr@team.example', toPrincipal: 'p2-bob', actor: 'admin@team.example', reason: '岗位轮换，别名移交' },
  { id: 'evt-hr-route', type: 'alias.forwarding.updated', version: 2, alias: 'hr@team.example', forwards: ['bob@team.example'], actor: 'admin@team.example', reason: '改投新负责人邮箱' },
  { id: 'evt-bob-verify', type: 'endpoint.verified', version: 3, address: 'bob@team.example', principalId: 'p2-bob', actor: 'mail-admin@team.example', reason: '新邮箱验证通过' },
];
for (const event of events) {
  const r = verifier.applyEvent(event);
  console.log(`  v${event.version} ${event.type} 已应用；作废挑战: ${r.invalidatedChallengeIds.join(', ') || '（无）'}`);
}

console.log('\n== 3. 旧账号提交旧挑战码（模拟旧回包延迟到达）==');
clock.advance(60_000);
const oldResponse = verifier.submitResponse('chg-hr-p1', '654321', { now: clock.now() });
console.log('  回包结果:', oldResponse.ok ? 'OK（不应出现）' : `REJECT ${oldResponse.code}`);
if (!oldResponse.ok) {
  line('失效依据', `eventVersion=${oldResponse.invalidation?.eventVersion} eventType=${oldResponse.invalidation?.eventType}`);
}

console.log('\n== 4. 新主体 p2-bob 基于当前子图重新发起并完成挑战 ==');
const newChallenge = verifier.createChallenge({
  alias: 'hr@team.example',
  principalId: 'p2-bob',
  code: '222222',
  challengeId: 'chg-hr-p2',
});
console.log('  发起结果:', newChallenge.ok ? 'OK' : `REJECT ${newChallenge.code}`);
const newResponse = verifier.submitResponse('chg-hr-p2', '222222', { now: clock.now() });
console.log('  回包结果:', newResponse.ok ? 'OK' : `REJECT ${newResponse.code}`);
if (newResponse.ok) {
  line('grantId', newResponse.verification.grantId);
  line('完成主体', newResponse.verification.principalId);
  line('绑定版本', newResponse.verification.boundGraphVersion);
}

console.log('\n== 5. 审计证据与哈希链 ==');
const evidence = verifier.getChangeEvidence('hr@team.example');
line('当前分配主体', evidence.current.assignedPrincipal);
line('当前转发', evidence.current.forwards.join(', '));
line('变更事件版本', evidence.changeEvents.map((e) => `v${e.details.eventVersion}`).join(', '));
line('挑战状态', evidence.challenges.map((c) => `${c.challengeId}=${c.status}`).join(', '));
const chain = verifier.verifyAuditChain();
line('审计哈希链', chain.ok ? `OK（${chain.entries} 条记录）` : `BROKEN at seq ${chain.brokenSeq}`);

console.log(`\n结论：旧绑定不可完成（${Reason.CHALLENGE_INVALIDATED}），新主体验证通过并获得 grant。`);
