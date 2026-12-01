# 策略路径核验库（policy_path）

专线客户端在签名已核对通过的前提下，需要判断对端证书究竟证明了本机构的
哪一种业务资格。本库在**本地**对按签发关系连接的证书做 X.509 风格的证书
策略（certificate policy）路径核验：从指定信任根的策略集合出发，沿每条候选
链独立展开策略状态，受三种非负深度额度约束，最终为每项可认可的客户端资格
输出一条完整策略链，并区分三类失败：缺中间凭证、映射被抑制、明确无资格。

纯 Python 3.11 标准库实现，无第三方依赖，不进行任何网络访问，也不包含
密码学运算（签名核验由调用方先行完成）。

## 目录结构

```
policy_path/
  __init__.py     公开 API 导出
  model.py        证书、信任根、额度、约束、结果等不可变领域模型
  chains.py       候选链枚举（图遍历、自签接替、缺凭证定位、环阻断）
  verifier.py     策略状态展开与核验入口 verify()
tests/            unittest 测试（39 个用例）
smoke_demo.py     合成数据冒烟脚本
```

## 公开 API

### 输入模型

| 类型 | 用途 | 关键字段 |
| --- | --- | --- |
| `TrustAnchor` | 指定信任根及其根端策略集合 | `name`、`policies: frozenset[str]`（必须是具体策略，禁止 anyPolicy） |
| `Cert` | 一张签名已核对的证书 | `cert_id`、`subject`、`issuer`、`policies`、`mappings`、`constraints`、`self_issued` |
| `PolicyConstraints` | 证书自带、只能收紧的约束 | `inhibit_any_policy`、`inhibit_policy_mapping`、`require_explicit_policy`（均为 `None` 或非负整数） |
| `Budgets` | 三种非负深度额度 | `any_policy`、`policy_mapping`、`explicit_grace` |
| `ANY_POLICY` | 通配策略标识常量（`"2.5.29.32.0"`） | — |

`Cert.mappings` 为 `(签发方策略, 本方策略)` 二元组序列，由被签发证书声明，
表示机构之间允许的策略映射。`self_issued` 缺省时按
`subject == issuer` 自动判定。

### 核验入口

```python
from policy_path import Budgets, Cert, TrustAnchor, verify

anchor = TrustAnchor(name="ROOT", policies=frozenset({"P1", "P2"}))
certs = [
    Cert(cert_id="mid", subject="MID", issuer="ROOT",
         policies=frozenset({"P1"})),
    Cert(cert_id="leaf", subject="LEAF", issuer="MID",
         policies=frozenset({"P1"})),
]
report = verify(
    certs=certs,
    anchor=anchor,
    leaf="LEAF",                       # 可为 cert_id 或机构 subject
    required_policies=["P1"],          # 客户端要求的根端资格
    initial_budgets=Budgets(any_policy=8, policy_mapping=8, explicit_grace=8),
)
```

### 输出模型 `VerificationReport`

| 字段 | 含义 |
| --- | --- |
| `status` | `QUALIFIED` / `MISSING_INTERMEDIATE` / `NOT_QUALIFIED` |
| `qualified` | 每项被认可资格的 `QualificationResult`（含完整 `chain` 与逐层 `PolicyStep`） |
| `required_policies` | 去重后的客户端要求 |
| `candidate_chains` | 枚举到的全部完整候选链（根到叶的 cert_id 元组） |
| `missing_links` | 缺中间凭证的定位信息（`issuer`/`subject`/`partial_chain`） |
| `chain_failures` | 每条存在轨道终止的候选链及其 `Reason` 列表（“半条链”也会登记） |
| `reason` | 整体失败时的首要原因 |
| `all_satisfied` | 全部要求资格是否都被认可（可来自不同候选链） |
| `single_chain_covers_all` | 是否存在一条候选链同时认可全部要求 |

`Reason` 枚举：`MISSING_INTERMEDIATE`、`MAPPING_SUPPRESSED`、
`ANY_POLICY_INHIBITED`、`EXPLICIT_POLICY_REQUIRED`、`POLICY_MISMATCH`、
`LEAF_MISMATCH`、`INVALID_INPUT`。

## 核验语义

1. **独立展开**：每条候选链从信任根策略集合独立初始化；根策略集合中的每个
   策略对应一条“根策略 → 当前策略”轨道，沿途保留两者对应关系。
2. **逐层衔接（确定性优先级）**：
   1. 显式衔接优先——当前策略被下一张证书直接列明，或经该证书声明且额度
      允许的映射 `(当前策略 → 证书列明策略)` 转换；
   2. 无显式衔接时，通配策略 anyPolicy 在额度允许下兜底，**不改变当前
      策略标识**（anyPolicy 层不应用映射）；
   3. 两者都不可得时轨道终止并归类原因。
3. **三种额度（统一为“剩余可承受的普通下级层数”）**：
   * `any_policy`：为 0 时该层 anyPolicy 被抑制（`ANY_POLICY_INHIBITED`）；
   * `policy_mapping`：为 0 时该层映射被抑制（`MAPPING_SUPPRESSED`），被
     抑制的映射对会记录在 `PolicyStep.suppressed_mappings`；
   * `explicit_grace`：为 0 时该层仅靠通配衔接的轨道终止
     （`EXPLICIT_POLICY_REQUIRED`），显式衔接的轨道不受影响。
4. **层数消耗**：每个普通下级层把三个额度各减 1（下限 0）；自命名
   （self-issued）密钥接替层**不消耗**额度，只通过证书自带的
   `PolicyConstraints` 以取 `min` 的方式收紧，任何证书都不能放松或重置额度。
5. **终点匹配**：轨道由客户端要求的根策略独立展开且在叶证书处仍存活，即
   视为终点匹配该根端资格；每项资格选取最短的认可链输出。
6. **失败分类优先级**：`MAPPING_SUPPRESSED` > `ANY_POLICY_INHIBITED` >
   `EXPLICIT_POLICY_REQUIRED` > `POLICY_MISMATCH`；不存在任何完整候选链时
   整体判为 `MISSING_INTERMEDIATE`（不混入策略判断）。

## 运行方法

```bash
# 题目指定命令（标准模式）
python3 -m unittest discover -s tests -v

# 隔离模式同样通过（tests/_bootstrap.py 负责补入工作区根路径）
python3 -I -m unittest discover -s tests -v

# 合成数据冒烟演示
python3 smoke_demo.py
```

## 验证范围

45 个 unittest 用例 + 1 个冒烟脚本，全部基于本地合成数据：

* **模型与额度（11 例）**：非负校验、布尔值拒绝、逐层消耗下限为 0、约束
  只收紧不放松、自签自动判定、通配不算显式策略、非法映射对、根策略非字符串
  /空集合/通配拒绝、可迭代输入归一化。
* **候选链枚举（8 例）**：单链、按 cert_id/subject 选叶、缺中间凭证定位、
  菱形双链、根自签接替扩链、环阻断与无重复、重复 cert_id 与未知叶报错。
* **端到端核验（26 例）**：
  * 正常显式链的完整步骤与“根策略—当前策略”对应、候选链额度互不影响；
  * 通配额度 0/1 边界、通配保持策略标识；
  * 映射额度 0/1/n：直连即抑制、逐层消耗导致第三层抑制、抑制映射留痕；
  * 显式宽限 0/1：通配层被拒、显式层放行、宽限耗尽后第二层强制显式；
  * 自签密钥接替：不消耗额度、只能收紧、初始为 0 时无法被重置；
  * 三类失败：缺中间凭证、映射被抑制、明确无资格（含输入校验）；
  * **题面重点“两半链”**：菱形两条中间链分别只认可 P1、P2，两项资格各由
    不同链认可（`all_satisfied=True`），但 `single_chain_covers_all=False`，
    且每条链都登记另一半的 `POLICY_MISMATCH`，证明两半不能合为一条。

## 边界与取舍说明

* 本库只实现题面规定的防御性策略判断，不生成、不执行任何利用或攻击载荷，
  不读取凭据、不访问网络、不安装依赖。
* 签名核验、证书有效期、撤销状态等不在本库范围内，调用方须先行保证。
* 策略标识使用不透明字符串；通配策略固定为 `ANY_POLICY` 常量，与具体业务
  策略天然区分。
* 候选链枚举设有 `max_depth=16` 的防御性上限，并以 `cert_id` 访问集合
  阻断环；输出顺序按标识排序，保证结果确定性、可复现。
