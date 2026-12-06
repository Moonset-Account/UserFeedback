# 门限解封复核库（threshold-unseal）

小规模素数阶子群上的门限解封与逐份复核库。多名保管员各自持有 Shamir 份额，
审计人员对每份局部解密做等离散对数（DLEQ / Chaum–Pedersen）两阶段证明复核，
合格份额达到门限后按坐标在零点插值合并，恢复同一消息。

纯 Python 3.11 标准库实现，无第三方依赖；全部数据本地合成、离线运行，
不接触任何真实账户、设备或外部系统。

## 目录结构

```
threshold_unseal/
  group.py     素数阶子群参数 (p, q, g)、子群成员判定、域分离哈希
  sharing.py   Z_q 上的 Shamir 分发、公开承诺、零点 Lagrange 插值
  elgamal.py   ElGamal 加解密、局部解密 d_i = c1^{s_i}、门限合并
  proof.py     DLEQ 两阶段笔录、挑战派生、证明构造与复核
  unseal.py    复核主入口、逐份原因标注、坐标冲突、达标恢复
tests/
  __init__.py          测试包标记
  context.py           导入引导，支持 python3 -I 隔离运行
  harness.py           合成群参数与场景构造（测试公共设施）
  test_group.py        群参数与子群成员判定
  test_hash_sharing.py 哈希编码、Shamir 分发与插值
  test_elgamal_proof.py ElGamal 原语与 DLEQ 证明
  test_unseal_review.py 复核主流程（正常/各类拒绝场景）
  test_edge_cases.py   边界条件与畸形输入
  test_interleaved.py  多类失效交错与端到端手工流程
```

## 密码学流程

### 群设定

取安全素数 `p = 2q + 1`（`q` 亦为素数），二次剩余构成阶为 `q` 的子群。
测试用合成群为 `p = 263, q = 131, g = 4`（`g^q ≡ 1 (mod p)`，阶恰为 `q`）。
所有承诺、密文分量、局部解密、笔录承诺值都必须通过 `x^q ≡ 1 (mod p)`
的子群成员判定。

### 份额与承诺

可信分发 `t-of-n`：随机 `t-1` 次多项式 `f`，保管员 i 在非零坐标 `x_i`
处持有份额 `s_i = f(x_i)`，公开承诺 `C_i = g^{s_i} mod p`。
任意 `t` 份可在零点插值恢复 `f(0)`，少于 `t` 份无法确定秘密。

### 门限 ElGamal

密文 `(c1, c2) = (g^r, m·y^r)`，公钥 `y = g^{f(0)}`。
保管员局部解密 `d_i = c1^{s_i}`，合并时

```
∏ d_i^{λ_i(0)} = c1^{Σ λ_i(0)·s_i} = c1^{f(0)} = y^r,   m = c2 / y^r
```

其中 `λ_i(0) = ∏_{j≠i} x_j/(x_j − x_i) mod q`。

### DLEQ 两阶段笔录（核心复核）

证明 `(g, C_i)` 与 `(c1, d_i)` 共享同一离散对数 `s_i`：

1. **第一阶段（双方承诺）**：审计方选私有随机数 `e0`，先给承诺 `u = g^{e0}`；
   保管员在看到 `u` 后选 `k`，给 `(a, b) = (g^k, c1^k)`。
2. **第二阶段（挑战与应答）**：挑战
   `e = H(案件编号, c1, c2, C_i, d_i, a, b, u)`（SHA-256、长度前缀编码、
   模 `q`），保管员应答 `z = k + e·s_i mod q` 并公开 `e0`。
3. **复核**：承诺打开 `g^{e0} = u`、挑战重算一致、
   且 `g^z = a·C_i^e`、`c1^z = b·d_i^e` 同时成立。

案件编号、密文、任一方承诺值被替换都会使重算挑战失配，
因此跨案件或跨密文的重放笔录无法通过。

## 公开 API

| 名称 | 说明 |
| --- | --- |
| `GroupParams(p, q, g)` | 群参数；`in_subgroup(x)`、`is_scalar(v)`、`exponent(b, s)` |
| `hash_to_scalar(q, *items)` | 域分离 + 长度前缀的 SHA-256 哈希，输出 `[0, q)` |
| `deal_shares(group, t, coords, secret=None)` | 分发 t-of-n 份额，返回 `(秘密, [Share], [承诺])` |
| `lagrange_coefficient(group, x_i, used_xs)` | 零点 Lagrange 系数 |
| `Share(x, s)` | 份额（非零坐标 `x`、份额值 `s`） |
| `Ciphertext(c1, c2)` | ElGamal 密文 |
| `encrypt(group, y, m, randomness=None)` | ElGamal 加密 |
| `decrypt_message(group, ct, used)` | 合并 `(x_i, d_i)` 列表并恢复消息 |
| `recover_shared_secret(group, ct, used)` | 仅合并出 `y^r` |
| `verifier_commitment(group)` | 审计方第一阶段，返回 `(u, e0)` |
| `build_transcript(...)` | 保管员构造完整两阶段笔录 |
| `derive_challenge(group, transcript)` | 重算绑定挑战 |
| `verify_dleq(group, transcript)` | 完整 DLEQ 两阶段复核（布尔） |
| `Transcript(...)` | 笔录数据类（字段见模块文档字符串） |
| `HolderPacket(holder_id, coordinate, commitment, partial, transcript)` | 单人解封包 |
| `review_unseal(group, case_id, ct, public_key, packets, t)` | **复核主入口** |
| `UnsealResult` | 结果：`accepted`、`message`、`used_indexes`、`used_coordinates`、`verdicts`、`derived_public_key`、`reason` |
| `ShareVerdict` | 单份结论：`index`、`holder_id`、`coordinate`、`valid`、`reasons`、`reason` |
| `REASONS` | 原因常量（见下表） |

### 拒绝原因常量（`REASONS`）

单份原因：

| 常量 | 值 | 触发条件 |
| --- | --- | --- |
| `BAD_COORDINATE` | `bad_coordinate` | 坐标不是非零 `Z_q` 标量（含零坐标、越界） |
| `ELEMENT_OUT_OF_SUBGROUP` | `element_out_of_subgroup` | 承诺/局部解密/`a`/`b`/`u` 中存在群外元素 |
| `WRONG_CASE` | `wrong_case` | 笔录案件编号或密文分量与本次请求不一致 |
| `TRANSCRIPT_MISMATCH` | `transcript_mismatch` | 笔录内 `C_i`/`d_i` 与封面包字段不一致 |
| `CHALLENGE_MISMATCH` | `challenge_mismatch` | 承诺打开失败、标量越界或重算挑战与笔录不符 |
| `INVALID_DLEQ` | `invalid_dleq` | 等离散对数代数等式不成立 |
| `COORDINATE_CONFLICT` | `coordinate_conflict` | 与其他包使用同一坐标（冲突双方均标注） |

整体原因：`BELOW_THRESHOLD`（合格份额不足门限）、
`PUBLIC_KEY_MISMATCH`（承诺插值导出的公钥与登记公钥不一致）。

## 运行方法

```bash
# 从仓库根目录运行全部测试（无需安装任何依赖）
python3 -m unittest discover -s tests -v
```

隔离模式（忽略环境变量与用户 site-packages，仅标准库）：

```bash
python3 -I -m unittest discover -s tests -v
```

最小用法示例：

```python
from threshold_unseal import (
    deal_shares, encrypt, verifier_commitment, build_transcript,
    HolderPacket, review_unseal,
)
from threshold_unseal.elgamal import partial_decryption

secret, shares, commitments = deal_shares(group, 3, [1, 2, 3, 4, 5])
public_key = pow(group.g, secret, group.p)
ct = encrypt(group, public_key, message)

packets = []
for share, commitment in zip(shares, commitments):
    partial = partial_decryption(group, ct, share)
    u, e0 = verifier_commitment(group)
    transcript = build_transcript(
        group, "CASE-1", ct, share, commitment, partial, u, e0
    )
    packets.append(HolderPacket(f"k{share.x}", share.x, commitment, partial, transcript))

result = review_unseal(group, "CASE-1", ct, public_key, packets, 3)
assert result.accepted and result.message == message
print(result.used_indexes, result.used_coordinates)
for verdict in result.verdicts:
    print(verdict.index, verdict.valid, verdict.reasons)
```

## 验证范围（84 个测试，全部基于本地合成数据）

- **群与编码（`test_group.py` 8 个、`test_hash_sharing.py` 哈希部分 5 个）**：
  安全素数关系、生成元阶、单位元/零/越界/群外元素判定、子群封闭性、
  标量范围、哈希域分离与长度前缀无歧义、顺序敏感、Unicode 案件号。
- **Shamir 与插值（`test_hash_sharing.py` 份额部分 9 个）**：
  任意门限子集恢复同一秘密、门限以下无法确定秘密、承诺与份额一致、
  非零坐标、重复坐标/零坐标/门限越界拒绝、1-of-1 退化情形。
- **ElGamal 与 DLEQ（`test_elgamal_proof.py` 17 个）**：加解密往返、
  不同合格子集恢复同一消息、`y^r = c1^{f(0)}`、群外消息与零随机数拒绝；
  诚实证明通过、应答/承诺/局部解密篡改失败、承诺打开绑定、
  挑战对案件/密文/双方承诺的绑定性、错份额证明失败。
- **复核主流程（`test_unseal_review.py` 23 个）**：3-of-5 正常恢复与实际编号、
  恰好门限、1-of-1、单份无效其余达门限仍恢复同一消息、逐份失效子集一致性、
  不足门限拒绝、坐标冲突（双方/三方/零坐标/越界坐标）、
  群外元素（`d_i`/`C_i`/`u`/密文）、错案与跨密文重放、笔录张冠李戴、
  拼接笔录挑战失配、审计方承诺篡改、登记公钥不符、门限参数校验。
- **边界与交错（`test_edge_cases.py` 15 个、`test_interleaved.py` 7 个）**：
  `t=n`、`t=1`、同组份额更高门限复核、单位元/生成元消息、
  秘密取 0 与 `q-1`、越界/负标量、重复提交同一包、零坐标不参与冲突统计、
  提交顺序无关性、四类失效同批交错、多原因单包完整标注、空批次、
  纯公开 API 手工端到端流程。

另经 300 轮随机化离线核查（随机门限、份额、密文、挑战与失效位置），
恢复消息与使用编号始终正确，无偶发失败。

小群（`q = 131`）上哈希取模与随机抽样存在固有碰撞概率，测试中凡依赖
"两次随机结果不同" 的断言都改为**枚举到确定不同的输入**再断言，
保证测试本身确定性、可重复；库的判定逻辑不依赖这种概率性差异。

## 安全边界与说明

- 本库仅实现题面规定的**防御性判定**：子群成员校验、DLEQ 证明复核、
  挑战绑定、坐标冲突与门限策略；不含任何攻击、利用或绕过代码。
- 合成群 `q = 131` 仅用于教学/测试，不提供任何真实安全强度；
  生产用途应替换为大素数阶群（或标准椭圆曲线群）并使用审计级随机源。
- `deal_shares` 是可信分发者模型，未实现分布式密钥生成（DKG）。
- 消息空间限定为子群元素；任意字节串消息需先做可逆的群元素编码。
