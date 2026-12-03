# 目的地受限的签名代理模型

一个零第三方依赖、纯 Node.js（实测 **Node.js v24.15.0**，ESM）实现的授权模型：
维护机经**两级代理**访问签名端点时，调用方提交一条按**父会话**依次链接的
**会话绑定链**；模型依据密钥所有者下发的逐跳策略（允许的起止主机公钥标识、
账号，以及末跳可签用途）和测试提供的异步验证回调，决定是否产出签名。

核心保证：

- 授权身份锚点是**当前主机公钥标识**（公钥的 SPKI SHA-256 指纹），不是显示别名；
- 验证回包可以**乱序到达**，早到的末跳签名请求会等待链上**所有必要绑定**确认；
- 任一中转绑定断开/验证失败，其**整棵后代子树**立即失去签名资格；
- 主机**显示别名改名**不影响既有授权；**底层公钥轮换**后旧链失效，必须用新
  `keyId` 重新建立整条链（密钥所有者同步更新策略）；
- 签名使用 Node 内置 `node:crypto` 的 **Ed25519**，签名制品携带负载哈希与
  完整链路摘要，可用末跳公钥独立验签。

---

## 1. 建模约定（题面到代码的映射）

### 1.1 两级代理拓扑

```
维护机 M          一级代理 P1        二级代理 P2         签名端点 S（密钥所有者）
 keyM        ──►   keyP1       ──►    keyP2       ──►      keyS
  B0 根绑定         B1 绑定             B2 绑定             B3 末跳绑定
 session s0        session s1          session s2          session s3（签名请求的叶子）
 parent=null       parent=s0           parent=s1           parent=s2
 remoteUser        remoteUser          remoteUser          remoteUser
 =maint-op         =maint-op           =p1-svc             =p2-svc
                   （M 在 P1 上的       （P1 在 P2 上的      （P2 在 S 上的
                    远端账号）           服务账号）           服务账号）
```

绑定节点数 = 策略跳数 + 1（根维护机会话 + 每一跳的终点绑定）。第 `i` 条策略跳
（0 基）校验相邻节点 `B_i → B_{i+1}`：

| 策略字段 | 匹配的绑定字段 | 含义 |
| --- | --- | --- |
| `hop.from.keyId` | `B_i.hostKeyId` | 该跳**起点主机**公钥标识 |
| `hop.to.keyId` | `B_{i+1}.hostKeyId` | 该跳**终点主机**公钥标识 |
| `hop.accounts[]` | `B_{i+1}.remoteUser` | 终点会话上的**远端账号**必须在允许清单内 |
| `lastHop.purposes[]` | `sign({ purpose })` | 仅末跳声明；签名用途必须在清单内 |

> 别名 `alias` 只是绑定上的展示标签 / 目录中的可变显示名，**不参与任何授权判断**。

### 1.2 会话绑定（提交给 `submitBinding`）

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `sessionId` | 是 | **一次性会话编号**，全模型唯一；重复提交抛 `DUPLICATE_SESSION` |
| `parentSessionId` | 是（根为 `null`） | **父会话**编号；父绑定必须已提交，否则同步抛 `UNKNOWN_PARENT`（强制“依次建立”） |
| `hostKeyId` | 是 | **当前主机公钥标识**，授权身份锚点 |
| `remoteUser` | 是 | **远端用户/账号** |
| `alias` | 否 | 主机显示别名，仅用于展示 |

### 1.3 验证回调（由测试/验证方提供）

```js
verifyBinding(bindingSnapshot, context) =>
  boolean | { ok: boolean, reason?: string } | Promise<boolean | { ok, reason? }>
```

- 模型在 `submitBinding` 时**同步调用**回调一次，随后不等待其结果即可继续提交；
- 回调返回的 Promise 何时 resolve、以何种顺序 resolve 完全由测试控制，
  因此可以模拟“验证回包乱序送达”；
- `true` 或 `{ ok: true }` 视为确认；`false` / `{ ok: false }` 视为验证拒绝
  （`VERIFICATION_REJECTED`）；回调抛错或 reject 记为 `VERIFICATION_FAILED`。

### 1.4 绑定状态机与断链传播

```
submit ─► pending ──验证通过──► confirmed ──disconnect(或祖先断链)──► broken
            │                           │
            └──策略/密钥/验证失败──► rejected ──后代子树全部 ──► broken
```

- `disconnect(sessionId, { reason })` 把该节点及其**所有后代**（支持分叉树）
  置为 `broken`，返回受影响的 sessionId 列表；
- 任一节点 `rejected/broken` 时，其已存在的后代会被级联标记；之后才提交的
  后代在祖先检查处直接失格；
- 节点终结后迟到的验证回包会被忽略，不能“复活”链路；
- `sign()` 等待链上全部绑定的验证结论：全部 `confirmed` 才继续；任一失败/断开
  立即以对应 `SigningProxyError` 拒绝。已确认后、签名检查前被断开的竞态也由
  状态兜底检查覆盖。

### 1.5 签名制品

`sign()` 返回（并冻结）：

```js
{
  format: 'dst-restricted-signing-proxy/1',
  purpose,                 // 已通过末跳用途白名单
  payload,                 // 原始负载
  payloadHash,             // sha256(canonicalJson(payload))
  chain: [ ...绑定快照... ], // 根 -> 叶
  chainDigest,             // sha256(canonicalJson(chain))
  signerKeyId,             // 链尾主机 keyId（默认即末跳签名端点公钥标识）
  issuedAt, nonce,
  signature,               // Ed25519 over canonical(签名字段)，base64
  signedMessage,           // 被签名的规范化消息
}
```

用 `verifyAttestation(attestation, signerPublicKey)` 即可独立验签
（测试中使用进程内合成的 Ed25519 公钥）。

---

## 2. 公开 API

### `SigningProxyModel`

```js
import { SigningProxyModel } from './src/index.js';

const model = new SigningProxyModel({
  policy,            // 必填，密钥所有者策略（见下）
  verifyBinding,     // 必填，(binding, { model }) => verdict | Promise<verdict>
  directory,         // 可选，HostDirectory：别名展示 + 公钥轮换新鲜度 + 默认签名私钥
  signer,            // 可选，自定义签名器 ({ message, attestation, chain, leaf, directory }) => string
  clock,             // 可选，() => Date | string，注入时间
});
```

| 方法/属性 | 说明 |
| --- | --- |
| `model.submitBinding(input)` | 提交一个绑定，返回 `BindingHandle`；结构错误同步抛 `SigningProxyError` |
| `model.sign({ sessionId, purpose, payload?, destinationKeyId?, nonce? })` | 面向链尾会话请求签名；等待全链确认并完成全部授权校验后返回签名制品 |
| `model.disconnect(sessionId, reason?)` | 断开中转绑定并级联取消所有后代资格，返回 `{ sessionId, reason, affected[] }` |
| `model.getBinding(sessionId)` | 单个绑定的公开状态快照（不存在返回 `null`） |
| `model.getChain(leafSessionId)` | 根→叶绑定快照数组 |
| `model.describeChain(leafSessionId)` | 链视图，额外带目录 `currentAlias` 与 `keyActive` |
| `model.waitForChain(leafSessionId)` | 等待全链确认，返回快照；失败抛错误码 |
| `model.setPolicy(policy)` | 密钥所有者更新策略（如公钥轮换后下发新 keyId） |
| `model.policy` | 当前规范化策略的深拷贝 |

`BindingHandle`：`{ sessionId, status, ready: Promise<快照>, snapshot(), disconnect(reason?) }`。
`ready` 在确认时 resolve 快照，在失败/断开时 reject `SigningProxyError`。

### 策略对象

```js
const policy = {
  version: 1,
  hops: [
    { id: 'M->P1', from: { keyId: 'key-…' }, to: { keyId: 'key-…' }, accounts: ['maint-op'] },
    { id: 'P1->P2', from: { keyId: 'key-…' }, to: { keyId: 'key-…' }, accounts: ['p1-svc'] },
    {
      id: 'P2->S',
      from: { keyId: 'key-…' },
      to: { keyId: 'key-…' },
      accounts: ['p2-svc'],
      purposes: ['maintenance.release', 'maintenance.diagnose'], // 仅末跳必填
    },
  ],
};
```

构造时校验：`hops` 非空；每跳 `from.keyId/to.keyId` 为非空字符串、
`accounts` 为非空字符串数组；**末跳必须声明非空 `purposes`**。

### `HostDirectory`（本地合成主机目录）

| 方法 | 说明 |
| --- | --- |
| `directory.register({ keyPair?, publicKey?, privateKey?, keyId?, alias? })` | 登记主机当前公钥（可传 `generateHostKeyPair()` 的结果） |
| `directory.rename(keyId, alias)` | **只改显示别名**，keyId/公钥不变 |
| `directory.rotate(oldKeyId, { alias? })` | 生成新 Ed25519 密钥与新 keyId；旧 keyId 置 `active=false`、`supersededBy=新keyId`；返回 `{ previous, current }` |
| `directory.isActiveKey(keyId)` / `has(keyId)` / `get(keyId)` / `describe(keyId)` | 查询 |
| `directory.aliasOf(keyId)` / `getPublicKey(keyId)` / `getPrivateKey(keyId)` | 取别名/密钥材料 |

### 其他导出

`createSigningProxy(options)`（工厂）、`SigningProxyError`、`ERROR_CODES`、
`normalizePolicy`、`evaluateHop`、`generateHostKeyPair`、`keyIdFromPublicKey`、
`canonicalJson`、`sha256Hex`、`signMessage`、`verifyMessage`、
`verifyAttestation`、`attestationSignedMessage`。

错误码（`error.code`）：`VALIDATION_ERROR`、`DUPLICATE_SESSION`、`UNKNOWN_PARENT`、
`UNKNOWN_SESSION`、`POLICY_DENIED`、`PURPOSE_NOT_ALLOWED`、`CHAIN_BROKEN`、
`VERIFICATION_REJECTED`、`VERIFICATION_FAILED`、`KEY_NOT_ACTIVE`、
`DESTINATION_MISMATCH`、`SIGNING_FAILED`。

---

## 3. 快速开始

完整可运行示例见 [`examples/quickstart.mjs`](examples/quickstart.mjs)
（乱序回包 + 早请求等待 + 断链传播，约 60 行有效逻辑）。最小骨架：

```js
import { SigningProxyModel, HostDirectory, generateHostKeyPair, verifyAttestation } from './src/index.js';

const signerKey = generateHostKeyPair('signer');
const directory = new HostDirectory();
directory.register({ keyPair: signerKey, alias: '签名端点' });

const model = new SigningProxyModel({
  policy: { hops: [ /* …每跳 from/to keyId、accounts；末跳加 purposes */ ] },
  directory,
  verifyBinding: async (binding) => true, // 测试中可换成可控时序的 gate
});

model.submitBinding({ sessionId: 's0', parentSessionId: null, hostKeyId: maintKey.keyId, remoteUser: 'maint-op' });
// …按序提交 s1/s2/s3（parentSessionId 指向上一个 sessionId）…

const att = await model.sign({ sessionId: 's3', purpose: 'maintenance.release', payload: { ticket: 'T-1' } });
console.log(verifyAttestation(att, signerKey.publicKey)); // true
```

---

## 4. 运行方法

环境：Node.js **v24.15.0**（`package.json` 声明 `engines.node >=24`）。
**零依赖**，不需要 `npm install`，全程不联网。

```bash
# 题面指定命令（在本工作区根目录执行）
node --test tests/*.test.mjs

# 或使用 npm 脚本（等价）
npm test

# 带内置覆盖率
node --test --experimental-test-coverage tests/*.test.mjs

# 运行端到端示例
node examples/quickstart.mjs
```

测试文件：

- `tests/signing-proxy.test.mjs` — 正常签名/验签、策略三要素、用途白名单、
  目的地约束、入参与策略构造边界、自定义签名器、规范化哈希；
- `tests/chain-lifecycle.test.mjs` — 乱序回包、早请求等待、验证拒绝连坐与
  迟到回包忽略、显式断开在途/确认后、树形分叉、回调异常、`waitForChain`；
- `tests/identity.test.mjs` — 别名改名免授权、公钥轮换后旧链失格与重建链、
  轮换隔离性；
- `tests/helpers.mjs` — 合成两级代理拓扑、可控 gate 验证器、断言工具
  （不匹配 `*.test.mjs`，不会被测试命令当作测试文件）。

---

## 5. 验证范围与题面要求对照

以下每条均有**实际执行的断言**覆盖（`node:test` + `node:assert/strict`），
而非仅设计说明：

| 题面要求 | 覆盖用例（文件） | 实测点 |
| --- | --- | --- |
| 维护机经两级代理请求签名 | `signing-proxy.test.mjs`「正常场景…可验签制品」 | 4 节点链、3 跳策略；Ed25519 签名用末跳公钥验证 `true`，用 P1/P2/M 公钥验证 `false` |
| 绑定含父会话、当前主机公钥标识、远端用户、一次性会话编号 | 「正常场景」+ `chain-lifecycle`「乱序验证回包…」 | 回调收到的快照含四要素；链摘要逐字段比对 |
| 调用方依次建立绑定 | 「入参边界…乱序提交父会话均同步抛错」 | 子先于父提交抛 `UNKNOWN_PARENT`；重复编号抛 `DUPLICATE_SESSION` |
| 验证回调由测试提供 | 全部异步用例 | `scriptedVerifier` 每绑定一个可控 gate；自动通过/`false`/抛错/ reject 四种回调形态 |
| 回包乱序送达 | `chain-lifecycle`「乱序验证回包…等待全部确认」 | 按 B3→B1→B2→B0  resolve；每个阶段断言早到的 `sign` 仍 `pending`，最后才出签名 |
| 密钥所有者为每跳指定允许起止主机与账号 | 「策略边界：终点账号…」「…to.keyId…」「…from.keyId…」 | 错账号/错终点 key/错起点 key 均 `POLICY_DENIED`，错误详情含 expected/actual |
| 末跳另列可签请求用途 | 「用途边界…」+ 「另一个用途 diagnose」 | 未列用途 `PURPOSE_NOT_ALLOWED` 且回带允许清单；两个白名单用途均成功 |
| 某个中转绑定断开，后代不再有签名资格 | 「显式断开…在途…」「确认并签名后断开…」「树形链路…两个分支」 | `affected` 精确为子树；pending/confirmed 节点均转 `broken`；在途与新 `sign` 均 `CHAIN_BROKEN`；分叉两分支同时失格 |
| 验证失败的级联与迟到回包 | 「乱序回包中中转…拒绝…迟到回包不能复活」「回调抛异常或返回 false…」 | 后代状态 `broken`；晚到的 `ok` 被忽略；`VERIFICATION_REJECTED/FAILED` 正确 |
| 显示别名改变无需重新授权 | `identity.test.mjs`「显示别名改变…」 | `rename` 后 `keyId/keyActive` 不变，同一链不重新提交即再次签名并验签通过 |
| 底层公钥变更要重新建链 | `identity.test.mjs`「底层公钥变更…重建链后恢复」 | 轮换后旧链 `KEY_NOT_ACTIVE`；更新策略中所有引用旧 keyId 的跳规则；新编号链用新 keyId 提交后签名成功；旧链仍被拒 |
| 目的地受限 | 「目的地约束…destinationKeyId」 | 显式指向 P2 抛 `DESTINATION_MISMATCH`；指向链尾 S 成功 |
| 交错/边界健壮性 | 全部文件 | 空字段、`null` 绑定、空 `hops`、缺 accounts、末跳缺 purposes、未知会话、自定义 signer、键序无关哈希 |

### 实测结果（本工作区真实执行）

- 命令：`node --test tests/*.test.mjs`（Node v24.15.0，macOS Darwin）
- 结果：**tests 22 / pass 22 / fail 0 / skipped 0**，退出码 0；
  无 unhandled rejection / 警告输出。
- 覆盖率（`--experimental-test-coverage`）：`src` 行覆盖 **90.81%**、
  分支 83.15%、函数 90.72%；未覆盖行主要是构造器防御分支与自定义签名器
  缺密钥等错误路径。
- `node examples/quickstart.mjs` 实测输出要点：早请求在回包前为 `waiting`；
  乱序回包按 `demo-s3 → demo-s2 → demo-s0 → demo-s1` 送达；最终
  「末跳 Ed25519 验签: true」；断开 `demo-s1` 后新签名返回
  `CHAIN_BROKEN`，`demo-s2/demo-s3` 为 `broken`，祖先 `demo-s0` 仍 `confirmed`。

> 复核说明：以上数字来自本会话中对当前工作区的实际命令执行；测试断言全部
> 通过才记录为通过。若在其他环境复跑，以你本地 `node --test` 的输出为准。

---

## 6. 安全与实现边界

- 本项目是题面规定的**授权/状态机防御模型**：只做绑定校验、策略匹配、
  链路资格判定与签名编排；不包含、也不会生成任何利用、入侵、攻击或规避载荷。
- 所有密钥与主机数据均为测试进程内**本地合成**的 Ed25519 密钥；不读取凭据、
  不联网访问真实目标、不上传任何材料、不安装依赖。
- 模型默认签名器仅用 `HostDirectory` 中由测试登记的合成私钥；生产化时应把
  `verifyBinding` 与 `signer` 替换为真实的验证服务与 KMS/签名服务，
  策略与状态机部分可直接复用。
- 设计取舍：断链/轮换只撤销**新签名**资格；已经产出并验签通过的历史签名
  不被追溯作废（其真实性由签名制品与链路摘要固定）。
