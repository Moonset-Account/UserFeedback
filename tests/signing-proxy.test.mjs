// 正常场景 + 策略/密码学/入参边界测试。
import { test } from 'node:test';
import assert from 'node:assert/strict';

import * as api from '../src/index.js';

import {
  ERROR_CODES,
  SigningProxyModel,
  canonicalJson,
  sha256Hex,
  verifyAttestation,
  verifyMessage,
} from '../src/index.js';

import {
  assertRejectsCode,
  autoApproveVerifier,
  buildTopology,
  createModel,
  settleHandles,
  submitChain,
} from './helpers.mjs';

test('公开 API 导出完整且错误码齐全', () => {
  for (const name of [
    'SigningProxyModel',
    'createSigningProxy',
    'HostDirectory',
    'SigningProxyError',
    'ERROR_CODES',
    'normalizePolicy',
    'evaluateHop',
    'generateHostKeyPair',
    'keyIdFromPublicKey',
    'verifyAttestation',
    'verifyMessage',
    'canonicalJson',
    'sha256Hex',
  ]) {
    assert.ok(name in api, `index.js 应导出 ${name}`);
  }
  assert.equal(typeof api.SigningProxyModel, 'function');
  assert.equal(typeof api.HostDirectory, 'function');
  assert.equal(ERROR_CODES.POLICY_DENIED, 'POLICY_DENIED');
  assert.equal(ERROR_CODES.PURPOSE_NOT_ALLOWED, 'PURPOSE_NOT_ALLOWED');
  assert.equal(ERROR_CODES.CHAIN_BROKEN, 'CHAIN_BROKEN');
  assert.equal(ERROR_CODES.KEY_NOT_ACTIVE, 'KEY_NOT_ACTIVE');
});

test('正常场景：两级代理链全部确认后，末跳用签名端点 Ed25519 私钥产出可验签制品', async () => {
  const { model, topology: topo } = createModel({
    clock: () => new Date('2026-12-04T00:00:00.000Z'),
  });
  const handles = submitChain(model, topo.bindings);
  const outcomes = await settleHandles(handles);
  assert.ok(
    outcomes.every((o) => o.ok),
    `所有绑定应确认: ${JSON.stringify(outcomes.map((o) => o.error?.code))}`,
  );
  assert.deepEqual(
    handles.map((h) => h.status),
    ['confirmed', 'confirmed', 'confirmed', 'confirmed'],
  );

  const payload = { ticketId: 'T-2026-0001', action: 'release-firmware', hosts: ['p1', 'p2'] };
  const attestation = await model.sign({
    sessionId: topo.leafSessionId,
    purpose: 'maintenance.release',
    payload,
    nonce: 'fixed-nonce-for-test',
  });

  // 制品结构与链路摘要。
  assert.equal(attestation.format, 'dst-restricted-signing-proxy/1');
  assert.equal(attestation.purpose, 'maintenance.release');
  assert.equal(attestation.signerKeyId, topo.signer.keyId);
  assert.equal(attestation.nonce, 'fixed-nonce-for-test');
  assert.equal(attestation.issuedAt, '2026-12-04T00:00:00.000Z');
  assert.match(attestation.signature, /^[A-Za-z0-9+/]+={0,2}$/);

  const expectedPayloadHash = sha256Hex(canonicalJson(payload));
  assert.equal(attestation.payloadHash, expectedPayloadHash);

  const chainView = topo.bindings.map((b) => ({
    sessionId: b.sessionId,
    parentSessionId: b.parentSessionId,
    hostKeyId: b.hostKeyId,
    remoteUser: b.remoteUser,
    alias: b.alias,
  }));
  assert.equal(attestation.chainDigest, sha256Hex(canonicalJson(chainView)));
  assert.deepEqual(attestation.chain, chainView);

  // 真实 Ed25519 验签：只有末跳签名端点公钥能验证通过。
  assert.equal(verifyAttestation(attestation, topo.signer.publicKey), true);
  assert.equal(verifyAttestation(attestation, topo.p2.publicKey), false);
  assert.equal(verifyAttestation(attestation, topo.maint.publicKey), false);

  // 直接核验被签名消息与签名一致。
  const rebuiltMessage = canonicalJson({
    format: attestation.format,
    purpose: attestation.purpose,
    payloadHash: attestation.payloadHash,
    chainDigest: attestation.chainDigest,
    signerKeyId: attestation.signerKeyId,
    issuedAt: attestation.issuedAt,
    nonce: attestation.nonce,
  });
  assert.equal(
    verifyMessage(rebuiltMessage, attestation.signature, topo.signer.publicKey),
    true,
  );

  // getChain 可按叶子回溯出根->叶顺序。
  const chain = model.getChain(topo.leafSessionId);
  assert.equal(chain.length, 4);
  assert.deepEqual(chain.map((b) => b.sessionId), topo.bindings.map((b) => b.sessionId));
  assert.equal(chain[0].parentSessionId, null);
});

test('正常场景：末跳允许的另一个用途 maintenance.diagnose 也可签名', async () => {
  const { model, topology: topo } = createModel();
  await settleHandles(submitChain(model, topo.bindings));
  const att = await model.sign({
    sessionId: topo.leafSessionId,
    purpose: 'maintenance.diagnose',
    payload: { probe: 'health-check' },
  });
  assert.equal(verifyAttestation(att, topo.signer.publicKey), true);
});

test('策略边界：终点账号不在该跳允许清单时绑定被拒绝，后代连带失格', async (t) => {
  const topo = buildTopology();
  const { model } = createModel({ topology: topo });

  const badBindings = topo.bindings.map((b) => ({ ...b }));
  badBindings[1] = { ...badBindings[1], remoteUser: 'intruder-admin' };

  const handles = submitChain(model, badBindings);
  const outcomes = await settleHandles(handles);

  assert.equal(outcomes[0].ok, true, '根绑定应确认');
  assert.equal(outcomes[1].ok, false);
  assert.equal(outcomes[1].error.code, ERROR_CODES.POLICY_DENIED);
  assert.match(outcomes[1].error.message, /账号/);
  assert.deepEqual(outcomes[1].error.details.problems.length, 1);

  // B2 提交时父链已有 rejected 节点 -> 直接以 CHAIN_BROKEN 拒绝且不调用验证。
  assert.equal(outcomes[2].ok, false);
  assert.equal(outcomes[2].error.code, ERROR_CODES.CHAIN_BROKEN);
  assert.equal(handles[2].status, 'rejected');

  // 面向叶子的签名请求按链顺序抛出最早的根因错误。
  await assertRejectsCode(
    t,
    model.sign({ sessionId: topo.leafSessionId, purpose: 'maintenance.release', payload: {} }),
    ERROR_CODES.POLICY_DENIED,
  );
});

test('策略边界：终点主机公钥标识与策略 to.keyId 不符时拒绝', async (t) => {
  const topo = buildTopology();
  const rogue = { keyId: 'key-rogue-endpoint' };
  const { model } = createModel({ topology: topo });

  const bindings = topo.bindings.map((b, i) =>
    i === 3 ? { ...b, hostKeyId: rogue.keyId } : { ...b },
  );
  // 目录中没有 rogue key：提交时即被 KEY_NOT_ACTIVE 拦截，
  // 因此这里用不带目录的模型单独验证策略本身的 to-key 判定。
  const plainModel = new SigningProxyModel({
    policy: topo.policy,
    verifyBinding: autoApproveVerifier,
    directory: null,
  });
  const handles = submitChain(plainModel, bindings);
  const outcomes = await settleHandles(handles);
  assert.equal(outcomes[3].ok, false);
  assert.equal(outcomes[3].error.code, ERROR_CODES.POLICY_DENIED);
  assert.match(outcomes[3].error.message, /终点主机公钥标识不匹配/);

  // 带目录的模型：提交时策略校验先于目录新鲜度检查，同样以 POLICY_DENIED 拒绝；
  // 即便策略恰好放行，目录也会对未登记 keyId 抛出 KEY_NOT_ACTIVE。
  const handled2 = submitChain(model, bindings);
  const outcomes2 = await settleHandles(handled2);
  assert.equal(outcomes2[3].ok, false);
  assert.equal(outcomes2[3].error.code, ERROR_CODES.POLICY_DENIED);
  await assertRejectsCode(
    t,
    model.sign({ sessionId: topo.leafSessionId, purpose: 'maintenance.release', payload: {} }),
    ERROR_CODES.POLICY_DENIED,
  );
});

test('策略边界：起点主机公钥标识与策略 from.keyId 不符时在第二跳被拒', async () => {
  const topo = buildTopology();
  const plainModel = new SigningProxyModel({
    policy: topo.policy,
    verifyBinding: autoApproveVerifier,
    directory: null, // 避免未知 keyId 被目录新鲜度检查先行拦截
  });

  const bindings = topo.bindings.map((b) => ({ ...b }));
  bindings[0] = { ...bindings[0], hostKeyId: 'key-wrong-maintenance' };

  const handles = submitChain(plainModel, bindings);
  const outcomes = await settleHandles(handles);
  assert.equal(outcomes[0].ok, true); // 根节点自身无入跳
  assert.equal(outcomes[1].ok, false);
  assert.equal(outcomes[1].error.code, ERROR_CODES.POLICY_DENIED);
  assert.match(outcomes[1].error.message, /起点主机公钥标识不匹配/);
});

test('用途边界：末跳未列的请求用途不得签名，错误中带回允许清单', async (t) => {
  const { model, topology: topo } = createModel();
  await settleHandles(submitChain(model, topo.bindings));

  const error = await assertRejectsCode(
    t,
    model.sign({
      sessionId: topo.leafSessionId,
      purpose: 'maintenance.exploit-blocked',
      payload: { cmd: 'rm -rf /' },
    }),
    ERROR_CODES.PURPOSE_NOT_ALLOWED,
  );
  assert.deepEqual(error.details.allowedPurposes, topo.allowedPurposes);
  assert.equal(error.details.purpose, 'maintenance.exploit-blocked');
});

test('目的地约束：显式 destinationKeyId 必须等于链尾主机公钥标识', async (t) => {
  const { model, topology: topo } = createModel();
  await settleHandles(submitChain(model, topo.bindings));

  await assertRejectsCode(
    t,
    model.sign({
      sessionId: topo.leafSessionId,
      purpose: 'maintenance.release',
      payload: {},
      destinationKeyId: topo.p2.keyId, // 误指二级代理而非签名端点
    }),
    ERROR_CODES.DESTINATION_MISMATCH,
  );

  const att = await model.sign({
    sessionId: topo.leafSessionId,
    purpose: 'maintenance.release',
    payload: {},
    destinationKeyId: topo.signer.keyId,
  });
  assert.equal(verifyAttestation(att, topo.signer.publicKey), true);
});

test('入参边界：结构缺失、重复编号、乱序提交父会话均同步抛错', (t) => {
  const { model, topology: topo } = createModel();

  assert.throws(
    () => model.submitBinding({ ...topo.bindings[0], sessionId: '' }),
    (e) => e.code === ERROR_CODES.VALIDATION,
  );
  assert.throws(
    () => model.submitBinding({ ...topo.bindings[0], hostKeyId: '' }),
    (e) => e.code === ERROR_CODES.VALIDATION,
  );
  assert.throws(
    () => model.submitBinding({ ...topo.bindings[0], remoteUser: null }),
    (e) => e.code === ERROR_CODES.VALIDATION,
  );
  assert.throws(
    () => model.submitBinding(null),
    (e) => e.code === ERROR_CODES.VALIDATION,
  );

  // 子会话先于父会话提交 -> UNKNOWN_PARENT（强制依次建立）。
  assert.throws(
    () => model.submitBinding(topo.bindings[1]),
    (e) => e.code === ERROR_CODES.UNKNOWN_PARENT,
  );

  // 正常提交根后，重复 sessionId -> DUPLICATE_SESSION。
  model.submitBinding(topo.bindings[0]);
  assert.throws(
    () => model.submitBinding({ ...topo.bindings[0], alias: 'again' }),
    (e) => e.code === ERROR_CODES.DUPLICATE_SESSION,
  );

  // 签名引用不存在的会话。
  return assertRejectsCode(
    t,
    model.sign({ sessionId: 'does-not-exist', purpose: 'maintenance.release', payload: {} }),
    ERROR_CODES.UNKNOWN_SESSION,
  );
});

test('策略构造边界：空 hops、缺账号、末跳缺 purposes 均拒绝', () => {
  assert.throws(
    () => new SigningProxyModel({ policy: { hops: [] }, verifyBinding: autoApproveVerifier }),
    /hops 必须是非空数组/,
  );
  assert.throws(
    () =>
      new SigningProxyModel({
        policy: {
          hops: [
            { from: { keyId: 'k1' }, to: { keyId: 'k2' }, accounts: [] },
          ],
        },
        verifyBinding: autoApproveVerifier,
      }),
    /accounts 必须是非空字符串数组/,
  );
  assert.throws(
    () =>
      new SigningProxyModel({
        policy: {
          hops: [
            { from: { keyId: 'k1' }, to: { keyId: 'k2' }, accounts: ['u'] },
          ],
        },
        verifyBinding: autoApproveVerifier,
      }),
    /末跳 .* 必须声明 purposes/,
  );
  assert.throws(
    () => new SigningProxyModel({ policy: topoPolicy(), verifyBinding: null }),
    /verifyBinding/,
  );
});

function topoPolicy() {
  return {
    hops: [
      { from: { keyId: 'k1' }, to: { keyId: 'k2' }, accounts: ['u'], purposes: ['p'] },
    ],
  };
}

test('自定义 signer 回调会被使用，且收到规范化消息与链路视图', async () => {
  const calls = [];
  const { model, topology: topo } = createModel({
    signer: async (ctx) => {
      calls.push(ctx);
      return 'synthetic-signature-' + ctx.attestation.purpose;
    },
  });
  await settleHandles(submitChain(model, topo.bindings));
  const att = await model.sign({
    sessionId: topo.leafSessionId,
    purpose: 'maintenance.diagnose',
    payload: { x: 1 },
  });
  assert.equal(att.signature, 'synthetic-signature-maintenance.diagnose');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].message, att.signedMessage);
  assert.equal(calls[0].chain.length, 4);
  assert.equal(calls[0].attestation.signerKeyId, topo.signer.keyId);
});

test('canonicalJson 对对象键顺序不敏感，负载哈希稳定', () => {
  const a = { b: 2, a: { y: 2, x: 1 }, list: [1, { d: 4, c: 3 }] };
  const b = { a: { x: 1, y: 2 }, list: [1, { c: 3, d: 4 }], b: 2 };
  assert.equal(canonicalJson(a), canonicalJson(b));
  assert.equal(sha256Hex(canonicalJson(a)), sha256Hex(canonicalJson(b)));
});
