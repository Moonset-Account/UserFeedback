// 身份锚点语义测试：
//  - 主机显示别名改变 -> 公钥标识不变 -> 无需重新授权/建链；
//  - 底层公钥变更 -> 公钥标识改变 -> 旧链失格，必须用新 keyId 重建链
//    （密钥所有者同步更新策略后新链才可签名）。
import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  ERROR_CODES,
  verifyAttestation,
} from '../src/index.js';

import {
  assertRejectsCode,
  buildTopology,
  createModel,
  settleHandles,
  submitChain,
} from './helpers.mjs';

test('显示别名改变无需重新授权：keyId 锚点不变，既有链路持续可签名', async () => {
  const { model, topology: topo } = createModel();
  await settleHandles(submitChain(model, topo.bindings));

  const before = model.describeChain(topo.leafSessionId);
  assert.equal(before[1].hostKeyId, topo.p1.keyId);
  assert.equal(before[1].currentAlias, '一级代理');
  assert.equal(before[1].keyActive, true);

  const att1 = await model.sign({
    sessionId: topo.leafSessionId,
    purpose: 'maintenance.release',
    payload: { round: 1 },
  });
  assert.equal(verifyAttestation(att1, topo.signer.publicKey), true);

  // 运维在目录里把一级代理的显示别名改掉（底层公钥不动）。
  topo.directory.rename(topo.p1.keyId, '一级代理（别名整改-2026-12）');
  assert.equal(topo.directory.aliasOf(topo.p1.keyId), '一级代理（别名整改-2026-12）');
  assert.equal(topo.directory.isActiveKey(topo.p1.keyId), true);
  assert.notEqual(topo.directory.aliasOf(topo.p1.keyId), topo.p1.keyId);

  const after = model.describeChain(topo.leafSessionId);
  assert.equal(after[1].currentAlias, '一级代理（别名整改-2026-12）');
  assert.equal(after[1].hostKeyId, topo.p1.keyId, '授权锚点仍是原公钥标识');
  assert.equal(after[1].keyActive, true);
  // 绑定快照里的 alias 是建立时的展示标签，不参与任何授权判断。
  assert.equal(after[1].alias, '一级代理');

  // 同一条已建立的链不重新提交任何绑定，直接再次签名成功。
  const att2 = await model.sign({
    sessionId: topo.leafSessionId,
    purpose: 'maintenance.diagnose',
    payload: { round: 2 },
  });
  assert.equal(verifyAttestation(att2, topo.signer.publicKey), true);
  assert.equal(att2.chain[1].hostKeyId, topo.p1.keyId);
  assert.equal(att2.signerKeyId, topo.signer.keyId);
});

test('底层公钥变更：旧链 KEY_NOT_ACTIVE 失格；更新策略并用新 keyId 重建链后恢复', async (t) => {
  const { model, topology: topo } = createModel();
  await settleHandles(submitChain(model, topo.bindings));

  const oldAtt = await model.sign({
    sessionId: topo.leafSessionId,
    purpose: 'maintenance.release',
    payload: { era: 'old-public-key' },
  });
  assert.equal(verifyAttestation(oldAtt, topo.signer.publicKey), true);

  // 一级代理 P1 轮换底层 Ed25519 密钥：旧 keyId 被标记失效，产生新 keyId。
  const rotation = topo.directory.rotate(topo.p1.keyId, {
    alias: '一级代理（新公钥）',
  });
  const newP1KeyId = rotation.current.keyId;
  assert.notEqual(newP1KeyId, topo.p1.keyId);
  assert.equal(rotation.previous.active, false);
  assert.equal(rotation.previous.supersededBy, newP1KeyId);
  assert.equal(topo.directory.isActiveKey(topo.p1.keyId), false);
  assert.equal(topo.directory.isActiveKey(newP1KeyId), true);
  assert.equal(topo.directory.aliasOf(newP1KeyId), '一级代理（新公钥）');

  // 旧链绑定仍引用旧 keyId：签名在密钥新鲜度闸门被拒绝。
  const staleError = await assertRejectsCode(
    t,
    model.sign({
      sessionId: topo.leafSessionId,
      purpose: 'maintenance.release',
      payload: { era: 'after-rotation' },
    }),
    ERROR_CODES.KEY_NOT_ACTIVE,
  );
  assert.equal(staleError.details.hostKeyId, topo.p1.keyId);
  assert.equal(staleError.details.sessionId, topo.sessions.p1);
  // 轮换本身不是断链事件：绑定状态仍为 confirmed，只是不再满足密钥新鲜度。
  assert.equal(model.getBinding(topo.sessions.p1).status, 'confirmed');

  // 密钥所有者更新策略：所有引用旧 P1 keyId 的跳规则都要换成新公钥标识
  // （P1 既是 hop0 的终点 to，也是 hop1 的起点 from）。
  const policyV2 = structuredClone(topo.policy);
  for (const hop of policyV2.hops) {
    if (hop.from.keyId === topo.p1.keyId) hop.from.keyId = newP1KeyId;
    if (hop.to.keyId === topo.p1.keyId) hop.to.keyId = newP1KeyId;
  }
  model.setPolicy(policyV2);

  // 旧链在新策略下也不再被授权（策略锚点已指向新公钥）。
  await assertRejectsCode(
    t,
    model.sign({
      sessionId: topo.leafSessionId,
      purpose: 'maintenance.release',
      payload: { era: 'policy-updated' },
    }),
    ERROR_CODES.POLICY_DENIED,
  );

  // 调用方用新公钥标识、全新的一次性会话编号依次重建整条绑定链。
  const rebuiltBindings = [
    {
      sessionId: 's2-maint-1',
      parentSessionId: null,
      hostKeyId: topo.maint.keyId,
      remoteUser: 'maint-op',
      alias: '维护机',
    },
    {
      sessionId: 's2-p1-2',
      parentSessionId: 's2-maint-1',
      hostKeyId: newP1KeyId,
      remoteUser: 'maint-op',
      alias: '一级代理（新公钥）',
    },
    {
      sessionId: 's2-p2-3',
      parentSessionId: 's2-p1-2',
      hostKeyId: topo.p2.keyId,
      remoteUser: 'p1-svc',
      alias: '二级代理',
    },
    {
      sessionId: 's2-sign-4',
      parentSessionId: 's2-p2-3',
      hostKeyId: topo.signer.keyId,
      remoteUser: 'p2-svc',
      alias: '签名端点',
    },
  ];
  const rebuiltHandles = submitChain(model, rebuiltBindings);
  const outcomes = await settleHandles(rebuiltHandles);
  assert.ok(
    outcomes.every((o) => o.ok),
    `重建链应全部确认: ${JSON.stringify(outcomes.map((o) => [o.error?.code, o.error?.message]))}`,
  );

  const newAtt = await model.sign({
    sessionId: 's2-sign-4',
    purpose: 'maintenance.release',
    payload: { era: 'new-public-key-chain' },
  });
  assert.equal(verifyAttestation(newAtt, topo.signer.publicKey), true);
  assert.equal(newAtt.chain[1].hostKeyId, newP1KeyId);
  assert.equal(newAtt.signerKeyId, topo.signer.keyId);
  assert.equal(newAtt.payload.era, 'new-public-key-chain');

  // 用途白名单仍然生效：新链上签未授权用途依旧被拒。
  await assertRejectsCode(
    t,
    model.sign({
      sessionId: 's2-sign-4',
      purpose: 'maintenance.forge',
      payload: {},
    }),
    ERROR_CODES.PURPOSE_NOT_ALLOWED,
  );
});

test('目录轮换不会影响其他主机：P2 与签名端点 keyId 保持不变', async () => {
  const topo = buildTopology();
  const directory = topo.directory;
  const p2Before = directory.get(topo.p2.keyId);
  const signerBefore = directory.get(topo.signer.keyId);

  directory.rotate(topo.p1.keyId);

  assert.equal(directory.get(topo.p2.keyId).keyId, p2Before.keyId);
  assert.equal(directory.get(topo.signer.keyId).keyId, signerBefore.keyId);
  assert.equal(directory.isActiveKey(topo.p2.keyId), true);
  assert.equal(directory.isActiveKey(topo.signer.keyId), true);
});
