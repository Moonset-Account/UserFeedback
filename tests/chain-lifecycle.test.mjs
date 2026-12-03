// 交错时序、乱序验证回包、早来的末跳请求、断链传播与树形后代连坐测试。
import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  ERROR_CODES,
  SigningProxyModel,
  verifyAttestation,
} from '../src/index.js';

import {
  assertRejectsCode,
  autoApproveVerifier,
  buildTopology,
  createModel,
  settlement,
  scriptedVerifier,
  settleHandles,
  submitChain,
  tick,
} from './helpers.mjs';

test('乱序验证回包：早到的末跳签名请求必须等所有必要绑定确认后才产生签名', async () => {
  const topo = buildTopology();
  const script = scriptedVerifier();
  const model = new SigningProxyModel({
    policy: topo.policy,
    directory: topo.directory,
    verifyBinding: script.verifyBinding,
  });

  const handles = submitChain(model, topo.bindings);

  // 验证回调按提交顺序各收到一次绑定快照，且包含题面规定的四要素。
  assert.equal(script.calls.length, 4);
  assert.deepEqual(
    script.calls.map((call) => call.sessionId),
    topo.bindings.map((binding) => binding.sessionId),
  );
  for (const call of script.calls) {
    assert.equal(typeof call.sessionId, 'string');
    assert.ok('parentSessionId' in call);
    assert.equal(typeof call.hostKeyId, 'string');
    assert.equal(typeof call.remoteUser, 'string');
  }

  // 末跳请求在所有回包到达之前就已发出（“早来的末跳请求”）。
  const signPromise = model.sign({
    sessionId: topo.leafSessionId,
    purpose: 'maintenance.release',
    payload: { seq: 1 },
  });
  let state = await settlement(signPromise, 15);
  assert.equal(state.state, 'pending', '验证未回时签名请求必须挂起');

  // 回包按与建立顺序相反的次序送达：末跳 B3 最先确认。
  script.gates.get(topo.sessions.signer).resolve({ ok: true });
  await tick(15);
  assert.equal(model.getBinding(topo.sessions.signer).status, 'confirmed');
  state = await settlement(signPromise, 15);
  assert.equal(state.state, 'pending', '只有末跳确认，其余必要绑定未齐，不得签名');

  // 一级代理 B1 第二个回包（布尔 true 形式）。
  script.gates.get(topo.sessions.p1).resolve(true);
  await tick(15);
  state = await settlement(signPromise, 15);
  assert.equal(state.state, 'pending');

  // 二级代理 B2 第三个回包（{ ok: true } 形式）。
  script.gates.get(topo.sessions.p2).resolve({ ok: true });
  await tick(15);
  state = await settlement(signPromise, 15);
  assert.equal(state.state, 'pending', '根会话 B0 仍在验证中，链路未齐');

  // 根 B0 最后回包 -> 全部必要绑定确认 -> 才产出签名。
  script.gates.get(topo.sessions.maint).resolve(true);
  const attestation = await signPromise;

  assert.equal(verifyAttestation(attestation, topo.signer.publicKey), true);
  assert.deepEqual(
    handles.map((handle) => handle.status),
    ['confirmed', 'confirmed', 'confirmed', 'confirmed'],
  );
  assert.equal(attestation.payload.seq, 1);
});

test('乱序回包中中转绑定验证被拒：后代全部失格，在途签名拒绝，迟到回包不能复活', async (t) => {
  const topo = buildTopology();
  const script = scriptedVerifier();
  const model = new SigningProxyModel({
    policy: topo.policy,
    directory: topo.directory,
    verifyBinding: script.verifyBinding,
  });
  submitChain(model, topo.bindings);

  const signPromise = model.sign({
    sessionId: topo.leafSessionId,
    purpose: 'maintenance.release',
    payload: { case: 'reject-middle' },
  });
  await tick(10);
  assert.equal((await settlement(signPromise, 10)).state, 'pending');

  // 早来的后代回包先通过：末跳确认；二级代理 B2 故意不回（保持 pending）。
  script.gates.get(topo.sessions.signer).resolve({ ok: true });
  await tick(15);
  assert.equal(model.getBinding(topo.sessions.signer).status, 'confirmed');

  // 中转 B1（一级代理）回包明确拒绝。
  script.gates.get(topo.sessions.p1).resolve({
    ok: false,
    reason: 'host public-key proof mismatch',
  });

  const error = await assertRejectsCode(
    t,
    signPromise,
    ERROR_CODES.VERIFICATION_REJECTED,
  );
  assert.match(error.message, /host public-key proof mismatch/);

  // 传播规则：B1 rejected；其后代 B2（pending）与 B3（已 confirmed）都变 broken；
  // 根 B0 不在该子树内，仍为 pending。
  assert.equal(model.getBinding(topo.sessions.p1).status, 'rejected');
  assert.equal(model.getBinding(topo.sessions.p2).status, 'broken');
  assert.equal(model.getBinding(topo.sessions.signer).status, 'broken');
  assert.equal(model.getBinding(topo.sessions.maint).status, 'pending');

  // B2 的迟到“通过”回包到达时节点已被断链终结，结论必须被忽略。
  script.gates.get(topo.sessions.p2).resolve({ ok: true });
  script.gates.get(topo.sessions.maint).resolve(true);
  await tick(15);
  assert.equal(model.getBinding(topo.sessions.p2).status, 'broken');
  assert.equal(model.getBinding(topo.sessions.signer).status, 'broken');
  assert.equal(model.getBinding(topo.sessions.maint).status, 'confirmed');

  // 此后针对叶子的新签名请求仍被拒绝（根因是 B1 的验证拒绝）。
  await assertRejectsCode(
    t,
    model.sign({ sessionId: topo.leafSessionId, purpose: 'maintenance.release', payload: {} }),
    ERROR_CODES.VERIFICATION_REJECTED,
  );
});

test('显式断开中转绑定：整棵后代子树失格，在途早请求立即 CHAIN_BROKEN', async (t) => {
  const topo = buildTopology();
  const script = scriptedVerifier();
  const model = new SigningProxyModel({
    policy: topo.policy,
    directory: topo.directory,
    verifyBinding: script.verifyBinding,
  });
  submitChain(model, topo.bindings);

  const signPromise = model.sign({
    sessionId: topo.leafSessionId,
    purpose: 'maintenance.release',
    payload: { case: 'disconnect-in-flight' },
  });
  await tick(10);
  assert.equal((await settlement(signPromise, 10)).state, 'pending');

  // 所有验证回包都还没送达时，一级代理链路断开。
  const result = model.disconnect(topo.sessions.p1, {
    reason: '一级代理 TCP 链路中断',
  });
  assert.deepEqual(result.affected, [
    topo.sessions.p1,
    topo.sessions.p2,
    topo.sessions.signer,
  ]);

  const error = await assertRejectsCode(
    t,
    signPromise,
    ERROR_CODES.CHAIN_BROKEN,
  );
  assert.match(error.message, /一级代理 TCP 链路中断/);

  assert.equal(model.getBinding(topo.sessions.p1).status, 'broken');
  assert.equal(model.getBinding(topo.sessions.p2).status, 'broken');
  assert.equal(model.getBinding(topo.sessions.signer).status, 'broken');
  assert.equal(model.getBinding(topo.sessions.maint).status, 'pending');

  // 断开后新发起的签名同样立即被拒。
  await assertRejectsCode(
    t,
    model.sign({ sessionId: topo.leafSessionId, purpose: 'maintenance.release', payload: {} }),
    ERROR_CODES.CHAIN_BROKEN,
  );

  // 后代迟到的验证通过回包不能恢复资格。
  script.gates.get(topo.sessions.p2).resolve(true);
  script.gates.get(topo.sessions.signer).resolve({ ok: true });
  await tick(15);
  assert.equal(model.getBinding(topo.sessions.p2).status, 'broken');
  assert.equal(model.getBinding(topo.sessions.signer).status, 'broken');
});

test('确认并签名后断开中转：历史签名仍可验，新签名资格被撤销', async (t) => {
  const { model, topology: topo } = createModel();
  const handles = submitChain(model, topo.bindings);
  const outcomes = await settleHandles(handles);
  assert.ok(outcomes.every((o) => o.ok));

  const historical = await model.sign({
    sessionId: topo.leafSessionId,
    purpose: 'maintenance.release',
    payload: { round: 1 },
  });
  assert.equal(verifyAttestation(historical, topo.signer.publicKey), true);

  // 断开二级代理（B2），其后代只有末跳 B3。
  model.disconnect(topo.sessions.p2, { reason: '二级代理进程退出' });
  assert.equal(model.getBinding(topo.sessions.p2).status, 'broken');
  assert.equal(model.getBinding(topo.sessions.signer).status, 'broken');
  assert.equal(model.getBinding(topo.sessions.p1).status, 'confirmed');
  assert.equal(model.getBinding(topo.sessions.maint).status, 'confirmed');

  await assertRejectsCode(
    t,
    model.sign({
      sessionId: topo.leafSessionId,
      purpose: 'maintenance.release',
      payload: { round: 2 },
    }),
    ERROR_CODES.CHAIN_BROKEN,
  );

  // 已产出的历史签名是既成事实，仍可用末跳公钥验证（模型不追溯销毁签名）。
  assert.equal(verifyAttestation(historical, topo.signer.publicKey), true);
});

test('树形链路：一个中转绑定断开会同时取消两个分支后代的签名资格', async (t) => {
  const topo = buildTopology();
  // 2 跳策略对应 3 节点主链；中转 r1 下挂两个同终点密钥的一次性会话分支。
  const policy = {
    hops: [
      {
        id: 'h-maint-p1',
        from: { keyId: topo.maint.keyId },
        to: { keyId: topo.p1.keyId },
        accounts: ['maint-op'],
      },
      {
        id: 'h-p1-signer',
        from: { keyId: topo.p1.keyId },
        to: { keyId: topo.signer.keyId },
        accounts: ['p2-svc'],
        purposes: ['maintenance.release'],
      },
    ],
  };
  const model = new SigningProxyModel({
    policy,
    directory: topo.directory,
    verifyBinding: autoApproveVerifier,
  });

  const root = {
    sessionId: 'r0',
    parentSessionId: null,
    hostKeyId: topo.maint.keyId,
    remoteUser: 'maint-op',
    alias: '维护机',
  };
  const relay = {
    sessionId: 'r1',
    parentSessionId: 'r0',
    hostKeyId: topo.p1.keyId,
    remoteUser: 'maint-op',
    alias: '一级代理',
  };
  const leafA = {
    sessionId: 'r2a',
    parentSessionId: 'r1',
    hostKeyId: topo.signer.keyId,
    remoteUser: 'p2-svc',
    alias: '签名分支A',
  };
  const leafB = {
    sessionId: 'r2b',
    parentSessionId: 'r1',
    hostKeyId: topo.signer.keyId,
    remoteUser: 'p2-svc',
    alias: '签名分支B',
  };

  const handles = submitChain(model, [root, relay, leafA, leafB]);
  const outcomes = await settleHandles(handles);
  assert.ok(
    outcomes.every((o) => o.ok),
    `分支链应全部确认: ${JSON.stringify(outcomes.map((o) => o.error?.code))}`,
  );

  const attA = await model.sign({
    sessionId: 'r2a',
    purpose: 'maintenance.release',
    payload: { branch: 'A' },
  });
  const attB = await model.sign({
    sessionId: 'r2b',
    purpose: 'maintenance.release',
    payload: { branch: 'B' },
  });
  assert.equal(verifyAttestation(attA, topo.signer.publicKey), true);
  assert.equal(verifyAttestation(attB, topo.signer.publicKey), true);

  model.disconnect('r1', { reason: '共享中转断开' });
  assert.equal(model.getBinding('r2a').status, 'broken');
  assert.equal(model.getBinding('r2b').status, 'broken');

  await assertRejectsCode(
    t,
    model.sign({ sessionId: 'r2a', purpose: 'maintenance.release', payload: {} }),
    ERROR_CODES.CHAIN_BROKEN,
  );
  await assertRejectsCode(
    t,
    model.sign({ sessionId: 'r2b', purpose: 'maintenance.release', payload: {} }),
    ERROR_CODES.CHAIN_BROKEN,
  );
});

test('验证回调抛异常或返回 false 时绑定失败并连坐后代', async () => {
  const topo = buildTopology();
  const throwingModel = new SigningProxyModel({
    policy: topo.policy,
    directory: topo.directory,
    verifyBinding: () => {
      throw new Error('verifier service unavailable');
    },
  });
  const handles = submitChain(throwingModel, topo.bindings);
  const outcomes = await settleHandles(handles);
  assert.equal(outcomes[0].ok, false);
  assert.equal(outcomes[0].error.code, ERROR_CODES.VERIFICATION_FAILED);
  assert.match(outcomes[0].error.message, /verifier service unavailable/);
  assert.equal(outcomes[1].ok, false);
  assert.equal(outcomes[1].error.code, ERROR_CODES.CHAIN_BROKEN);

  const falseModel = new SigningProxyModel({
    policy: topo.policy,
    directory: topo.directory,
    verifyBinding: async () => false,
  });
  const falseHandles = submitChain(falseModel, topo.bindings);
  const falseOutcomes = await settleHandles(falseHandles);
  assert.equal(falseOutcomes[0].error.code, ERROR_CODES.VERIFICATION_REJECTED);
});

test('waitForChain 在全部确认后返回根到叶快照，失败时抛出错误码', async (t) => {
  const { model, topology: topo } = createModel();
  submitChain(model, topo.bindings);
  const chain = await model.waitForChain(topo.leafSessionId);
  assert.equal(chain.length, 4);
  assert.equal(chain[3].status, 'confirmed');

  const script = scriptedVerifier();
  const broken = new SigningProxyModel({
    policy: topo.policy,
    directory: topo.directory,
    verifyBinding: script.verifyBinding,
  });
  submitChain(broken, topo.bindings);
  const waiting = broken.waitForChain(topo.leafSessionId);
  await tick(10);
  script.gates.get(topo.sessions.p1).reject(new Error('reply channel reset'));
  await assertRejectsCode(t, waiting, ERROR_CODES.VERIFICATION_FAILED);
});
