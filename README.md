# audit_relation —— 双审计表线性关系的 Pedersen 盲因子差知识证明

面向题面场景的纯 Python（仅标准库）实现：两份已签认审计表使用**同一素数阶群**，
每个列承诺都使用**独立盲因子**的 Pedersen 承诺；合规方只核验

\[
\sum_{j\in S_A}\alpha_j\,v^{A}_{i,j} \equiv v^{B}_{i,k}+c \pmod q
\]

即“甲表若干列的线性组合等于乙表某列加公开常数”，并公开核验该关系中
**盲因子差的知识证明**，全程不披露任何列值或盲因子。

- 运行环境：Python 3.11.6（实测），仅使用标准库，**无第三方依赖、不联网**。
- 测试命令（题面指定）：`python3 -m unittest discover -s tests -v`
- 端到端合成演示：`python3 demo.py`

> 安全提示：仓库内置的 `audit_relation/synthetic.py` 是 32 位阶的**弱合成参数**
> （`p=5791004159, q=2895502079`），仅用于本地功能测试与演示，离散对数可被
> 轻易求解，**严禁用于真实审计**。生产部署必须由调用方提供强素数阶群参数
> （如 256 位阶以上椭圆曲线群或同等强度 DSA 子群），并保证 Pedersen 两个基
> `g,h` 之间的离散对数关系无人知晓。

---

## 1. 题面要求与实现对照

| 题面要求 | 实现位置 | 说明 |
| --- | --- | --- |
| 使用调用方给出的群参数 | `audit_relation/group.py::GroupParams` | 调用方构造 `(p,q,g,h)`；`ensure_valid()` 校验 `q,p` 为素数、`q\|p-1`、`g,h` 阶恰为 `q`、两基不同 |
| Pedersen 承诺、各列独立加盲 | `audit_relation/pedersen.py`、`model.py::make_secret_table` | 每个单元格独立抽取 `r∈Z_q`，`C=g^v h^r mod p` |
| 生成与核验模块 | `protocol.py::prove_relation / verify_relation / prove_single_row / verify_row` | 生成方持有秘密开口；核验方只拿公开表头、承诺矩阵与证明 |
| 公开核验盲因子差知识证明、不披露列值 | `protocol.py` + `transcript.py` | 每行一个 Fiat-Shamir Schnorr 证明；证明对象只有 `context_digest/challenge/nonce/response`，测试断言序列化文本不含秘密盲因子 |
| 挑战绑定两表版本、字段顺序、系数、常数 | `transcript.py::binding_context / fiat_shamir_challenge` | canonical JSON 逐字节绑定 `table_id/version/field_order`、每个 `(列下标,列名,按 q 规约系数)`、乙表列、常数、群参数、行链接 |
| 整数按给定阶规约 | 全模块 | 系数/常数/挑战/应答/盲因子/指数均 `mod q`；传入 `q+1` 与 `1` 的等价写法产生同一 transcript（有测试） |
| 多行共用审核编号仍逐行对应 | `model.py::RowLink/RowEndpoint/links_by_audit_sequence` | 坐标为 `(audit_id, row_index, sequence)`；按“审核编号 + 出现序号”一对一配对；链接集合查重 |
| 报告错误绑定的行 | `protocol.py::verify_relation → VerificationReport/RowResult` | 逐行返回稳定错误码与中文明细，不中断整批核验 |
| 单条行证明不能搬到另一列顺序下通过 | `test_binding_transplant.py` | 调换/重命名字段顺序、改版本/系数/常数/群参数/行/承诺均被拒；报告 `CONTEXT_MISMATCH` 且 Schnorr 方程独立复核为假 |

本仓库只实现题面规定的**防御性核验协议**与本地合成功能测试，不包含、
也不生成任何攻击、入侵、绕过或利用代码。

---

## 2. 协议原理

群为 `Z_p^*` 中阶为素数 `q` 的子群，Pedersen 基为 `g,h`：

\[
C^{T}_{i,j}=g^{v^{T}_{i,j}}h^{r^{T}_{i,j}}\pmod p .
\]

对一条逐行对应 `(i_A, i_B)` 与关系 `Σ α_j v^A_{i_A,j} = v^B_{i_B,k} + c`，
核验方从公开承诺计算组合承诺：

\[
D=\prod_j (C^A_{i_A,j})^{\alpha_j}\cdot (C^B_{i_B,k})^{-1}\cdot g^{-c}\pmod p .
\]

代入承诺展开：

\[
D=g^{\,\sum_j\alpha_j v^A_{i_A,j}-v^B_{i_B,k}-c}\;
  h^{\,\sum_j\alpha_j r^A_{i_A,j}-r^B_{i_B,k}}
 =h^{R},\quad
 R=\sum_j\alpha_j r^A_{i_A,j}-r^B_{i_B,k}\pmod q,
\]

其中列值部分因关系成立而恰好消去（指数为 0）。于是“线性关系成立”等价于
“组合承诺 `D` 是 `h` 的幂且指数为盲因子差 `R`”。证明方对 `R` 做 Schnorr
知识证明：

1. 取随机 `k∈Z_q^*`，`T=h^k`；
2. 挑战 `e = SHA-256 扩展派生的标量`，输入为域标签 + 完整 canonical transcript
   （群参数、两表版本与字段顺序、系数、常数、行链接、本行涉及承诺、`D`、`T`），
   结果 `e mod q`；
3. 应答 `s = k + e·R mod q`。

核验方程：

\[
T \;\stackrel{?}{=}\; h^{s}\cdot D^{-e}\pmod p .
\]

- 证明不泄露 `R`：`s` 被均匀随机的 `k` 掩码（Schnorr 的诚实零知识，
  Fiat-Shamir 后为非交互证明）；
- 结合 Pedersen 的计算绑定性（`g,h` 离散对数关系未知），`D=h^R` 保证
  被承诺的列值满足该线性关系；
- 挑战把全部公开声明绑定进哈希，任何对版本/字段顺序/系数/常数/行对应/承诺/
  群参数的改动都会改变 `e`，使方程失败；另有独立的 `context_digest` 层把
  “上下文被搬运”精确报告为 `CONTEXT_MISMATCH`。

> 生成方在签发前会用秘密值按 `q` 复核关系，关系不成立时抛
> `RelationNotSatisfied`，不会产出证明；核验方完全不依赖该检查，
> 只依据公开数据与证明方程下结论。

---

## 3. 目录结构

```
workspace/
├── audit_relation/          # 实现包（仅标准库）
│   ├── __init__.py          # 公开 API 出口
│   ├── errors.py            # 异常类型
│   ├── group.py             # GroupParams、Miller-Rabin 素性测试、参数生成/校验
│   ├── pedersen.py          # Pedersen 承诺/打开/同态运算
│   ├── model.py             # 表头/公开表/秘密表/关系/行链接/证明/报告/错误码
│   ├── transcript.py        # 确定性 canonical 编码与 Fiat-Shamir 挑战
│   ├── protocol.py          # 证明生成与分层核验（核心）
│   ├── codec.py             # RelationProof JSON 往返
│   └── synthetic.py         # 固定弱合成参数（仅测试/演示）
├── tests/
│   ├── helpers.py                    # 合成数据构造共享助手
│   ├── test_group_params.py          # 群参数校验与素性工具（11 例）
│   ├── test_pedersen.py              # Pedersen 原语/同态/边界（8 例）
│   ├── test_relation_proof.py        # 主流程/规约/篡改/序列化/独立代数（14 例）
│   ├── test_binding_transplant.py    # 错绑报告与跨列顺序搬运/交错配对（16 例）
│   └── test_demo_script.py           # 子进程运行 demo.py（1 例）
├── demo.py                  # 五场景中文端到端演示
├── .gitignore
└── README.md
```

---

## 4. 运行方法

```bash
# 环境：Python 3.11.6（其它 3.10+ 大概率可用，未逐一验证）；无需 pip 安装任何依赖
python3 --version

# 运行全部 50 个测试（题面指定命令，-v 输出每个用例）
python3 -m unittest discover -s tests -v

# 只跑某个模块
python3 -m unittest tests.test_binding_transplant -v

# 运行端到端合成演示（正常/错绑/搬运/篡改/JSON 往返）
python3 demo.py
```

测试与演示全部使用本地合成整数数据与固定/播种随机数，不接触真实账户、
设备或外部系统，不发起任何网络请求。

---

## 5. 公开 API

所有公开符号从 `audit_relation` 顶层导出。

### 5.1 群与承诺

```python
from audit_relation import GroupParams, Pedersen
from audit_relation.synthetic import synthetic_group

group = GroupParams(p=..., q=..., g=..., h=...)   # 调用方给定群参数
group.ensure_valid()                               # 防御性校验，失败抛 GroupParamsError

ped = Pedersen(group)
C = ped.commit(value, blind=None, rng=None)        # C = g^value h^blind mod p
ped.verify_opening(C, value, blind)                # True/False
r = ped.random_scalar(rng=None, nonzero=False)      # Z_q 内随机标量
```

`GroupParams` 还提供 `exponent(base, exp)`（指数自动 mod q）、`multiply`、
`inverse`、`is_subgroup_element`、`reduce_order`、`fingerprint`；
`generate_group_params(q_bits=32, rng=None)` 可生成 `p=2q+1` 型合成参数
（仅测试用）。

### 5.2 表、关系与行对应

```python
from audit_relation import (
    TableHeader, PublicTable, SecretTable, make_secret_table,
    Relation, Term, RowLink, resolve_link, resolve_links, links_by_audit_sequence,
)

header_a = TableHeader(table_id="table-A", version="A-v1",
                       field_order=("debit", "tax"))   # 列顺序即列下标语义
header_b = TableHeader("table-B", "B-v1", ("total",))

relation = Relation(
    a_terms=(Term(column=0, coefficient=1), Term(column=1, coefficient=2)),
    b_column=0,
    constant=7,                                       # 任意整数，内部 mod q
)

# 证明方秘密表：values 与 blinds 均为 行×列；blinds 缺省时按格独立随机生成
secret_a = make_secret_table(header_a, audit_ids_a, values_a,
                             group=group, rng=random.Random(1))
secret_b = make_secret_table(header_b, audit_ids_b, values_b,
                            group=group, rng=random.Random(2))
public_a, public_b = secret_a.public(group), secret_b.public(group)

# 逐行对应：优先按 (审核编号, 出现序号) 自动配对；也可用下标显式构造
links = links_by_audit_sequence(secret_a, secret_b)
link0 = resolve_link(public_a, public_b, a_row=0, b_row=0)
```

`RowEndpoint(audit_id, row_index, sequence)` 中 `sequence` 是该审核编号在本表
按行位置的出现序号（从 1 起）。同一审核编号多行时，`(audit_id, sequence)`
与 `row_index` 共同消歧；链接集合中任一侧行下标不得重复。

### 5.3 证明生成与核验

```python
from audit_relation import prove_relation, verify_relation, prove_single_row, verify_row

proof = prove_relation(group, relation, links, secret_a, secret_b, rng=random.Random(3))
# proof.links 与 proof.rows 按位置一一对应；proof.rows[i] 是 RowProof

report = verify_relation(group, relation, public_a, public_b, proof)
# 也可传入合规方自己认定的对应链接：
report = verify_relation(group, relation, public_a, public_b, proof, links=my_links)

assert report.ok                      # 所有行绑定+上下文+Schnorr 方程全部通过
for row in report.results:             # RowResult
    print(row.position, row.code, row.ok,
          row.binding_ok, row.context_ok, row.equation_ok, row.detail)
report.assert_ok()                    # 失败时抛 ProofVerificationError

# 单行入口（用于“单条行证明”场景）
row_proof = prove_single_row(group, relation, link0, secret_a, secret_b, rng=...)
row_result = verify_row(group, relation, link0, public_a, public_b, row_proof)
```

### 5.4 证明序列化

```python
from audit_relation import proof_to_json, proof_from_json
text = proof_to_json(proof)           # 仅公开字段 + 行链接坐标
restored = proof_from_json(text)
verify_relation(group, relation, public_a, public_b, restored)
```

### 5.5 核验结果码（稳定字符串）

| 代码 | 含义 |
| --- | --- |
| `OK` | 绑定、上下文摘要、Schnorr 方程全部有效 |
| `ROW_INDEX_OUT_OF_RANGE` | 链接行下标超出表行数 |
| `LINK_METADATA_MISMATCH` | 链接声明的审核编号与表内实际值不符 |
| `AUDIT_SEQUENCE_MISMATCH` | 同审核编号下出现序号未逐行对应（或元数据序号错误） |
| `AUDIT_ID_MISMATCH` | 甲乙对应行审核编号不同 |
| `DUPLICATE_ROW_BINDING` | 同一甲/乙行被多个链接引用 |
| `CONTEXT_MISMATCH` | 证明绑定的版本/字段顺序/系数/常数/群参数/行链接与当前上下文不一致（证明被搬运） |
| `PROOF_MALFORMED` | 证明字段类型或标量范围非法、nonce 不在子群 |
| `PROOF_INVALID` | Schnorr 方程不成立（承诺/应答被篡改或关系为假） |
| `PROOF_COUNT_MISMATCH` | 链接数与证明行数不一致 |

异常类型：`GroupParamsError`、`TableFormatError`、`SpecError`、
`RowBindingError`、`RelationNotSatisfied`、`ProofGenerationError`、
`ProofVerificationError`（均继承 `AuditRelationError`）。

---

## 6. 最小可运行示例（摘录自测试/演示）

```python
import random
from audit_relation import (
    GroupParams, TableHeader, Relation, Term,
    make_secret_table, links_by_audit_sequence,
    prove_relation, verify_relation,
)
from audit_relation.synthetic import synthetic_group

group = synthetic_group()
group.ensure_valid()

ha = TableHeader("A", "A-v1", ("debit", "tax"))
hb = TableHeader("B", "B-v1", ("total",))
rel = Relation((Term(0, 1), Term(1, 2)), b_column=0, constant=7)

# 100 + 2*5 = 103 + 7
sa = make_secret_table(ha, ["AUD-001"], [[100, 5]], group=group, rng=random.Random(1))
sb = make_secret_table(hb, ["AUD-001"], [[103]],   group=group, rng=random.Random(2))

links = links_by_audit_sequence(sa, sb)
proof = prove_relation(group, rel, links, sa, sb, rng=random.Random(3))
report = verify_relation(group, rel, sa.public(group), sb.public(group), proof)
assert report.ok
print(report.summary())
```

---

## 7. 验证范围与实测记录

### 7.1 自动化测试（实际执行）

执行命令（工作区根目录，Python 3.11.6，macOS Darwin）：

```bash
python3 -m unittest discover -s tests -v
```

最近一次完整结果（全部代码定稿后，题面原命令）：

```
$ python3 -m unittest discover -s tests -v
...
Ran 50 tests in 0.200s

OK
```

（更早一次同内容运行耗时 0.181–0.183s；耗时随机器负载略有波动。）

50 个用例全部通过，分布：

| 测试文件 | 用例数 | 覆盖内容 |
| --- | ---: | --- |
| `tests/test_group_params.py` | 11 | 内置/极小参数校验；`q,p` 素性；`q∤p-1`、生成元阶错误、基相同、越界、类型错误均被拒；合成参数生成；模阶规约与群运算 |
| `tests/test_pedersen.py` | 8 | 承诺与手算公式一致；错误值/盲因子打不开；加法/标量同态；`0/q-1/-1` 边界规约；同值不同独立盲；盲因子区间与单元格独立性 |
| `tests/test_relation_proof.py` | 14 | 5 行（含同审核编号 3 行与 `0、q-1` 边界）全过；逐行直验；固定种子可复现；`q+1/q+2/q+7` 等价整数跨写法验证；负系数关系；假关系签发被拒；承诺/应答篡改；畸形证明；跨群参数失败；JSON 往返；证明 JSON 不含秘密盲因子；**测试内用原始 `pow` 独立重算 `D` 与教科书方程并验证 `D=h^R`** |
| `tests/test_binding_transplant.py` | 16 | 同审核编号互换两条乙行 → 位置 0/1 报 `AUDIT_SEQUENCE_MISMATCH` 且其余行 OK；跨审核编号错绑报 `AUDIT_ID_MISMATCH`；重复绑定报 `DUPLICATE_ROW_BINDING`；乙侧缺序号行抛错；**两个审核编号行交错排列时按 `(审核编号,序号)` 正确配对且交错错绑被报告**；跨字段顺序（含承诺列同步置换与仅改标签两种）、改版本、改乙表字段名、改系数、改常数、换另一行承诺、换链接、JSON 往返后搬运——全部拒绝且 `CONTEXT_MISMATCH/PROOF_INVALID` 与方程假值均有断言 |
| `tests/test_demo_script.py` | 1 | 子进程运行 `demo.py`，断言退出码 0、输出含 `DEMO_OK` 与各场景错误码、stderr 为空 |

另外执行 `python3 -m compileall -q audit_relation demo.py tests` 通过
（`COMPILE_OK`）。

### 7.2 端到端演示（实际执行）

`python3 demo.py` 实际输出结论为 `DEMO_OK`，五个场景的实测行为：

1. **正常核验**：5 行全部 `code=OK`，`binding/context/equation=True`；
   其中 `AUD-001` 三行共享审核编号、含 `q-1` 等边界值；
2. **同编号互换行**：报告 `2/5` 失败，位置 0/1 为 `AUDIT_SEQUENCE_MISMATCH`，
   明细给出双方行下标、审核编号与序号；位置 2/3/4 仍 `OK`；
3. **跨列顺序搬运**：调换 `field_order` 并同步置换承诺列后，
   `code=CONTEXT_MISMATCH, context_ok=False, equation_ok=False`；
4. **篡改承诺**：替换第 0 行第 0 列承诺为另一合法群元素，
   `code=PROOF_INVALID, context_ok=True, equation_ok=False`
   （说明上下文摘要与密码学方程分层生效）；
5. **JSON 往返**：序列化 1461 字节，反序列化后整批核验通过。

### 7.3 验证边界（如实说明）

- 以上均为**本地合成数据与离线功能/代数正确性测试**；未对真实审计表、
  真实签名体系或生产群参数做任何验证，也未进行任何网络访问。
- 内置群参数仅 32 位阶，密码学强度不具实际安全意义；测试验证的是协议
  构造、绑定逻辑与错误处理的正确性，不是抗攻击强度。
- 未实现“表已签认”的数字签名/身份认证环节：题面将其作为前提（两份表
  已签认），本模块假设核验方拿到的表头、审核编号与承诺矩阵来自已认证
  渠道；签名验证、传输加密、密钥管理不在本次范围。
- Fiat-Shamir 挑战使用 SHA-256 计数器扩展到 `q` 位后 `mod q`；
  在真实强群参数下应结合部署的哈希到标量规范（必要时加域分隔与
  `hash_to_scalar` 拒绝采样），当前实现已带域标签与协议版本。
- 未使用也未安装任何第三方依赖；测试与演示不生成攻击载荷。

---

## 8. 设计要点备注

- **确定性 transcript**：canonical JSON 使用 `sort_keys=True`、无空白、
  拒绝 `NaN`，所有整数按给定阶规约后入哈希，保证生成方与核验方字节一致、
  跨语言可复现。
- **分层错误报告**：绑定层（审核编号/序号/下标/查重）先于上下文摘要层
  （搬运检测）再于 Schnorr 方程层（篡改/假关系）判定；每行独立出结果，
  一批中部分行失败不影响其它行的结论与定位。
- **Rng 可注入**：所有随机源接受带 `randrange` 的对象（测试用
  `random.Random(seed)` 复现，生产默认 `secrets.SystemRandom()`）；
  盲因子按单元格独立抽取。
- **乘法群记号**：本实现以 `Z_p^*` 素数阶子群承载协议；`GroupParams`
  把群运算集中在一处，若后续需要椭圆曲线群，可按同一接口替换后端
  （承诺/证明/transcript 逻辑无需改动）。
