// 测试专用合成数据与工具：两级代理拓扑（维护机 -> 一级代理 -> 二级代理 -> 签名端点）。
// 所有密钥均为本机 Ed25519 合成密钥，不涉及任何真实目标或凭据。

import assert from 'node:assert/strict';

import {
  HostDirectory,
  SigningProxyModel,
  generateHostKeyPair,
} from '../src/index.js';

/** 可控时序的 deferred。 */
export function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

/** 让微任务/定时器落地的小等待。 */
export const tick = (ms = 12) =>
  new Promise((resolve) => setTimeout(resolve, ms));

/**
 * 观察一个 promise 在等待 ms 后的结算状态。
 * @returns {Promise<{state:'pending'|'fulfilled'|'rejected', value?:any, error?:any}>}
 */
export async function settlement(promise, waitMs = 12) {
  const result = { state: 'pending' };
  promise.then(
    (value) => {
      result.state = 'fulfilled';
      result.value = value;
    },
    (error) => {
      result.state = 'rejected';
      result.error = error;
    },
  );
  await tick(waitMs);
  return result;
}

/**
 * 构造标准两级代理拓扑。
 *
 * 绑定链（4 个节点 = 根维护机会话 + 3 跳终点绑定）：
 *   B0 s-maint-1  维护机 M        keyM
 *   B1 s-p1-2     一级代理 P1     keyP1   （hop0: M -> P1，账号 maint-op）
 *   B2 s-p2-3     二级代理 P2     keyP2   （hop1: P1 -> P2，账号 p1-svc）
 *   B3 s-sign-4   签名端点 S      keyS    （hop2: P2 -> S，账号 p2-svc，用途白名单）
 */
export function buildTopology() {
  const maint = generateHostKeyPair('maintenance-machine');
  const p1 = generateHostKeyPair('proxy-level-1');
  const p2 = generateHostKeyPair('proxy-level-2');
  const signer = generateHostKeyPair('signing-endpoint');

  const directory = new HostDirectory();
  directory.register({ keyPair: maint, alias: '维护机' });
  directory.register({ keyPair: p1, alias: '一级代理' });
  directory.register({ keyPair: p2, alias: '二级代理' });
  directory.register({ keyPair: signer, alias: '签名端点' });

  const policy = {
    version: 1,
    hops: [
      {
        id: 'hop-maint-to-p1',
        from: { keyId: maint.keyId },
        to: { keyId: p1.keyId },
        accounts: ['maint-op'],
      },
      {
        id: 'hop-p1-to-p2',
        from: { keyId: p1.keyId },
        to: { keyId: p2.keyId },
        accounts: ['p1-svc'],
      },
      {
        id: 'hop-p2-to-signer',
        from: { keyId: p2.keyId },
        to: { keyId: signer.keyId },
        accounts: ['p2-svc'],
        purposes: ['maintenance.release', 'maintenance.diagnose'],
      },
    ],
  };

  const bindings = [
    {
      sessionId: 's-maint-1',
      parentSessionId: null,
      hostKeyId: maint.keyId,
      remoteUser: 'maint-op',
      alias: '维护机',
    },
    {
      sessionId: 's-p1-2',
      parentSessionId: 's-maint-1',
      hostKeyId: p1.keyId,
      remoteUser: 'maint-op',
      alias: '一级代理',
    },
    {
      sessionId: 's-p2-3',
      parentSessionId: 's-p1-2',
      hostKeyId: p2.keyId,
      remoteUser: 'p1-svc',
      alias: '二级代理',
    },
    {
      sessionId: 's-sign-4',
      parentSessionId: 's-p2-3',
      hostKeyId: signer.keyId,
      remoteUser: 'p2-svc',
      alias: '签名端点',
    },
  ];

  return {
    maint,
    p1,
    p2,
    signer,
    directory,
    policy,
    bindings,
    leafSessionId: 's-sign-4',
    sessions: {
      maint: 's-maint-1',
      p1: 's-p1-2',
      p2: 's-p2-3',
      signer: 's-sign-4',
    },
    allowedPurposes: ['maintenance.release', 'maintenance.diagnose'],
  };
}

/** 立即通过的验证回调。 */
export const autoApproveVerifier = async () => true;

/**
 * 脚本化验证回调：每个绑定对应一个 gate，测试可按任意顺序 resolve/reject，
 * 精确模拟“验证回包乱序送达”。
 */
export function scriptedVerifier() {
  /** @type {Map<string, ReturnType<typeof deferred>>} */
  const gates = new Map();
  /** @type {Array<object>} 记录回调收到的绑定快照 */
  const calls = [];

  function verifyBinding(binding) {
    calls.push(binding);
    const gate = deferred();
    gates.set(binding.sessionId, gate);
    return gate.promise;
  }

  return { gates, calls, verifyBinding };
}

/**
 * 创建模型；默认使用标准拓扑目录与自动通过验证器。
 * @param {object} [options]
 */
export function createModel(options = {}) {
  const topology = options.topology ?? buildTopology();
  const verifyBinding = options.verifyBinding ?? autoApproveVerifier;
  const model = new SigningProxyModel({
    policy: options.policy ?? topology.policy,
    directory: options.directory === undefined ? topology.directory : options.directory,
    verifyBinding,
    signer: options.signer,
    clock: options.clock,
  });
  return { model, topology };
}

/** 依次提交整条链（提交顺序即绑定数组顺序），返回 handle 数组。 */
export function submitChain(model, bindings) {
  const handles = bindings.map((binding) => model.submitBinding(binding));
  // 兜底处理器：测试主要通过 settleHandles / model.sign 断言结果，
  // 这里避免被丢弃的 handle.ready 派生 Promise 触发 unhandledRejection。
  for (const handle of handles) {
    handle.ready.catch(() => {});
  }
  return handles;
}

/** 等待所有 handle 落定（失败不抛出，返回各自结果由调用方断言）。 */
export async function settleHandles(handles) {
  return Promise.all(
    handles.map((handle) =>
      handle.ready.then(
        (snapshot) => ({ ok: true, snapshot }),
        (error) => ({ ok: false, error }),
      ),
    ),
  );
}

/** 断言一个 rejection 携带指定错误码。t 参数仅为与测试回调签名保持一致而保留。 */
export async function assertRejectsCode(_t, promise, code, extraCheck) {
  const error = await promise.then(
    () => null,
    (caught) => caught,
  );
  assert.ok(error, `期望 Promise 以 ${code} 拒绝，但它兑现了`);
  assert.equal(error?.name, 'SigningProxyError');
  assert.equal(
    error?.code,
    code,
    `错误码应为 ${code}，实际 ${error?.code}（${error?.message}）`,
  );
  if (extraCheck) extraCheck(error);
  return error;
}
