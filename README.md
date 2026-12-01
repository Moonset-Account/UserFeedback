# 离线准入库：区间内用量承诺的批量校验

受控数据交换平台的审计端只能看到租户的**承诺与证明**，看不到明文用量。本库在离线
环境下验证“已核验签名的上报”中的数值承诺 `C` 是否对应闭区间 `[L, U]` 内的某个整数
用量，并对整批报告签发本地准入回执；任一报告失败则整批拒绝并返回带**校验阶段**的
失败记录。

仅使用 Python 3.11 标准库，无第三方依赖，不需要联网。

## 协议概要

测试方提供素数阶群（安全素数 `p = 2q + 1`，`q` 为 256 比特素数）、生成元 `g, h`
（均属于唯一的 `q` 阶子群，`log_g(h)` 不被任何一方使用）与规范编码。明文空间为
`0..q-1`。

1. **承诺**：租户对用量 `x` 做 Pedersen 承诺 `C = g^x h^r`。
2. **两侧比特拆分**：把 `x - L` 与 `U - x` 各自拆成 `b` 个比特，每个比特用独立盲因子
   `r_j` 做位承诺 `B_j = g^bit h^r_j`，并附带一个 OR Σ 证明，证明 `B_j` 的开启值
   只能是 0 或 1。每个位承诺的两个分支都满足
   `h^z_j = A_j · (B / g^j)^e_j`（`j ∈ {0,1}`），且两个分支挑战模 `q` 相加
   `e_0 + e_1 = e`；`e` 是对包含租户、账期、单位、`L`、`U`、`C`、两侧全部位承诺、
   侧别、位序和该位两个 `A` 的规范转录计算的 Fiat–Shamir 挑战（SHA-256，域分离标签
   `admission/bit-or-proof/v1`）。
3. **重组合**：把每侧位承诺按位权乘回
   `Π_j B_j^(2^j)`，用随证明给出的加权盲因子差与 `C/g^L`、`g^U/C` 核对：
   - 低端 `r_delta = Σ_j 2^j r_j − r`，
     `Π B_j^(2^j) / h^r_delta = C/g^L`；
   - 高端 `r_delta' = Σ_j 2^j r'_j + r`，
     `Π B'_j^(2^j) / h^r_delta' = g^U/C`。
4. **整数边界防回绕**：先校验群元素成员关系，再校验 `0 ≤ L ≤ U < q`、
   `U − L < 2^b` 且 `2^(b+1) < q`，保证两侧非负整数的比特拆分不会因模 `q` 回绕而
   被伪造。
5. **批量准入**：批内全部通过才签发回执（回执 ID 为规范批负载的双层 SHA-256），
   否则返回失败记录；`(租户, 账期, 单位)` 重复上报在 `duplicate` 阶段拒绝。

## 目录结构

```
admission/
  group.py       群参数、子群成员判定、规范定长编码、Fiat–Shamir 挑战
  errors.py      AdmissionError / VerificationFailure
  report.py      报告数据结构、规范转录编码、JSON 往返序列化、回执结构
  prover.py      证明方：Pedersen 承诺 + 每比特 OR Σ 协议（仅供生成合成材料）
  verifier.py    验证方：分阶段校验、批量准入、回执与失败记录
  synthetic.py   确定性种子流（SHA-256 拒绝采样）与可复算合成报告
tests/           unittest 测试（66 个）
tools/
  gen_group.py   群参数一次性生成脚本（输出已固化进 group.py）
```

## 公开 API

| 符号 | 说明 |
| --- | --- |
| `Group` / `DEFAULT_GROUP` | 群描述（`p, q, g, h, group_id`）、`is_element` / `is_scalar` / 规范编码 |
| `prove_usage(...)` | 由明文用量生成完整 `AdmissionReport`（证明方，含输入信封校验） |
| `make_synthetic_report(...)` | 用整数种子确定性生成可独立复算的报告 |
| `SeedStream(seed)` | 确定性 `randbelow(q)` 流，基于 SHA-256 拒绝采样 |
| `verify_report(report)` | 单报告五阶段校验，返回 `VerificationResult(ok, stage, detail)` |
| `admit_batch(reports)` | 批量校验，成功返回 `BatchResult(receipt=Receipt(...))`，失败返回失败记录 |
| `report_to_dict` / `report_from_dict` | 十进制整数字符串的精确 JSON 往返 |
| 阶段常量 | `STAGE_STRUCTURE`、`STAGE_GROUP_ELEMENTS`、`STAGE_PARAMETERS`、`STAGE_BIT_PROOFS`、`STAGE_RECOMBINATION`、`STAGE_DUPLICATE` |

最小示例：

```python
from admission import make_synthetic_report, admit_batch

report = make_synthetic_report(
    tenant="tenant-a", period="2026-11", unit="kwh",
    lower=100, upper=200, b=8, usage=150, seed=42,
)
result = admit_batch([report])
assert result.accepted
print(result.receipt.receipt_id)
```

## 运行方法

仓库根目录下：

```bash
python3 -I -m unittest discover -s tests -v
```

`-I` 隔离模式下当前目录不在 `sys.path`，`tests/_bootstrap.py` 依据自身文件位置把仓库
根加入路径，因此该命令在任意启动目录下都可直接运行；普通模式
`python3 -m unittest discover -s tests -v` 同样通过。

重新生成群参数（一般不需要，结果已固化）：

```bash
python3 -I tools/gen_group.py 256
```

## 验证范围（本地合成数据，全部有实测断言）

- **正常场景**：区间内部用量通过；报告可 JSON 往返后再次通过；同种子材料逐字节复现。
- **两端边界**：用量恰为 `L`、恰为 `U`；零宽区间 `L = U`；最大宽度
  `U − L = 2^b − 1`；最小 `b = 1`；`L = U = 0`；`2^(b+1) < q` 的临界 `b`。
- **参数信封与防回绕**：`L > U`、负下界、`U ≥ q`、宽度 `= 2^b`、`2^(b+1) ≥ q`、
  侧长度不符、错误 `group_id` 均在对应阶段被拒。
- **位证明方程**：逐位独立复核两个分支 `h^z = A(B/g^j)^e` 与挑战拆分；篡改
  `B / A / e / z`、租户、账期、单位、`C` 均在 `bit_proofs` 阶段被拒。
- **重组合**：独立复算加权位承诺乘积、两侧加权盲因子差及 `C/g^L`、`g^U/C`；
  篡改 `r_delta` 在 `recombination` 阶段被拒；复用伪造承诺无法通过。
- **群元素**：非子群元素（如二阶元 `−1`）、越界标量在 `group_elements` 阶段被拒。
- **批量与交错**：多租户/多单位同账期交错通过；跨账期同租户重复键不视为重复；
  同 `(租户, 账期, 单位)` 的重复上报（即使证明本身合法）在 `duplicate` 阶段被拒，
  失败记录保留批内下标；混合批次同时收集不同阶段的多条失败；空批次/非报告元素拒绝。
- **独立复算**：`tests/test_independent_recompute.py` 不调用验证器，仅用 SHA-256 与
  模运算重放种子流，独立重算 `C`、全部 `B_j`、两侧 `r_delta`、转录挑战与分支方程。

## 安全边界

- 本库只实现题面规定的**防御性判断**：成员关系、区间信封、OR 证明方程、重组合恒等
  式与重复上报检测；不含任何利用、入侵或规避载荷。
- 群参数为本地确定性生成的合成测试群，安全性依赖子群离散对数假设；生产部署应替换为
  测试方正式背书的群参数。
- 签名核验发生在上游接入层，本库假定输入的租户/账期/单位字段已完成签名核验。
