# ringcred — 可复算的环签名核验与一次核销模块

本模块实现题面要求的小群参数环签名核验与核销：一名成员每期只能匿名领取一次当期凭据，两个并行请求持同一映像时只有一个能新领，重投同一请求可取回原回执；对外回执只带本次业务标识（不附成员位置，也不含可跨期复用的标识）。

实现只做防御性判断（参数合法性、成员/标量范围校验、挑战闭环校验、单次核销），不含任何利用、入侵或规避载荷。

## 运行

Python 3.11.6，仅标准库，无第三方依赖。

```sh
# 单元测试（含正常场景、边界与交错/并发场景）
python3 -m unittest discover -s tests -v

# 可重放演示（输出与 tests/test_golden.py 中钉住的数值一致）
python3 demo.py
```

## 协议概述

公开上下文：素数阶子群 `(p, q, g)`、有序成员公钥表 `P_1..P_n`、业务域 `scope`、期号 `epoch`、消息摘要 `md`。

样例（公开、可复算）为每个成员给出本期对应的另一群元素：

```
H_j = hash_to_group(group, P_j, scope, epoch)
```

签名者（成员 `i`，私钥 `x_i`，`P_i = g^{x_i}`）发布本期凭据映像：

```
I = H_i^{x_i}
```

沿环对成员 `j` 计算：

```
L_j = g^{s_j} · P_j^{c_j}
R_j = H_j^{s_j} · I^{c_j}
c_{j+1} = H(scope, epoch, ring, md, L_j, R_j)
```

用这两项、业务域、期号、整张有序成员表与消息摘要产生下一挑战。签名回绕到起点后闭合：

```
s_i = alpha - c_i · x_i   (mod q)
```

验签从公布的 `c_0` 重放整个环，**当且仅当**所有元素与标量有效、且重算挑战恰好回到 `c_0` 时才接受；只有验签通过后才允许用该期映像核销。

签名结构为 `(I, c_0, s_1..s_n)`。

### 退化为单位元的中间项

在小参数群中挑战 `c_j` 可能合法地取 `0`，此时 `P_j^{c_j}`（或 `I^{c_j}`）为单位元 `1`，`L_j = g^{s_j}`。单位元是合法的**中间**群元素，因此算术层（`mul`/`exp`/`div`/`inv`、通用 `encode`）接受它；但凡属成员键、凭据映像、`hash_to_group` 抽样等角色，单位元一律被拒绝（`is_member` / `encode_member`）。`tests/test_edge_cases.py` 专门钉住了挑战为 0 的样例并验证它们照常验签、照常只核销一次。

## 公开 API

### `ringcred.group`

| 名称 | 说明 |
| --- | --- |
| `PrimeOrderGroup(p, q, g, element_size)` | 合法素数阶子群描述。构造时校验 `p`、`q` 为素数，`q` 为奇素数且 `q | p-1`，`g` 在 `q` 阶子群内且非单位元；否则抛 `GroupError`。 |
| `GroupError` | 参数或元素非法。 |
| `build_small_group()` | 主测试群：`p=23747, q=383, g=11364, element_size=4`。 |
| `build_alternate_group()` / `build_alternate_group_2()` | 另外两个独立合法群 `(4967,191,4694)`、`(10211,1021,1024)`，用于验证跨群拒绝。 |
| `build_valid_group_set()` | 返回上面三个群。 |
| `is_probable_prime(n)` | 确定性 Miller-Rabin（对本文所有素数精确）。 |
| `length_prefixed(b)` | 4 字节长度前缀，用于消歧的哈希输入拼接。 |
| 群方法 | `is_member`（子群内非单位元）、`is_group_element`（子群内，含单位元）、`is_scalar`（`[0,q)`）、`mul/inv/div/exp`、`scalar_add/mul/neg/inv`、`encode/encode_member/encode_scalar`。 |

### `ringcred.core`

| 名称 | 说明 |
| --- | --- |
| `RingSignature(image, challenge0, responses)` | `(I, c_0, s_1..s_n)`。 |
| `keygen(group, seed)` | 确定性测试密钥对 `(x, P)`，仅用于可复现样例；生产需 CSPRNG。 |
| `hash_to_group(group, pubkey, scope, epoch)` | 公开可复算的本期 `H_j`。 |
| `ring_samples(group, ring, scope, epoch)` | 整张成员表对应的 `H_j` 序列（题面样例）。 |
| `challenge(group, scope, epoch, ring, md, link, image_term)` | 由两项、域、期号、整张成员表与摘要产生下一挑战。 |
| `sign(group, ring, scope, epoch, message, signer_index, signer_secret, nonce_seed)` | 生成签名；`nonce_seed` 使调用可重放。 |
| `verify(group, ring, scope, epoch, message, signature) -> VerifyResult` | 重放环并校验闭环。对坏签名内容**不抛异常**，只返回 `ok=False` 与 `reason`。 |
| `message_digest(message)` | 绑定进挑战的消息摘要（不存原始消息）。 |
| `receipt_id(group, scope, epoch, image)` | 本次核销的不透明业务标识（哈希派生）。 |
| `request_digest(...)` | 核销请求的精确摘要，用于识别重投。 |
| `CredentialError` | 输入不合法。 |

### `ringcred.ledger`

| 名称 | 说明 |
| --- | --- |
| `CredentialService(group, scope, epoch, ring)` | 配置好的发证/核销服务；`.sign(...)`、`.redeem(message, signature)`、`.samples()`、`.sample_for(pubkey)`、`.ledger`。 |
| `RedemptionLedger(group, scope, epoch, ring)` | 按期单次映像登记表；`.redeem(...)`、`.is_image_used(image)`、`.used_image_count()`、`.audit_events()`。 |
| `ClaimOutcome(accepted, status, reason, receipt)` | `status ∈ {"issued","replayed","rejected"}`。 |
| `Receipt(receipt_id)` | 对外唯一字段为 `receipt_id`。 |

核销规则：

1. 先 `verify`，未闭环或不合法一律拒绝，不触碰登记表。
2. 同一 `(scope, epoch)` 下 `I` 只能新领一次；两次持同一映像的并行请求恰好一个 `issued`。
3. 字节相同的请求重投 → `replayed`，返回原回执；同映像但不同请求 → `rejected`。
4. `receipt_id` 只由 `(群, 域, 期号, I)` 哈希派生，不含成员位置，也不含可跨期复用的明文标识；同一成员跨期得到的回执不同。

## 验证范围（依据实际执行与断言）

`python3 -m unittest discover -s tests -v` 当前为 **96 个测试全部通过**。覆盖：

- **群参数合法性**（`tests/test_group.py`）：素数判定、非法 `p`/`q`、`q∤p-1`、生成元阶、越界、编码往返与溢出、单位元的成员/算术区分、跨群不混用、长度前缀消歧。
- **抽样与挑战绑定**（`tests/test_core.py`）：`H_j` 确定且随域/期号/公钥变化；int 期号与同名字符串不碰撞；域/期号拼接不可歧义（`"ab"+"c"` 对 `"a"+"bc"`）；挑战随每个输入变化；密钥生成确定性且互异。
- **签验循环**（`tests/test_core.py`）：每个成员都能签验；同 `nonce_seed` 可重放；`I` 是联动标签（同人同期恒定、异人/异期/异域不同）；单成员环、位置 0 与末位、更长环均通过；篡改 `s`/`c_0`/`I`、错消息/域/期号、改表/换序、单位元或越界标量全部拒绝。
- **单次核销 / 重投 / 并发**（`tests/test_ledger.py`）：首发 `issued` + 重投 `replayed` 回原回执；同映像不同请求拒绝且不新增；坏签名不入库、错消息不烧毁映像；期号与域隔离；并行（`threading.Barrier` 同步起跑）两请求持同一映像恰好一个 `issued`、一个 `replayed`；多线程不同 nonce 同映像恰好一 `issued`、其余 `rejected`；多成员并行全部成功。
- **回执不透明**（`tests/test_ledger.py`）：`Receipt` 仅有 `receipt_id`；不等于成员位置/映像/域/公钥的明文或简单散列；跨期、跨域不同；`audit_events` 不含映像、成员或位置。
- **挑战为 0 的交错边界**（`tests/test_edge_cases.py`）：钉住 `c_j=0` 的样例，独立重算确认出现 0，验签通过，且仍只核销一次；篡改照常拒绝；二成员环、跨群拒绝。
- **并发压力**（`tests/test_concurrency_stress.py`）：同映像 12 线程不同请求、16 线程相同请求，各重复 20 轮，恒为一新领。
- **临界区结构性证明**（`tests/test_critical_section.py`）：用带“持锁检测”的锁与受限字典，直接断言映像的读、判、写都发生在锁内；并用自检确保该仪器本身能发现锁外访问。已做变异实验（临时移除锁后该仪器使测试失败、恢复后通过），确认此断言有效。
- **钉住向量**（`tests/test_golden.py`）：群、密钥、`H_i`、签名 `(I,c_0,响应)`、回执哈希均为精确数值，任何哈希/编码/环序回归都会被捕获。

**限制（如实记录）：**

- 并行“只有一个能新领”通过**功能断言 + 临界区结构断言 + 变异检测**验证；但在 CPython GIL 下，线程级压力测试本身无法单独捕捉“锁缺失”的竞态（已验证：临时删除锁后线程压力测试仍偶可全部通过）。因此额外用临界区仪器做结构性证明，不宣称线程压力测试单独证明了互斥。
- 群为**刻意的小参数**（`q=383` 等），仅供快速、可复算测试，**不具备任何安全性**，不可用于部署。
- `keygen` 与 `nonce_seed` 为确定性可复现设计（便于重放）；生产环境必须改用 CSPRNG，且不可跨消息复用 nonce。
- 登记表为**内存实现**，非持久化；多进程共享存储下的原子性不在本项目验证范围内。
