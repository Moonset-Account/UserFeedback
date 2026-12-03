// 快速示例：用本地合成数据演示“两级代理 + 乱序验证回包 + 早来的末跳请求”。
// 运行：node examples/quickstart.mjs
// 不访问网络、不读取任何凭据；所有密钥均为进程内生成的 Ed25519 合成密钥。

import {
  HostDirectory,
  SigningProxyModel,
  generateHostKeyPair,
  verifyAttestation,
} from '../src/index.js';

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function gate() {
  let resolve;
  const promise = new Promise((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

// 1) 四台合成主机：维护机 M、一级代理 P1、二级代理 P2、签名端点 S（密钥所有者）。
const M = generateHostKeyPair('maintenance');
const P1 = generateHostKeyPair('proxy-1');
const P2 = generateHostKeyPair('proxy-2');
const S = generateHostKeyPair('signer');

const directory = new HostDirectory();
directory.register({ keyPair: M, alias: '维护机' });
directory.register({ keyPair: P1, alias: '一级代理' });
directory.register({ keyPair: P2, alias: '二级代理' });
directory.register({ keyPair: S, alias: '签名端点' });

// 2) 密钥所有者策略：每跳允许的起止公钥标识与账号；末跳另列可签用途。
const policy = {
  hops: [
    { id: 'M->P1', from: { keyId: M.keyId }, to: { keyId: P1.keyId }, accounts: ['maint-op'] },
    { id: 'P1->P2', from: { keyId: P1.keyId }, to: { keyId: P2.keyId }, accounts: ['p1-svc'] },
    {
      id: 'P2->S',
      from: { keyId: P2.keyId },
      to: { keyId: S.keyId },
      accounts: ['p2-svc'],
      purposes: ['maintenance.release'],
    },
  ],
};

// 3) 测试提供的验证回调：每个绑定一个 gate，回包顺序由本脚本掌控。
const gates = new Map();
const verifyBinding = (binding) => {
  const g = gate();
  gates.set(binding.sessionId, g);
  return g.promise;
};

const model = new SigningProxyModel({ policy, directory, verifyBinding });

// 4) 调用方按“依次建立”的顺序提交 4 个会话绑定（父会话链接）。
const bindings = [
  { sessionId: 'demo-s0', parentSessionId: null, hostKeyId: M.keyId, remoteUser: 'maint-op', alias: '维护机' },
  { sessionId: 'demo-s1', parentSessionId: 'demo-s0', hostKeyId: P1.keyId, remoteUser: 'maint-op', alias: '一级代理' },
  { sessionId: 'demo-s2', parentSessionId: 'demo-s1', hostKeyId: P2.keyId, remoteUser: 'p1-svc', alias: '二级代理' },
  { sessionId: 'demo-s3', parentSessionId: 'demo-s2', hostKeyId: S.keyId, remoteUser: 'p2-svc', alias: '签名端点' },
];
for (const b of bindings) model.submitBinding(b);

// 5) 末跳签名请求“早来”：此时所有验证回包都还没送达。
const signing = model.sign({
  sessionId: 'demo-s3',
  purpose: 'maintenance.release',
  payload: { ticket: 'DEMO-001', action: 'release' },
  nonce: 'demo-nonce',
});
await sleep(20);
const earlyState = await Promise.race([
  signing.then(() => 'already-signed'),
  sleep(20).then(() => 'waiting'),
]);
console.log('[1] 早来的末跳请求状态:', earlyState, '（模型正在等待全部绑定确认）');

// 6) 验证回包乱序送达：末跳 -> 二级代理 -> 维护机 -> 一级代理。
for (const [id, verdict] of [
  ['demo-s3', { ok: true }],
  ['demo-s2', true],
  ['demo-s0', { ok: true }],
  ['demo-s1', true],
]) {
  gates.get(id).resolve(verdict);
  await sleep(5);
  console.log(`[2] 验证回包送达: ${id} ->`, JSON.stringify(verdict));
}

const attestation = await signing;
const ok = verifyAttestation(attestation, S.publicKey);
console.log('[3] 签名已产生，末跳 Ed25519 验签:', ok);
console.log('[4] 签名制品:', {
  purpose: attestation.purpose,
  signerKeyId: attestation.signerKeyId,
  chainDigest: attestation.chainDigest.slice(0, 24) + '…',
  signature: attestation.signature.slice(0, 32) + '…',
});

// 7) 断开一级代理 demo-s1：其后代 demo-s2/demo-s3 立即失去签名资格。
model.disconnect('demo-s1', { reason: '示例：一级代理断开' });
try {
  await model.sign({ sessionId: 'demo-s3', purpose: 'maintenance.release', payload: {} });
  console.log('[5] 错误：断链后竟然仍可签名');
  process.exitCode = 1;
} catch (error) {
  console.log('[5] 断开中转后新签名被拒绝:', error.code, '-', error.message);
  console.log('[6] 后代状态:', {
    'demo-s1': model.getBinding('demo-s1').status,
    'demo-s2': model.getBinding('demo-s2').status,
    'demo-s3': model.getBinding('demo-s3').status,
    'demo-s0(祖先不受影响)': model.getBinding('demo-s0').status,
  });
}
