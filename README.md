# 保管室线性分片审批验收库 `custody_acceptance`

面向保管室场景的**验收库**：输入素数、线性分片矩阵、每行分片的持有人与
嵌套审批条件（任一 / 全部 / 至少 k 方到场），对不超过 12 方的名单枚举全部
参与者集合，逐一判断“该集合能否还原秘密”，并与“审批条件允许的集合”核对
是否**恰好相等**；定位**人数最少的差异**，对能还原的差异列出按行对齐的
**组合系数**，对不能还原的差异给出**两组秘密不同、所见份额完全相同的输入**
（含逐行手算等式），方便保管员手工复核。

- 语言：Python 3.11（实测环境 Python 3.11.6 / macOS Darwin）
- 依赖：**仅标准库**，无需 `pip install`，不联网
- 测试：`python3 -m unittest discover -s tests -v`，当前 **62 个用例全部通过**

---

## 目录

- [1. 数学模型](#1-数学模型)
- [2. 运行方法](#2-运行方法)
- [3. 输入格式（JSON）](#3-输入格式json)
- [4. 公开 API](#4-公开-api)
- [5. 报告结构与差异解读](#5-报告结构与差异解读)
- [6. 验证范围与实测证据](#6-验证范围与实测证据)
- [7. 边界与语义说明](#7-边界与语义说明)

---

## 1. 数学模型

设素数为 `p`，矩阵 `M` 为 `n × w` 整数矩阵（运算全部在域 `F_p` 中进行，
输入整数自动模 `p` 规约）。第 `i` 行对应一份分片，其持有人为
`holders[i]`；同一持有人可以出现多行（**一人多行**）。

一次分片选定秘密 `s ∈ F_p` 与本次分片共用的随机材料
`r₁,…,r_{w-1}`（所有行共用同一组随机值），第 `i` 行份额为

```
share_i = M[i][0]·s + Σ_{j=1..w-1} M[i][j]·r_j   (mod p)
          └─ 第一列乘秘密 ─┘   └──── 其余列乘本次分片共用的随机数 ────┘
```

当矩阵只有两列时，上式就是题面最直白的读法：**第一列乘秘密，余列乘一个
本次分片共用的随机数**（形如 `share_i = M[i][0]·s + M[i][1]·r`，
例如 `[[1, x_i]]` 的线性化 Shamir 分片）。

库还提供 `random_layout="single_random"` 兼容“所有余列都乘**同一个**随机
标量 `r`”的字面读法：此时有效随机系数为 `b_i = Σ_{j≥1} M[i][j]`，
代数判定在有效矩阵 `E = [M[:,0], b]` 上进行。默认
`random_layout="independent"` 把每个余列视为一个共用随机坐标（通用线性
矩阵方案）；两列矩阵下两种布局完全相同。

### 可还原性判定与组合系数

对参与者集合 `S`，设其持有行下标集合为 `R`，子矩阵 `A = M[R]`（或有效
矩阵 `E[R]`）。存在行组合系数 `c` 使

```
cᵀ · A = e₀ = (1, 0, …, 0)  (mod p)
```

当且仅当 `S` 能还原秘密：把系数作用于实际份额，随机项全部消去，
`Σ c_i·share_i = s`。库用模 `p` 的 Gauss-Jordan 消元求解
`Aᵀc = e₀`，相容时返回一组规范特解（自由变量取 0），并回代核验恒等式。

### 不可还原时的双输入见证

`e₀ ∉ rowspace(A)` 等价于存在核向量 `z` 满足 `A·z = 0` 且 `z₀ ≠ 0`。
库令 `z₀ = 1`（解 `A[:,1:]·z[1:] = -A[:,0]`），构造：

| 输入 | 秘密 | 随机材料 | 说明 |
|---|---|---|---|
| A | `s_A = 0` | 全 0 | 全部行份额均为 0 |
| B | `s_B = 1` | `z[1:]` | 在所见行 `R` 上 `A_R·z = 0`，故所见份额与 A 完全相同 |

两组输入的**秘密不同（0 vs 1）**，而集合 `S` 所见的行份额逐项相等；
报告同时给出两组输入对**全部矩阵行**算出的份额、核向量坐标以及每行的
代入等式（形如 `1×1 + 2×100 ≡ 0 (mod 101)`），保管员可逐行手算复核。

> 可还原性关于集合包含单调：若 `S` 可还原，则任意 `S' ⊇ S` 把新行系数
> 取 0 即可还原；审批条件由 AND/OR/阈值构成且无否定，同样单调。因此
> 枚举全部 `2^n` 个子集即可严格核对两个集合族是否相等。

---

## 2. 运行方法

工作区根目录即本 README 所在目录。

### 2.1 运行验收测试（题面指定命令）

```bash
python3 -m unittest discover -s tests -v
```

本次交付的实测结果（完整日志见 `validation/test_run.log`）：

```
Ran 62 tests in 2.233s

OK
```

### 2.2 运行本地合成演示

```bash
python3 examples/demo.py
```

依次运行 6 个内置合成场景，打印中文验收报告并执行场景预期自检；
实测日志见 `validation/demo_run.log`（6 个场景均输出
`[demo 自检通过]`）。

### 2.3 命令行验收一个 JSON 用例

```bash
python3 -m custody_acceptance examples/acceptance_input.example.json
# 机器可读 JSON 报告
python3 -m custody_acceptance examples/acceptance_input.example.json --json
# 存在差异时以退出码 1 结束（便于 CI 验收）
python3 -m custody_acceptance examples/acceptance_input.example.json --strict
# 输出写入文件
python3 -m custody_acceptance spec.json --out report.txt
```

随仓的 `examples/synthetic_cases.json` 是 6 个场景的用例数组，CLI 接受
单个用例对象或用例数组：

```bash
python3 examples/build_synthetic_cases.py      # 由内置场景重新生成 JSON（可选）
python3 -m custody_acceptance examples/synthetic_cases.json
```

CLI 退出码：`0` 分析成功（`--strict` 下且存在差异时为 `1`）；输入文件/
JSON/参数错误为 `2`。示例 CLI 文本输出存档于
`validation/cli_example.txt`。

---

## 3. 输入格式（JSON）

单个用例是一个 JSON 对象：

```json
{
  "name": "示例：一人多行交错的保管室验收",
  "prime": 101,
  "random_layout": "independent",
  "parties": ["甲", "乙", "丙", "丁"],
  "holders": ["甲", "乙", "甲", "丙", "丁"],
  "matrix": [[1, 1], [1, 2], [1, 3], [1, 4], [1, 5]],
  "condition": {
    "op": "threshold",
    "k": 2,
    "children": ["甲", "乙", "丙", "丁"]
  }
}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `prime`（或 `p`） | 是 | 素数模数；非素数报错 |
| `matrix` | 是 | `n×w` 整数矩阵，行=分片；所有行等长、`w≥1` |
| `holders` | 是 | 长度 `n` 的行持有人名单；同一名字可重复 |
| `condition`（或 `approval`） | 是 | 嵌套审批条件，见下 |
| `parties` | 否 | 显式参与方名单（≤12）；缺省取“持有人按首次出现顺序 ∪ 条件引用方” |
| `random_layout` | 否 | `"independent"`（默认，每余列一个共用随机坐标）或 `"single_random"`（余列共乘一个随机数） |
| `name` | 否 | 用例名称，默认“CLI 验收用例” |

### 审批条件 DSL

- 参与方叶子：`"甲"` 或 `{"op": "party", "party": "甲"}`
- 任一（OR）：`{"op": "any", "children": [...]}`
  别名：`"or"`、`"any_of"`、`"任一"`、`"任意"`；简写 `{"任一": [...]}`、`{"any": [...]}`
- 全部（AND）：`{"op": "all", "children": [...]}`
  别名：`"and"`、`"all_of"`、`"全部"`；裸列表 `[c1, c2]` 等价于 `all`
- 至少 k 方到场：`{"op": "threshold", "k": 2, "children": [...]}`
  别名：`"at_least"`、`"quorum"`、`"k_of"`、`"至少"`；
  支持 `{"op": "threshold", "k": 2, "parties": ["甲","乙","丙"]}`
  与简写 `{"至少": 2, "parties": [...]}`

阈值节点按“成立的子条件数 ≥ k”求值；子节点全是参与方叶子时，严格等于
“列明参与方中至少 k 人在场”。允许 `k=0`（空集合也满足）与 `k` 大于子节点
数（条件恒不成立），由验收报告如实反映。条件可任意深度嵌套。

---

## 4. 公开 API

包导入名：`custody_acceptance`。

```python
from custody_acceptance import (
    verify_acceptance, audit, LinearSharingScheme,
    parse_condition, evaluate_condition, describe_condition,
    is_prime,
)
```

### 4.1 一站式入口

```python
report = verify_acceptance(
    prime=101,
    matrix=[[1, 1], [1, 2], [1, 3], [1, 4], [1, 5]],
    holders=["甲", "乙", "甲", "丙", "丁"],
    condition={"op": "threshold", "k": 2,
               "children": ["甲", "乙", "丙", "丁"]},
    parties=["甲", "乙", "丙", "丁"],   # 可省略
    random_layout="independent",         # 或 "single_random"
    name="S3 一人多行",
)

report.matches                    # False：两个集合族不恰好相等
report.minimum_discrepancy_size  # 1
report.minimum_discrepancies[0].subset            # ("甲",)
report.minimum_discrepancies[0].discrepancy_kind  # "reconstruction_without_approval"
report.minimum_discrepancies[0].coefficients.coefficients  # (52, 50)
print(report.render_text())      # 中文报告
report.to_dict()                  # 全量 JSON 友好数据（含全部判定/系数/见证）
```

### 4.2 分步使用方案对象

```python
scheme = LinearSharingScheme(
    prime=101, matrix=M, holders=holders,
    parties=["甲", "乙", "丙", "丁"],
    random_layout="independent",   # 默认
    max_parties=12,                # 题面上限；显式调大可处理更多方
)

scheme.parties                 # ("甲", "乙", "丙", "丁")
scheme.rows_for(("甲",))       # (0, 2)：甲持有的两行（按矩阵行序）

coef = scheme.coefficients_for(("甲",))
coef.coefficients              # (52, 50)，与 row_indices=(0,2) 对齐
coef.identity                  # (1, 0)：cᵀM_R 恒等式核验
coef.expression()              # "52·份额[行0:甲] + 50·份额[行2:甲] ≡ 秘密 (mod 101)"
coef.combine([share_row0, share_row2])   # 直接组合实际份额得到秘密

scheme.can_reconstruct(("甲",))          # True
scheme.reconstruct_secret(("甲",), {0: y0, 2: y2})  # 支持行号->份额映射
# 或传入与 rows_for 对齐的份额序列

w = scheme.witness_for(("乙",))          # 仅对不能还原的集合调用
w.relation                 # (1, 50)：核向量 z=(1,-2^{-1})
w.input_a.secret           # 0；w.input_a.randomness = (0,)
w.input_b.secret           # 1；w.input_b.randomness = (50,)
w.seen_shares_a == w.seen_shares_b       # True
w.manual_checks            # 逐行手算等式字符串
```

也可以先用 `parse_condition(spec)` 得到条件树，再
`evaluate_condition(cond, present_set)` 单独求值；
`condition_party_names(cond)` 返回条件引用的参与方，
`condition_to_dict(cond)` 回转 JSON，`describe_condition(cond)` 生成
`至少2方(甲、乙、丙)` 这样的中文表达式。

### 4.3 报告对象

- `AcceptanceReport`
  - `parties`、`prime`、`random_layout`、`condition`（dict）
  - `total_subsets = 2^n`
  - `verdicts: tuple[Verdict, ...]`：按人数升序、同人数按名单顺序的全部判定
  - `discrepancies`：全部差异判定
  - `minimum_discrepancy_size: int | None`：最少差异人数；完全一致时为 `None`
  - `minimum_discrepancies`：达到最小人数的**全部**差异集合
  - `approved_only` / `scheme_only`：按方向筛选的差异元组
  - `counts`：`reconstructable`、`approved`、`reconstructable_and_approved`、
    `neither`、`approved_without_reconstruction`、
    `reconstruction_without_approval`、`matching`、`discrepancies` 等
  - `matches`（属性）：`len(discrepancies) == 0`，即两个集合族恰好相等
  - `to_dict()` / `render_text(max_detail=8)`
- `Verdict`：`subset`、`size`、`row_indices`、`reconstructable`、`approved`、
  `agrees`、`discrepancy_kind`（`None` /
  `"approved_without_reconstruction"` /
  `"reconstruction_without_approval"`）、`coefficients`、`witness`
- `Coefficients`：`prime`、`subset`、`row_indices`、`labels`
  （`"行i:持有人"`）、`coefficients`、`identity`、`rank`、`combine()`、`to_dict()`
- `IndistinguishabilityWitness`：`relation`、`relation_names`、
  `input_a`/`input_b`（`SharingInput`：`secret`、`randomness`、
  `shares`（全部行）、`row_labels`）、`seen_shares_a/b`、
  `seen_equal`、`manual_checks`、`to_dict()`

### 4.4 底层工具（也公开）

`is_prime(n)`（小素数试除 + 64 位确定性 Miller-Rabin）、`modinv(a,p)`、
`rref(mat,p)`、`solve_linear(coeffs,rhs,p,n_vars=None)`、
`matrix_rank(mat,p)`。

---

## 5. 报告结构与差异解读

每个差异都带验收材料，方向有二：

1. **`approved_without_reconstruction`（审批允许但方案不能还原）**——
   授权宽于分片能力：保管员按审批集合到场也拼不出秘密。报告附
   `IndistinguishabilityWitness`：两组秘密不同、所见份额相同的输入与
   逐行手算等式。
2. **`reconstruction_without_approval`（方案能还原但审批不允许）**——
   分片能力宽于授权（常见于一人多行、矩阵行秩结构意外）。报告附
   `Coefficients`：按行对齐的组合系数与 `cᵀM_R=e₀` 恒等式。

“人数最少的差异”指对称差中 `|S|` 最小的集合；报告列出该规模的**全部**
集合（例如 12 方场景中最小规模 2 时列出全部 `C(12,2)=66` 个二人集合）。
文本报告默认展开前 8 个明细，完整材料在 `to_dict()["minimum_discrepancies"]`
与 `["discrepancies"]` 中。枚举包含空集合：当审批含 `k=0` 等恒真条件时，
空集可能成为规模 0 的差异，其见证的“所见份额”为空序列（数学上仍成立）。

---

## 6. 验证范围与实测证据

### 6.1 测试文件（`tests/`，62 个用例）

| 文件 | 覆盖内容 |
|---|---|
| `test_field.py` | 素数判定（小素数、`2^61-1`、合数、布尔/负数）、模逆、RREF、方程组相容/矛盾/欠定/空矩阵 |
| `test_condition.py` | 字符串/dict/中文别名/简写、any/all/threshold 真值表、嵌套阈值计数、`k=0`、`k>子节点数`、名称去重、dict 往返、非法输入 |
| `test_scheme.py` | 手工推导系数 `(2,100)`、`(52,50)`、`(51,51,50)`；随机份额端到端恢复；见证核关系与独立重算；一人多行；三随机列；`single_random` 布局；`p=2`；空集见证；素数/矩形/持有人长度/元素类型/12 方上限/未知方等校验 |
| `test_audit.py` | 六个内置场景的集合族计数、最小差异规模与成员、双向分类、系数/见证载荷；`k=0` 空集差异；`k` 过大；条件引用零行方；显式名单校验；JSON 可序列化 |
| `test_property_crosscheck.py` | 固定种子随机：40 组随机矩阵/持有人分配 × 全部子集（>1000 个集合），用测试侧独立秩预言机核对可还原性，直接验证系数恒等式与端到端恢复、见证核关系与所见份额；20 组随机阈值的 audit 结论独立比对 |
| `test_cli.py` | 子进程真实运行 `python3 -m custody_acceptance`：文本/JSON 输出、`--strict` 退出码 0/1、坏输入退出码 2、用例数组 |
| `test_example_data.py` | 随仓 `examples/*.json` 数据文件经 CLI 规格解析与六场景预期核对 |

### 6.2 本地合成场景（`custody_acceptance/synthetic.py`）

| 场景 | 设计 | 实测结果（与独立手算一致） |
|---|---|---|
| S1 精确一致 | `[[1,x]]`, x=1,2,4；3 方各一行；条件=任意(全部两人) 的嵌套 | `matches=True`；可还原 4 集 = 审批 4 集；8 集全一致 |
| S2 审批过宽 | 同 S1 方案；条件=任一(甲,乙,丙) | 最小差异规模 1，3 个单人集合均为审批-only；甲行 `[1,1]` 见证 `z=(1,100)`，`1+1·100≡0` |
| S3 一人多行交错 | 持有人序 `甲,乙,甲,丙,丁`，x=1..5；审批至少 2 方 | 唯一最小差异 `{甲}`（规模 1，方案-only）；甲两行系数 `(52,50)`，`52·y₀+50·y₂≡s`；用 `s=7,r=11` 的份额 `(18,40)` 复核得 7 |
| S4 十二方差异 | 12 行 `[[1,x]]`, x=1..12；审批 6-of-12 | 枚举 4096 集；可还原 4083、审批 2510；差异 1573；最小规模 2，恰为 66 个二人集合（全方案-only） |
| S5 十二方精确 | 同 S4 矩阵；审批 2-of-12 | `matches=True`；4096 集全一致 |
| S6 嵌套交错见证 | 8 行三列 `[1,x,x²]`, x=1..8；持有人 `赵,钱,赵,孙,李,周,吴,钱`；条件=任一(全部(赵,钱), 至少2(孙,李,周), 吴) | 最小差异 `{吴}`（规模 1，审批-only）；吴行 `[1,7,49]` 见证 `z=(1,72,0)`，`1+7·72=505≡0 (mod 101)`；总差异 13（审批-only 7、方案-only 6），可还原 51、审批 52，与独立集合计数一致 |

### 6.3 实际执行证据

- 测试命令：`python3 -m unittest discover -s tests -v`
  → `Ran 62 tests in 2.233s` / `OK`，完整逐条日志：`validation/test_run.log`
- 演示命令：`python3 examples/demo.py` → 6 个场景自检全部通过：`validation/demo_run.log`
- CLI 示例：`python3 -m custody_acceptance examples/acceptance_input.example.json`
  → 报告含 `人数最少的差异规模为 1 人` 与系数 `c = 52 / c = 50`：`validation/cli_example.txt`
- CLI 六场景 JSON 数组（`examples/synthetic_cases.json`）经 `--json` 实际运行，
  六个报告的 `matches / minimum_discrepancy_size / discrepancies` 与上表一致
  （该全量 JSON 含全部判定留痕，体积较大，未存档；其正确性由
  `tests/test_example_data.py` 与 `tests/test_cli.py` 断言）。
- 随机交叉核对使用固定种子（`20261205`、`48043`），结果可复现。

> 说明：测试耗时随机器负载变化；上述 `2.233s` 为本次交付环境的实测值。
> 所有结论均来自上述命令的真实执行与断言；库不读取任何凭据、不访问网络、
> 不安装依赖。

---

## 7. 边界与语义说明

- **名单上限 12 方**：枚举复杂度为 `O(2^n)`，`n=12` 即 4096 个子集；
  构造方案/验收时超过 `max_parties`（默认 12）会抛出 `SchemeError`。
  确需更大名单可显式传 `max_parties`，但题面验收范围是 ≤12 方。
- **素数校验**：`prime` 必须是素数（小素数试除 + 确定性 Miller-Rabin）；
  矩阵元素必须是整数（布尔值与浮点拒绝），矩阵必须矩形非空，
  `holders` 长度必须等于行数，持有人名非空。
- **一人多行**：子集的行集合是该方名下**全部**行；系数按行返回并带
  `行i:持有人` 标签，避免同一人多行时混淆。
- **条件引用零行方**：条件中出现但不是任何行持有人的参与方会被自动并入
  枚举名单（持有 0 行）；显式传入 `parties` 时必须覆盖全部持有人。
- **随机列语义**：默认每个余列对应一个在一次分片中选定、对所有行共用的
  随机坐标（通用线性矩阵方案）；若实际方案是“所有余列共乘同一个随机数”，
  使用 `random_layout="single_random"`。两列矩阵（秘密列 + 单一随机列）
  在两种模式下完全等价，也是题面文字最直接对应的形态。
- 本库是题面规定的**防御性验收/核对工具**：只做线性代数判定与复核材料
  生成，不包含、也不生成任何攻击或规避载荷；其结论是代数事实，不构成
  对实际保管室密码学安全性的认证。
- 复现：在工作区根目录依次执行
  `python3 -m unittest discover -s tests -v`、
  `python3 examples/demo.py`、
  `python3 -m custody_acceptance examples/acceptance_input.example.json`
  即可看到全部验证结果。
