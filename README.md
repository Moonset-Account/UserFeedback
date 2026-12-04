# 密钥托管平台 · 离线密钥迁移规划与回放库（migration_lib）

在一组**离线设备**之间迁移密钥对象时，最终设备必须能够证实：该对象
**自生成以来一直敏感**，且**从未被允许明文导出**。本仓库实现题面要求的
迁移规划与回放库，纯 Python 3.11 标准库，无第三方依赖、不联网、不读取
任何凭据。

> 安全边界：库内所有密码学构件都是**本地合成的 HMAC-SHA256 完整性 MAC**
> （确定性规范化编码 + 本地密钥环），用于离线合成数据上的防御性逻辑验证，
> 不是生产级 PKI / KMS。故障注入仅出现在 `tests/` 与 `examples/demo.py`
> 中，用于构造“应被拒绝”的负向用例；库本体只实现题面规定的防御性判断，
> 不包含任何利用、入侵、攻击或规避载荷。

---

## 1. 题面要求与实现对照

| 题面要求 | 实现位置 | 关键行为 |
| --- | --- | --- |
| 输入原对象当前权限 + 两项历史证明 | `model.KeyObject`、`model.HistoricalProof`、`proofs.issue_required_proofs` | 两项证明固定为 `sensitive_since_creation` 与 `no_plaintext_export`，绑定 `(name, version)`，带 HMAC |
| 输入设备可信域 | `model.Device`、`model.TrustDomain`、`model.TrustRegistry` | 设备属于可信域；同域默认互认，跨域须显式登记对称互认对 |
| 输入各封装通道允许的用途与接收模板 | `model.WrapChannel` | `allowed_usages`、`recipient_templates`、`cost`、通道封套密钥标识 |
| 复制只能收紧权限 | `planner.plan_migration`、`replay.ReplayVerifier` | 每跳用途 = 跳前用途 ∩ 通道允许用途；回放独立检查 `carried ⊆ previous`，放宽即 `PERMISSION_WIDENED` |
| 普通导入即使把标记设为敏感也丢失历史证明 | `replay.ReplayVerifier` | `ImportKind.ORDINARY` 一跳必然产生 `HISTORY_PROOF_CHAIN_BROKEN`；`replica.sensitive=True` 不能挽救 |
| 只有双方互认且封套绑定源对象、版本、模板的受信导入能继承 | `envelope.Envelope`、`replay.ReplayVerifier` | 封套显式绑定 `source_name/source_version/template_id` 并带 MAC；继承以重算的互认+三绑定+MAC+落地状态为准，不采信记录自称 |
| 兼容目标应用用途且总代价最低的迁移链 | `planner.plan_migration` | 状态 `(设备, 收紧后用途集合)` 上的 Dijkstra，准则 `(总代价, 跳数)`；丢掉必需用途的边直接剪枝 |
| 逐跳列出可证属性 | `PlannedHop.provable_attributes`、`HopAttestation.provable_attributes`、`MigrationCredential.hop_claims` | 规划给出“应证属性”，回放给出“逐项核验结果”，凭证嵌入逐跳声明并签名 |
| 旧封套重放不能签凭证 | `replay.ReplayLedger` + 签发闸门 | 封套 id/nonce 台账 + 哈希链；已消费封套再次出现 → `ENVELOPE_REPLAYED`/`NONCE_REUSED` |
| 同名不同版本不能签凭证 | 回放绑定检查 | `source_version` 与链上当前版本不符 → `VERSION_MISMATCH`（名称不符 → `NAME_MISMATCH`） |
| 中途收紧掉必需用途不能签凭证 | 规划剪枝 + 回放检查 | 每跳检查 `required_usages ⊆ carried`，丢失 → `REQUIRED_USAGE_DROPPED` |
| 以上任一情形不得签出最终迁移凭证 | `credential.MigrationAuthority.issue_credential` | 报告存在任何拒绝项即抛 `CredentialRefused`（携带全部结构化原因）；只有全通过才签发 HMAC 凭证 |

---

## 2. 目录结构

```
workspace/
├── migration_lib/            # 库本体（仅标准库）
│   ├── __init__.py           # 公开 API 导出
│   ├── errors.py             # 异常：NoFeasibleChain / CredentialRefused ...
│   ├── codec.py              # 确定性规范化 JSON + SHA-256
│   ├── model.py              # 领域模型、拒绝码、信任注册表、密钥环
│   ├── proofs.py             # 两项历史证明的签发/校验
│   ├── envelope.py           # 封套、导入记录、迁移链、ChainBuilder
│   ├── planner.py            # MigrationRequest / plan_migration（Dijkstra）
│   ├── replay.py             # ReplayLedger / ReplayVerifier / ReplayReport
│   ├── credential.py         # MigrationAuthority / MigrationCredential
│   └── synthetic.py           # build_default_world / build_world_with_topology
├── tests/
│   ├── support.py            # 测试引导 + 定制世界 + 故障注入工具
│   ├── test_planner.py       # 规划最优性（与暴力枚举对拍）与约束边界
│   ├── test_replay.py        # 回放校验、重放、绑定、收紧、证明、哈希链
│   ├── test_credential.py    # 凭证签发/MAC/拒签矩阵/零跳
│   ├── test_scenarios.py     # 题面端到端与交错故障
│   └── test_demo_script.py   # 子进程实际运行 examples/demo.py
├── examples/
│   └── demo.py               # 可运行的合成数据全流程演示
├── docs/
│   ├── demo_output.txt       # 本次实测的 demo 完整输出（证据）
│   └── unittest_output.txt   # 本次实测的 unittest 完整输出（证据）
├── requirements.txt          # 说明：无需第三方依赖
└── README.md
```

---

## 3. 运行方法

环境：**Python 3.11.6**（本机 `/usr/local/bin/python3` 实测版本），无需安装依赖。

在仓库根目录执行题面指定命令：

```bash
python3 -m unittest discover -s tests -v
```

本次实测结果（完整输出见 `docs/unittest_output.txt`）：

```
Ran 46 tests in 0.137s

OK
```

46 个测试全部通过，进程退出码为 0。也可以单独运行某个测试文件：

```bash
python3 tests/test_planner.py -v
python3 -m unittest discover -s tests -p "test_replay.py" -v
```

运行端到端合成演示（正常链 + A–E 故障/交错场景，输出见 `docs/demo_output.txt`）：

```bash
python3 examples/demo.py
```

---

## 4. 快速上手

```python
import migration_lib as ml

# 1) 构造本地合成世界：5 台设备、4 个可信域互认对、6 条通道、确定性密钥
world = ml.build_default_world()

# 2) 输入：原对象当前权限 + 两项历史证明（build_source 自动签发）、
#    目标设备、目标应用必需用途
request = world.build_request(
    target_device_id="dev-target",
    required_usages=frozenset({ml.Usage.SIGN, ml.Usage.DECRYPT}),
)

# 3) 规划：最低总代价、兼容必需用途、全部跳均为可继承证明的受信链
plan = ml.plan_migration(request)
assert plan.feasible, plan.diagnostics
print(plan.total_cost)                                   # 6
print([(h.seq, h.from_device_id, h.to_device_id, h.channel_id)
       for h in plan.hops])
# [(1, 'dev-origin', 'dev-relay-a', 'ch-transit-shuttle'),
#  (2, 'dev-relay-a', 'dev-relay-b', 'ch-transit-shuttle'),
#  (3, 'dev-relay-b', 'dev-target', 'ch-fast')]

# 4) 把规划物化为带 MAC 与哈希链的封套迁移链
chain = plan.materialize(world.build_builder())

# 5) 回放 + 签发最终凭证
authority = world.build_authority()
report = authority.replay(chain)
assert report.ok, report.codes()

credential = authority.issue_credential(chain)
assert authority.verify_credential(credential)
print(credential.credential_id, credential.proof_kinds)
```

对一条有问题的链，签发会抛出携带全部拒绝原因的异常：

```python
from migration_lib import CredentialRefused, RefusalCode

try:
    authority.issue_credential(bad_chain)
except CredentialRefused as exc:
    for refusal in exc.refusals:
        print(refusal.code.value, refusal.seq, refusal.message)
    # 例如：VERSION_MISMATCH / REQUIRED_USAGE_DROPPED / ENVELOPE_REPLAYED
```

### 自定义世界

```python
world = ml.build_world_with_topology(
    domains=[("da", "域 A"), ("db", "域 B")],
    mutual_pairs=[("da", "db")],                      # 不登记则不可受信迁移
    devices=[
        ml.Device("dev-a", "da", "tpl-a", "源"),
        ml.Device("dev-b", "db", "tpl-b", "目标"),
    ],
    channels=[
        ml.WrapChannel(
            channel_id="ch-main",
            allowed_usages=frozenset({"sign", "decrypt"}),
            recipient_templates=frozenset({"tpl-b"}),
            cost=3,
            seal_key_id="seal:ch-main",               # 密钥环自动登记合成密钥
        ),
    ],
    proof_issuer="auth-toy", issuer_key=b"toy-issuer-key",
)
source = world.build_source(holder_device_id="dev-a")  # 含两项合法证明
request = ml.MigrationRequest(
    source=source,
    target_device_id="dev-b",
    required_usages=frozenset({"sign", "decrypt"}),
    devices=world.devices, channels=world.channels, trust=world.trust,
    proof_keyring=world.keyring,
)
plan = ml.plan_migration(request)
```

---

## 5. 公开 API 参考

### 5.1 领域模型（`migration_lib.model`）

| API | 说明 |
| --- | --- |
| `Usage.SIGN / DECRYPT / WRAP / DERIVE / EXPORT_PLAINTEXT` | 内置用途字符串常量；用途集合可扩展自定义字符串 |
| `PROOF_SENSITIVE_SINCE_CREATION`、`PROOF_NO_PLAINTEXT_EXPORT`、`REQUIRED_PROOF_KINDS` | 两项历史证明的种类常量 |
| `ObjectRef(name, version)` | 密钥对象稳定身份 `名称@版本` |
| `HistoricalProof(proof_id, kind, subject_name, subject_version, issuer, issued_at, statement, mac)` | 历史证明（不可变） |
| `KeyObject(name, version, sensitive, usages, holder_device_id, proofs)` | 被迁移密钥对象；`usages` 为当前权限，`proofs` 为附着的两项证明 |
| `RecipientTemplate(template_id, label, domain_id)` | 接收模板 |
| `Device(device_id, domain_id, template_id, label)` | 离线设备 |
| `TrustDomain(domain_id, label)` | 设备可信域 |
| `TrustRegistry(domains=(), mutual_pairs=())` | `add_mutual(a,b)` 对称登记；`is_mutual(d1,d2)`（同域为真）；`mutually_recognize_devices(d1,d2)` |
| `WrapChannel(channel_id, allowed_usages, recipient_templates, cost, label, seal_key_id)` | 封装通道策略；`accepts_template(t)`、`allows_usage(u)`；`cost<0` 直接报错 |
| `KeyRing({key_id: bytes\|str})` | 本地合成密钥环；`put/get/__contains__` |
| `RefusalCode(str, Enum)` | 全部结构化拒绝码（见 5.5） |
| `GENESIS_HASH` | 哈希链链首摘要 |
| `ImportKind.TRUSTED / ORDINARY` | 导入方式 |

### 5.2 证明（`migration_lib.proofs`）

- `issue_historical_proof(*, proof_id, kind, subject_name, subject_version, issuer, key, issued_at, statement=None) -> HistoricalProof`
- `issue_required_proofs(*, name, version, issuer, key, issued_at=...) -> (敏感证明, 无明文导出证明)`
- `verify_historical_proof(proof, key) -> bool`（`hmac.compare_digest` 常量时间比较）
- `verify_proof_against_ring(proof, keyring) -> bool`（按 `proof.issuer` 取钥）

### 5.3 封套与链（`migration_lib.envelope`）

- `Envelope`（不可变）字段：`envelope_id, nonce, seq, channel_id, from_device_id, to_device_id, source_name, source_version, template_id, carried_usages, sensitive, prev_hash, created_at, mac`；方法 `unsigned_payload()`、`to_dict()`。
- `seal_envelope(envelope, key) -> Envelope`：计算并填入 HMAC-SHA256。
- `verify_envelope_mac(envelope, key) -> bool`。
- `envelope_digest(envelope) -> str`：含 MAC 的完整 SHA-256 摘要，用于下一跳 `prev_hash`。
- `ImportStep(seq, envelope, import_kind, replica, received_proofs, recorded_at)`：一跳的封套 + 接收方导入结果。
- `MigrationChain(chain_id, source, target_device_id, required_usages, steps, created_at)`。
- `ChainBuilder(keyring, channels)`：`build_chain(..., hops, ...)`；通常通过 `plan.materialize(builder)` 使用。规划跳生成的是**受信导入**记录：落地副本保持 `(name, version)` 与 `sensitive=True`，用途为封套携带集合，两项证明逐字继承。

### 5.4 规划（`migration_lib.planner`）

- `MigrationRequest(source, target_device_id, required_usages, devices, channels, trust, source_device_id=None, chain_id=..., created_at=..., proof_keyring=None)`。
  - `source_device_id` 缺省取 `source.holder_device_id`。
  - 提供 `proof_keyring` 时规划阶段即校验证明 MAC；回放阶段会独立再校验。
- `plan_migration(request) -> MigrationPlan`：**不抛“无链”异常**，不可行时返回 `feasible=False` 与 `diagnostics`。
- `MigrationPlan`：`feasible, hops, total_cost, min_cost, diagnostics, source_ref`；`require_feasible()`（不可行抛 `NoFeasibleChain`）、`materialize(builder)`、`hops_as_table()`。
- `PlannedHop`：`seq, from_device_id, to_device_id, channel_id, template_id, carried_usages, cost, provable_attributes`。

规划算法要点：状态 `(device_id, frozenset(usages))`；候选边要求互认、接收模板在通道集合内、`U' = U ∩ channel.allowed_usages` 覆盖 `required_usages`；Dijkstra 以 `(cost, hop_count)` 为最优准则，堆中带确定性递增 tie-break；同代价取跳数更少者。默认世界的最优解经测试中的**暴力枚举全部简单路径 × 通道序列对拍**确认。

### 5.5 回放与凭证（`migration_lib.replay` / `migration_lib.credential`）

- `ReplayLedger(seen_envelope_ids=..., seen_nonces=...)`：`check(envelope) -> list[Refusal]`（只读）、`record(envelope)`、`commit_chain(chain)`、`snapshot()` / `from_snapshot()`（台账序列化）。
- `ReplayVerifier(*, trust, keyring, devices, channels, ledger=None)`：`verify(chain) -> ReplayReport`。校验项见第 6 节。
- `ReplayReport`：`ok, credential_eligible, hops, refusals, source_ref, final_device_id, final_usages, verified_proof_ids, required_usages`；`codes() -> list[str]`、`has_code(code)`、`to_dict()`（JSON 可序列化）。
- `HopAttestation`：单跳全部布尔检查 `checks`、`proofs_inherited`、`refusal_codes`、`provable_attributes`（含 `verified_claims`/`failed_claims`）。
- `Refusal(code: RefusalCode, message, seq, envelope_id, details)`。
- `MigrationAuthority(*, authority_id, signing_key, trust, keyring, devices, channels, ledger=None, issued_at=...)`：
  - `replay(chain) -> ReplayReport`（只读，不消费台账）；
  - `issue_credential(chain) -> MigrationCredential`：回放不通过抛 `CredentialRefused(refusals)`；通过后把链上封套登记进台账并签发凭证；
  - `verify_credential(credential) -> bool`（HMAC 常量时间比较）；
  - 属性 `ledger` 可与外部 `ReplayLedger` 共享。
- `MigrationCredential`：含凭证 id、链 id、权威 id、目标设备、对象 `(name, version)`、必需/最终用途、已验证证明 id 与种类、**逐跳声明 `hop_claims`**、签发时间与 MAC；`to_dict()`。

拒绝码（`RefusalCode`）分组：

- 完整性/格式：`ENVELOPE_MAC_INVALID`、`ENVELOPE_UNKNOWN_CHANNEL`、`ENVELOPE_UNKNOWN_SEAL_KEY`、`ENVELOPE_MALFORMED`
- 重放/链序：`ENVELOPE_REPLAYED`、`NONCE_REUSED`、`SEQUENCE_MISMATCH`、`PREV_HASH_MISMATCH`
- 三绑定/模板：`NAME_MISMATCH`、`VERSION_MISMATCH`、`TEMPLATE_MISMATCH`、`TEMPLATE_NOT_ACCEPTED_BY_CHANNEL`、`RECIPIENT_DEVICE_UNKNOWN`、`SOURCE_DEVICE_UNKNOWN`
- 信任：`TRUST_NOT_MUTUAL`
- 权限：`USAGE_NOT_ALLOWED_BY_CHANNEL`、`PERMISSION_WIDENED`、`REQUIRED_USAGE_DROPPED`、`SENSITIVITY_DOWNGRADED`、`IMPORT_STATE_MISMATCH`
- 历史证明：`PROOF_KIND_MISSING`、`PROOF_MAC_INVALID`、`PROOF_SUBJECT_MISMATCH`、`PROOF_STATEMENT_INVALID`、`PROOF_CONTRADICTION`、`PROOF_INHERITANCE_MISMATCH`、`HISTORY_PROOF_CHAIN_BROKEN`、`ORDINARY_IMPORT_CLAIMS_PROOFS`
- 源对象/链：`SOURCE_NOT_SENSITIVE`、`CHAIN_EMPTY`、`UNKNOWN`

异常：`MigrationError`（基类）、`NoFeasibleChain`、`CredentialRefused`（携带 `.refusals`）、`ReplayError`。

### 5.6 合成数据（`migration_lib.synthetic`）

- `build_default_world() -> SyntheticWorld`：固定拓扑（见下）、确定性密钥与两项证明，返回的 `SyntheticWorld` 提供 `build_source()`、`build_request()`、`build_builder()`、`build_authority(ledger=None)`。
- `build_world_with_topology(domains=..., mutual_pairs=..., devices=..., channels=..., proof_issuer=..., issuer_key=...)`：测试/自定义场景用。

默认合成拓扑（代价单位为合成代价点）：

```
dom-origin          dom-transit-a        dom-transit-b        dom-target
dev-origin  ──互认── dev-relay-a ──互认── dev-relay-b ──互认── dev-target
tpl-origin-hsm       tpl-transit         tpl-transit         tpl-target-app
                                                             dev-isolated
dom-isolated / tpl-legacy-hsm（无任何互认边）
```

通道：`ch-fast`(代价4, 主用途全集, 三个主模板)、`ch-secure`(9, 被 ch-fast 支配)、`ch-narrow-sign`(2, 仅 sign，保不住 decrypt 被剪枝)、`ch-transit-shuttle`(1, 主用途全集但只收 `tpl-transit`)、`ch-target-drop`(6, 仅 sign/decrypt, 只收 `tpl-target-app`)、`ch-legacy-broad`(5, 含 `export_plaintext` 策略与全部模板；源权限不含该用途，交集后不会携带)。

默认请求 `{sign, decrypt}` 下的最优链为：

```
dev-origin --ch-transit-shuttle(1)--> dev-relay-a
dev-relay-a --ch-transit-shuttle(1)--> dev-relay-b
dev-relay-b --ch-fast(4)------------> dev-target
总代价 6，3 跳
```

---

## 6. 回放判定规则（逐跳）

`ReplayVerifier.verify` 对每一跳**独立重算**并收集全部拒绝（不因首个错误中断，因此交错故障可在一份报告中同时暴露）：

1. 序号与链上位置连续；封套引用的通道、收发设备在册；
2. 用通道登记密钥校验封套 HMAC；
3. 三绑定：`source_name == 链上对象名`、`source_version == 链上版本`、`template_id == 接收设备注册模板`，且模板在通道允许集合内；
4. 收发设备可信域 `TrustRegistry.is_mutual` 为真；
5. 防重放：共享台账命中封套 id/nonce，或本链内 id/nonce 重复；
6. `prev_hash` 与前一封套完整摘要衔接（哈希链）；
7. 用途：`carried ⊆ channel.allowed_usages`（通道策略）、`carried ⊆ 跳前用途`（只收紧，放宽即拒）、`required_usages ⊆ carried`（必需用途全程保留）；
8. 封套与落地副本 `sensitive` 均为真；落地对象的身份/用途/持有设备与封套一致；
9. 证明继承：
   - 记录为 `trusted` 且上述互认/绑定/MAC/状态全部成立 → 落地副本必须**逐字**持有源对象的两项证明（id/kind/主体/MAC 一致），否则 `PROOF_INHERITANCE_MISMATCH` + `HISTORY_PROOF_CHAIN_BROKEN`；
   - 记录为 `trusted` 但条件不成立 → 直接 `HISTORY_PROOF_CHAIN_BROKEN`；
   - 记录为 `ordinary` → 即使 `replica.sensitive=True`，证明继承必然中断（若普通导入反而携带证明，追加 `ORDINARY_IMPORT_CLAIMS_PROOFS`）；
10. 链级：源对象 `sensitive=True`、当前权限不含 `export_plaintext`（与无明文导出证明矛盾）、两项证明种类齐备且 MAC/主体/声明有效；末跳接收设备等于链声明目标。

`issue_credential` 仅在 `report.ok` 时：登记台账 → 构造含逐跳声明的凭证 → 用权威密钥签名。任何拒绝都抛 `CredentialRefused`，且**失败尝试不消费台账**（后续合法链仍可签发，有测试断言）。

---

## 7. 验证范围与实测证据

### 7.1 自动化测试（46 个，全部通过）

运行命令：`python3 -m unittest discover -s tests -v`（Python 3.11.6，退出码 0）。
完整逐用例输出：`docs/unittest_output.txt`。

| 测试模块 | 覆盖内容 |
| --- | --- |
| `tests/test_planner.py`（14） | 默认世界期望最优链与代价 6；**与暴力枚举所有简单路径×通道序列对拍最优**；确定性；零跳；隔离域不可达；直连最便宜兼容通道胜出；必需用途无通道覆盖→不可行；窄通道剪掉必需用途；模板不匹配时改选匹配通道；无互认→不可行；多跳比直连便宜；缺两项证明→不可行；含 `export_plaintext` 权限与证明矛盾；证明主体版本不符在规划期拦截 |
| `tests/test_replay.py`（17） | 正常链 16 项逐跳检查全过、证明继承与报告序列化；普通导入 `sensitive=True` 仍断证明链；同链二次签发=旧封套重放；台账预消费命中；台账快照往返；同名不同版本（合法重封套）拒签且无 MAC 误报；名称不符；篡改绑定不重算→MAC 失败+模板不符；合法 MAC 但未知模板；中途丢 `decrypt`；权限放宽；通道策略违规；互认撤销；证明 MAC 篡改；未知通道；哈希链断裂 |
| `tests/test_credential.py`（9） | 凭证字段/逐跳声明/双证明种类；JSON 自描述；凭证篡改后 MAC 校验失败、原凭证仍有效；拒签不消费台账且原链随后可签；零跳凭证；题面三类拒签矩阵 + 普通导入拒签 |
| `tests/test_scenarios.py`（5） | 默认世界完整叙事；四类规定失败模式在默认 3 跳链上逐一拦截；三故障同链交错全部上报（含 `PREV_HASH_MISMATCH`）；共享台账下重放+版本不符交错；`sensitive` 标记不能替代历史证明 |
| `tests/test_demo_script.py`（1） | 以子进程真实运行 `examples/demo.py`，断言退出码 0 且输出包含代价 6、凭证 id、四类拒绝码与交错断言标志 |

### 7.2 演示脚本实测

`python3 examples/demo.py` 的完整真实输出保存于 `docs/demo_output.txt`，覆盖：

- 正常规划（3 跳 / 代价 6）、逐跳可证属性与继承证明；
- 正常回放 `ok=True`，每跳 16 项声明全部验证通过；凭证签发且 MAC 校验为 `True`；
- 场景 A 旧封套重放 → `ENVELOPE_REPLAYED`/`NONCE_REUSED` 拒绝签出；
- 场景 B 同名不同版本 → `VERSION_MISMATCH`（连带证明链断裂与哈希链不衔接）；
- 场景 C 第 3 跳收紧丢失 `decrypt` → `REQUIRED_USAGE_DROPPED`；
- 场景 D 普通导入且 `sensitive=True`、继承证明数 0 → `HISTORY_PROOF_CHAIN_BROKEN`；
- 场景 E 重放台账命中与版本不符在同一报告中同时被捕获（9 条拒绝、5 个去重码）。

### 7.3 未覆盖 / 如实说明

- 未使用真实非对称密码学或真实 KMS/HSM；HMAC 密钥为合成字节串，不构成生产安全保证；
- 未进行网络/真实设备联调（题面为离线设备场景，全部使用本地合成数据）；
- 未做大规模性能基准（图为小规模设备/通道目录，Dijkstra 状态数为 `设备数 × 用途子集数`，用途集合为平台内置少量字符串）；
- 未安装任何依赖、未访问网络、未读取工作区外凭据；所有验证均在当前题目工作区内完成。

---

## 8. 设计说明与扩展点

- **版本语义**：迁移复制保持对象稳定身份 `(name, version)`，封套绑定的是“被复制的源对象版本”；因此旧版本封套挪用至新版本链即触发 `VERSION_MISMATCH`。若未来需要“每次导入产生新版本”的语义，可在 `ImportStep` 增加 `replica_version` 并在链上推进 `expected_ref`，回放框架已按“链上当前引用”逐跳比对，改动集中在状态推进处。
- **代价模型**：当前为整数通道代价求和；`WrapChannel.cost` 可替换为任意可加权重，Dijkstra 无需改动（`cost` 字段类型可放宽为 `int|float`）。
- **防重放台账**：`ReplayLedger` 提供快照序列化，可对接持久化存储以模拟跨进程/跨会话的防重放表；签发成功才提交。
- **证明体系**：`KeyRing` + HMAC 是合成占位；替换为真实签名验证时，只需让 `verify_historical_proof`/`verify_envelope_mac` 背后的校验器接受对应公钥，规划与回放的判定流程不变。
