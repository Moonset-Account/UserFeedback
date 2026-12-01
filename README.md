# offline_accumulator —— 合成素数代表累加器的离线回执验证与见证就地更新库

面向题面场景的纯 Python（标准库）离线验证库：门禁只持有自己的成员编号与旧版成员见证，
在目录变更回执（可能颠倒、重复、分叉）到达后，验证回执的两条累加方程、按链排序/去重/
拒接分叉，并为仍在册成员用「旧见证 + 回执」换出新见证；对被撤销成员停用凭据；重新登记
使用互异的新素数代表。所有验证均可用「逐版完整名单」小样预言机（oracle）逐值对照。

- Python：3.11.6（仅使用标准库：`hashlib` / `hmac` / `json` / `dataclasses` / `unittest` 等）
- 无第三方依赖、无网络访问、不安装任何包
- 测试：`python3 -m unittest discover -s tests -v` → **53 个用例全部通过（OK）**
- 演示：`python3 demo.py` → 端到端场景全部断言通过

> 安全边界：模数、底数、素数代表与 HMAC 签名均为**本地合成的小整数教学参数**。
> HMAC-SHA256 只是「登记机构已签名回执」的合成完整性/真实性占位，不是生产签名方案；
> 小参数也不提供任何真实密码学安全强度。本库只实现题面规定的防御性校验逻辑，
> 不包含、也不生成任何利用或攻击载荷。

---

## 1. 数学模型

设合成小整数模数 `n = 1_000_001`（= 101 × 9901），可逆底数 `g = 7`（`gcd(7, n) = 1`；
也支持任意满足 `gcd(g,n)=1` 的参数，测试另覆盖 `n=1_000_003, g=2`）。

某版本目录的互异素数代表集合为 `R = {r₁,…,r_k}`，全体代表乘积 `P = ∏ r_i`：

- 版本累加值：`A = g^P mod n`
- 成员 `i` 的见证（去掉自己的代表）：`W_i = g^(P / r_i) mod n`
- 成员校验：`W_i ^ r_i ≡ A (mod n)`

变更回执 `Receipt` 含六个被签名字段：`prev_version`（前版本）、`version`（后版本，
约定连续整数 `version = prev_version + 1`， genesis 为 v0）、`deleted`（删除代表元组）、
`added`（新增代表元组）、`intermediate`（删除后的中间累加值 `M`）、`final`（最终值 `N`），
外加合成 HMAC 签名 `signature` 与内容哈希 `id`。

设删除乘积 `D = ∏ deleted`、新增乘积 `A₊ = ∏ added`（空集乘积为 1）。库按题面顺序校验：

1. **删除检查**：`M ^ D ≡ old_acc (mod n)` —— 中间值的删除乘积次幂恰为旧值；
2. **新增检查**：`M ^ A₊ ≡ final (mod n)` —— 中间值的新增乘积次幂得到终值；
3. **空删除特例**：`deleted` 为空时强制 `M == old_acc`（字面相等，而非仅一次幂关系）。

任一校验失败抛 `ReceiptEquationError`；签名失败抛 `SignatureError`；结构非法抛
`ReceiptFormatError`；同一前序版本出现两份不同回执抛 `ReceiptConflictError`。

### 1.1 仍在册成员的见证换发（关键构造）

门禁没有完整名单，也无法对模 n 开方。设成员自己的素数为 `r`（不在删除集中，故
`gcd(D, r)=1`），旧见证 `W = g^(P/r)`，回执中间值 `M = g^(P/D)`，新乘积
`P' = P·A₊/D`，目标新见证 `W' = g^(P'/r)`。

取 Bezout 系数 `α, β` 满足 `α·D + β·r = A₊`，其中 `0 ≤ α < r`
（`α = A₊·D⁻¹ mod r`，`β = (A₊ − αD)/r`，`β` 可为负，负指数通过模逆计算），则

```
W' = W^α · M^β (mod n)
```

其指数恰为 `α·P/r + β·P/D = P/(D·r)·(αD + βr) = P·A₊/(D·r) = P'/r`。
换发后库还会强制执行后置断言 `W'^r ≡ final`，不一致即报错。该公式只依赖
旧见证、自己的代表（由成员编号经公开的 `PrimeRegistry` 解析或直接传入）与回执字段。

---

## 2. 目录结构

```
workspace/
├── offline_accumulator/            # 公开库（仅标准库）
│   ├── __init__.py                 # 公开 API 统一导出
│   ├── errors.py                   # 异常类型层次
│   ├── mathcore.py                 # 累加/见证算术、两条方程、Bezout 换发
│   ├── receipt.py                  # Receipt、规范 JSON、HMAC 合成签名、形状校验
│   ├── registry.py                 # 登记机构素数分配（全局互异、不复用）
│   ├── authority.py                # DirectoryAuthority：逐版完整名单 + 签发回执/见证（测试预言机）
│   ├── ledger.py                   # ReceiptLedger：排序缓冲/去重/分叉拒接/链上锚点
│   ├── wallet.py                   # MemberWallet：ACTIVE/REVOKED 状态机、过期回执防护、重新登记
│   └── gate.py                     # OfflineGate：ledger + wallet 的门禁门面
├── tests/
│   ├── __init__.py
│   ├── test_mathcore.py            # 14 例：原语、模型、方程、60 组随机换发对照预言机
│   ├── test_receipt.py             # 13 例：规范编码、HMAC、篡改、形状规则
│   ├── test_ledger.py              # 10 例：有序/颠倒/重复/待决/分叉/坏签名/坏方程
│   ├── test_roster_oracle_e2e.py   #  8 例：3 删 3 加三种类成员、撤销重放、重新登记、洗牌长链
│   └── test_boundaries.py           #  8 例：空删/空增/零变更/全删/中途锚点/登记规则/异参数
├── demo.py                         # 可运行的端到端演示（含全部关键断言）
├── .gitignore
└── README.md
```

---

## 3. 公开 API

包名 `offline_accumulator`，所有符号从 `offline_accumulator` 顶层导出。

### 3.1 算术层 `offline_accumulator.mathcore`

| API | 说明 |
|---|---|
| `product(values) -> int` | 精确整数乘积，空集为 1 |
| `is_prime(n) -> bool` | 小素数试除判定 |
| `mod_inverse(a, m) -> int` | 扩展欧几里得求逆，不互素抛 `ValueError` |
| `pow_mod_signed(base, exp, mod) -> int` | 支持负指数的模幂（底数须可逆） |
| `accumulator_value(base, reps, mod) -> int` | `base ^ product(reps) mod mod` |
| `witness_value(base, reps, self_rep, mod) -> int` | 去掉 `self_rep` 的成员见证 |
| `check_member_witness(w, r, acc, mod) -> bool` | `w^r == acc` |
| `verify_receipt_equations(old, mid, final, deleted, added, mod)` | 按题面顺序校验两条方程与空删除相等性，失败抛 `ReceiptEquationError` |
| `renew_member_witness(*, old_witness, self_representative, deleted, added, intermediate, final_accumulator, modulus) -> int` | Bezout 换发新见证并做终值后置校验；自身代表被删时抛错 |
| `DEFAULT_MODULUS = 1_000_001`、`DEFAULT_BASE = 7` | 合成默认参数 |

### 3.2 回执与签名 `offline_accumulator.receipt`

- `Receipt(prev_version, version, deleted: tuple[int,...], added: tuple[int,...], intermediate, final, signature="")`
  - 只读冻结数据类；`receipt.id` 为六个签名字段规范 JSON 的 SHA-256（内容 id，用于去重）；
  - `receipt.canonical() -> bytes`；`receipt.verify_signature(key=DEFAULT_RA_KEY) -> bool`；
  - `receipt.require_valid_signature(key)` 失败抛 `SignatureError`。
- `build_receipt(prev_version, version, deleted, added, intermediate, final, signing_key=DEFAULT_RA_KEY, *, sort_representatives=True) -> Receipt`
  计算并附带合成 HMAC-SHA256 签名（代表默认排序以保证规范）。
- `validate_receipt_shape(receipt, modulus=DEFAULT_MODULUS)`：版本连续递增、
  代表均为互异素数、删/加不交、累加值为规范残差、签名非空；违例抛 `ReceiptFormatError`。
- `canonical_bytes(receipt_or_mapping)`、`receipt_identifier(...)`、`DEFAULT_RA_KEY`。

### 3.3 登记机构 `offline_accumulator.registry.PrimeRegistry`

- `PrimeRegistry()`；`prime_generator()` 无限素数流。
- `assign(member_id, prime=None) -> int`：登记/重新登记，显式素数必须为素数且从未使用，
  否则抛 `RegistryError`；不传素数则自动分配下一个未用素数。
- `reregister(member_id, prime=None)`：语义上的重新登记，必拿新代表。
- `representative(member_id) -> int`（当前在册代表）、`active_members()`、
  `used_primes()`（所有曾分配素数，全局不复用）、`history[member_id]`（该成员历次代表）、
  `is_fresh(prime)`。

### 3.4 签发侧（测试/演示预言机）`offline_accumulator.authority.DirectoryAuthority`

```python
DirectoryAuthority(*, modulus=1_000_001, base=7, signing_key=DEFAULT_RA_KEY, registry=None)
auth.genesis({"alice": 2, "bob": 3, "carol": 5})      # v0 完整名单，返回 A0
auth.roster_at(version)                                # {member_id: prime} 逐版完整名单
auth.accumulator_at(version)                          # 该版累加值
auth.representative_of(member_id, version)
auth.witness_for(member_id, version)                  # 机构签发的该版见证（预言机期望值）
auth.change(prev_version, *, delete=["carol"],
            add={"frank": 13, "grace": None})         # 生成并签名下一版回执；None=自动分配素数
```

`change` 会校验被删成员确在旧名单、新增成员不在旧名单（回归成员须走删除后重新登记），
计算 `intermediate`/`final`，签名，并发布新的逐版名单与累加值。

### 3.5 回执日志 `offline_accumulator.ledger.ReceiptLedger`

```python
ReceiptLedger(*, modulus=DEFAULT_MODULUS, initial_version=0,
              initial_accumulator=A0, verify_key=DEFAULT_RA_KEY,
              verify_signatures=True)
result = ledger.ingest(receipt)
# result.status: IngestStatus.APPLIED / DUPLICATE / PENDING
# result.applied: 本次调用新提交的回执（含被冲刷的待决链），按链序
ledger.applied                 # 已提交回执（链序）
ledger.canonical_chain()       # tuple[Receipt]
ledger.acc_at_version[v]       # 各锚点累加值
ledger.head_version / head_accumulator
ledger.seen_ids / applied_ids / committed_successor / pending
ledger.conflicts               # list[ConflictRecord]（分叉记录）
ledger.rejected                # 被拒回执
ledger.reverify_chain()        # 对已提交链重跑全部方程
```

语义：先形状→签名→内容 id 去重；前驱版本未锚定时进入 `pending`，锚点出现后按链冲刷
（一次提交可级联解锁整条颠倒链）；同一前驱已有不同已提交后继时立即抛
`ReceiptConflictError` 并记录 `conflicts`，**不提交第二份、不混接任何字段**；
待决组内出现两份不同回执同样记冲突且不自动选择。坏签名/坏方程分别抛
`SignatureError` / `ReceiptEquationError`。

### 3.6 成员钱包与门禁门面

```python
# 低层钱包
MemberWallet.legacy(member_id, representative, witness, *, version=0, modulus=...)
wallet.apply_receipt(receipt) -> WalletTransition
# transition.kind ∈ {"renewed","revoked","stale","inactive"}
wallet.is_active / wallet.verify_against(accumulator)
wallet.reregister(new_representative, new_witness, version)   # 仅 REVOKED 可用，且新素数≠旧素数

# 推荐门面：每个门禁一个 OfflineGate（内含独立 ledger + wallet）
gate = OfflineGate(member_id="alice", witness=w0,
                   start_accumulator=A0, representative=2,   # 或传 registry=... 解析当前代表
                   start_version=0, modulus=..., verify_key=...)
delivery = gate.receive(receipt)          # 验证+入账+按链序推进钱包；分叉等异常直接上抛
delivery.status                           # IngestStatus
delivery.transitions                      # list[WalletTransition]
gate.verify_current_credential()         # 当前见证对 ledger 头值的校验
gate.reregister(23, w_new, registry=auth.registry)  # 新见证先对当前头值验真，再绑定登记处赋值
```

状态机要点：

- 回执不含本成员代表（或仅增/删他人）且版本连续 → `renewed`，见证被 Bezout 换发；
- 本成员代表出现在 `deleted` → `revoked`，状态置 `REVOKED` 并**丢弃见证**；
- 已 `REVOKED` 后任何回执（含迟到的旧回执、重复回执、后续版本回执）只返回 `inactive`，
  绝不复活；
- 活跃钱包收到 `version <= 当前版本` 的旧回执 → `stale`，状态与见证不变；
- 回到 `ACTIVE` 的唯一路径是 `reregister`：全新素数 + 机构在当前版本签发的新见证，
  门面对新见证做累加验真并与 `PrimeRegistry` 当前赋值绑定。

### 3.7 异常层次

`AccumulatorError` → `ReceiptFormatError` / `SignatureError` /
`ReceiptEquationError` / `ReceiptConflictError`（带 `.conflict`）/
`StaleCredentialError` / `CredentialRevokedError` / `RegistryError`。

---

## 4. 运行方法

在本工作区根目录（含 `offline_accumulator/` 与 `tests/` 的目录）执行：

```bash
python3 --version          # 实测 Python 3.11.6
python3 -m unittest discover -s tests -v
python3 demo.py            # 可选：观看带打印的端到端走查
```

也可从根目录用默认发现（已含 `tests/__init__.py`）：

```bash
python3 -m unittest discover -v
```

测试不依赖 pytest 或任何第三方包；`python3 -I -m unittest discover -s tests`
（隔离模式）同样全部通过。

### 最小用法片段

```python
from offline_accumulator import DirectoryAuthority, OfflineGate

auth = DirectoryAuthority()
A0 = auth.genesis({"alice": 2, "bob": 3, "carol": 5})
w_alice = auth.witness_for("alice", 0)

# 一份同时删 1 人、加 2 人的已签名回执
receipt = auth.change(0, delete=["carol"], add={"frank": 13, "grace": 17})

gate = OfflineGate(member_id="alice", witness=w_alice,
                   start_accumulator=A0, representative=2)
delivery = gate.receive(receipt)
print(delivery.transitions[0].kind)          # "renewed"
assert gate.verify_current_credential()
assert gate.credential.witness == auth.witness_for("alice", 1)  # 与完整名单预言机一致
```

---

## 5. 验证范围与实测证据

以下结果均来自本次工作区中**实际执行**的命令与断言（非推断）：

| 验证面 | 测试/脚本 | 实测结果 |
|---|---|---|
| 全量单测（题面指定命令） | `python3 -m unittest discover -s tests -v` | `Ran 53 tests ... OK`，53 个 `... ok`，0 failure / 0 error |
| 隔离模式 | `python3 -I -m unittest discover -s tests` | `Ran 53 tests ... OK` |
| 默认发现 | `python3 -m unittest discover -v` | `Ran 53 tests ... OK` |
| 全部源码/测试/演示字节码编译 | `python3 -m py_compile ...` | `COMPILE_OK` |
| 端到端演示 | `python3 demo.py` | 打印 `ALL DEMO CHECKS PASSED` |

53 个用例按文件分布：`test_mathcore.py` 14、`test_receipt.py` 13、`test_ledger.py` 10、
`test_roster_oracle_e2e.py` 8、`test_boundaries.py` 8。

对照题面要求的具体覆盖：

1. **正常模型**：默认 `n=1_000_001, g=7` 与备选 `n=1_000_003, g=2` 下，
   累加值等于 `g^全体代表乘积`，每个成员见证去掉自己代表后 `W^r == A`。
2. **两条方程与顺序**：`test_equations_accept_many_delta_shapes` 覆盖
   纯增、纯删、3 删 3 加、全删、零变更等形状；删除/新增方程被篡改、残差越界、
   空删除中间值不等于旧值均被拒（`test_mathcore.py`、`test_boundaries.py`）。
3. **空删除特例**：权威生成的纯增回执满足 `intermediate == old`；
   即使回执签名合法，只要空删除下中间值被改写，台账仍以 `ReceiptEquationError` 拒绝。
4. **一次同时删加数人（题面核心小样对照）**：v0 名单 alice=2/bob=3/carol=5/dave=7/erin=11，
   单份回执同时删除 carol/dave/erin（5,7,11）并新增 frank=13/grace=17/heidi=19。
   - 老成员 alice、bob 的换发见证与 `DirectoryAuthority` 逐版完整名单直接算出的
     预言机见证**逐整数相等**，且对 A1 验真通过；
   - 新成员 frank/grace/heidi 的机构见证对 A1 验真并等于完整名单预言机；
   - 退场成员 carol/dave/erin 的旧见证仍匹配 A0 但对 A1 全部失败，carol 门禁转为
     `REVOKED` 且见证被丢弃。
5. **换发公式的强度**：`test_renewal_matches_oracle_on_random_transitions`
   用固定随机种子做 60 组随机名单/删加（含两种模数），对每个幸存成员断言 Bezout
   换发结果 == 完整名单预言机；另有手算的负 β 边界案例（删 2·3·5·7、加 13、自己 r=11，
   结果恰为 `g^13`）。
6. **颠倒 / 重复**：4 版链完全逆序投递时前三份 `PENDING`，最后一份级联冲刷为
   `[R0,R1,R2,R3]` 链序提交，头值与机构 v4 一致；同一回执三次投递为
   `APPLIED/DUPLICATE/DUPLICATE`，只提交一次；待决中重复副本被折叠。
7. **分叉不得混接**：同一前序 v0 的两份**各自数学有效且签名合法**的不同回执，
   先到者成唯一规范后继，后到者抛 `ReceiptConflictError` 并记入 `conflicts`；
   测试还直接断言跨分支拼接字段（A 的中间值配 B 的终值/删加列表）必触发方程错误；
   分叉后规范分支仍可继续接下游回执；先后顺序对称验证；待决组分叉同样记录冲突。
8. **撤销后迟到旧回执不得复活**：专门序列中 carol 在 R2 被撤销后，重复 R2、
   直接重放旧 R1（钱包返回 `inactive`/`stale`）、同前驱分叉回执均不能改变
   `REVOKED` 状态；活跃钱包对已应用旧回执返回 `stale` 且见证不变。
9. **重新登记新代表**：carol 以新素数 23 重新登记（旧素数 5 进入永久已用集合、
   复用被 `RegistryError` 拒绝），门面对新见证验真并绑定登记处赋值后恢复 `ACTIVE`；
   随后 R5（纯增 ivan=29）对新代表 23 的换发结果再次等于 v5 完整名单预言机；
   旧代表 5 的遗留见证对 v5 头值仍失败；再投递旧时代回执被 `stale` 忽略。
10. **随机洗牌长链的全类别对照**：固定种子生成 6 个版本、每步随机删 0–2 人、
    加 1–3 人；4 个初始成员各自持有独立门禁并接收同一份洗牌投递流；终版断言
    幸存门禁见证 == 预言机且验真、被删门禁 `REVOKED` 且旧见证对终值失效、
    终版完整名单中每个成员的机构见证均有效、每条门禁规范链版本号恰为 1..6 且无冲突。
11. **防御性负例**：错误 HMAC 密钥、篡改字段后保留旧签名、重签篡改值但方程不一致、
    缺签名、非素数/重复代表、删加交集、版本不连续、残差越界等均被对应异常拒绝，
    且拒绝后台账 `applied` 为空。

### 未覆盖 / 如实声明

- 未实现也未测试真实非对称签名（如 Ed25519/RSA）或真实 RA 公钥分发；HMAC 是合成占位。
- 小模数与小素数仅用于离线小样对照；未做、也不应据此推断任何真实部署的安全性。
- 未进行网络相关测试；库本身不发起任何网络请求。
- 测试基于本地合成数据与库内 `DirectoryAuthority` 预言机；没有读取或使用任何真实凭据/
  真实目录数据（工作区初始为空快照）。
- 未运行覆盖率工具（环境未安装且按要求不安装依赖）；上述 53 个用例的断言与实际执行
  输出即为验证证据。

---

## 6. 设计说明与扩展点

- 版本号采用从 0 开始的连续整数约定；若未来需要任意版本标签，可把 `Receipt` 的
  版本字段改为可比较键并移除 `version == prev_version + 1` 形状约束，台账的
  `prev -> version` 链接与缓冲逻辑不变。
- 台账以「已知锚点累加值」为信任起点（门禁本地保存的当前目录累加值/legacy 版本）；
  回执自身携带完整的 `M/N/删加列表`，因此验证不依赖完整名单。
- 每个门禁持有独立 `ReceiptLedger` 与 `MemberWallet`；`ReceiptLedger` 本身也可作为
  共享日志被多个钱包按 `canonical_chain()` 顺序驱动（`Gate` 已封装该流程）。
- 全部算术为 Python 大整数精确运算；指数虽为代表乘积（小样下很小），
  `pow(..., mod)` 仍按二进制幂高效计算。
