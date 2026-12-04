# 费用矩阵整分舍入算子（`cents_rounding`）

把「部门 × 资源池」费用矩阵从高精度单位精确转换为**整分**的算子。每行是一个部门
（行主键），每列是一个资源池（列主键）；退款使金额可以为负。实现仅使用
Python 3.11 标准库，所有决策都基于 `fractions.Fraction` 与任意精度整数，
**不使用浮点**，也不联网、不安装依赖。

## 1. 题面语义（实现口径）

设单元格精确值为 `a[i][j]`（可为负、可为高精度小数/分数）。

1. **每格取精确值相邻的整分**：可选值为 `floor(a)` 与 `ceil(a)`。
   负数按数学向下取整，例如 `-1.2` 的相邻整分是 `[-2, -1]`；精确值本身是整数时
   只有唯一值。
2. **调用方给定的已定合计**：`fixed_row_totals` / `fixed_col_totals` 中指定的
   行/列，其舍入后合计必须**恰好等于**给定整分。
3. **调用方锁定的单元格**：`locked` 把某格固定到指定整分；该值必须是该格的相邻
   整分之一（否则作为冲突返回）。
4. **其余行/列合计只能在相邻两整数中选**：未指定的行 `i`，其舍入后行合计
   `Σ_j x[i][j]` 必须属于 `[floor(Σ_j a[i][j]), ceil(Σ_j a[i][j])]`；列同理。
   注意：逐格取相邻整分并不自动保证合计落在该相邻对中（例如两个 `0.6` 都取
   `0` 时行合计为 `0`，而精确行和 `1.2` 的相邻整数是 `{1,2}`），因此这是显式
   约束，由网络模型强制。
5. **两级目标**：先最小化全表绝对舍入误差 `Σ_{i,j}|x[i][j]-a[i][j]|`；在所有
   同优方案中，按主键顺序 `(row_pk, col_pk)` 做字典序最小，得到**唯一**结果。
   默认主键顺序为键的升序（字符串/整数的自然序；混合类型按类型名+字符串确定性
   排序），也可用 `row_order` / `col_order` 显式指定。
6. **守恒**：任何可行结果都满足 `Σ_j x[i][j] = row_totals[行]`、
   `Σ_i x[i][j] = col_totals[列]`，且全表行合计之和等于列合计之和；负合计同样
   成立。
7. **不可行对账**：若约束（典型如「锁定一格」）导致无解，算子不抛异常，而是返回
   `RoundingResult(ok=False, conflicts=[...])`，其中 `conflicts` 是一组
   **相互冲突的边际限制**（删除法得到的包含极小不可行核心），每条带类型、人类
   可读说明和数值边界（精确值、相邻整分、要求合计、可达区间等），供对账。

## 2. 运行方法

环境：Python 3.11.6（实测于 macOS Darwin），仅标准库。

```bash
# 在本工作区根目录运行全部测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 运行内置合成演示（正常场景 + 一个锁冲突场景）
python3 -m cents_rounding
```

测试目录中的 `tests/support.py` 是独立的暴力枚举 oracle（枚举所有 0/1 舍入
选择），不是包的一部分。

## 3. 公开 API

包入口 `cents_rounding` 导出：

```python
from cents_rounding import round_cost_matrix, round_records, RoundingResult, ConflictItem
```

### `round_cost_matrix(...) -> RoundingResult`

```python
round_cost_matrix(
    matrix,                       # {row_key: {col_key: value}} 或 list[list[value]]
    row_keys=None,                # list[list] 形态必填；mapping 形态可给键全集
    col_keys=None,
    *,
    fixed_row_totals=None,        # {row_key: int 整分}
    fixed_col_totals=None,        # {col_key: int 整分}
    locked=None,                  # {(row_key, col_key): int} 或 {row_key: {col_key: int}}
    row_order=None,               # 显式行主键顺序（同时决定输出顺序与字典序扫描）
    col_order=None,               # 显式列主键顺序
)
```

`value` 接受 `int`、`str`（十进制如 `"0.6"`、`"-1.2"` 或分数如 `"1/3"`）、
`decimal.Decimal`、`fractions.Fraction`；`float` 会经 `str()` 转换以保留其十进制
本意。给定合计与锁定值必须是整数分（整数值的 `Decimal`/`Fraction` 也可）。
未知主键、形状不匹配、合计非整数等调用方输入错误抛出 `ValueError`；数学上的
约束冲突通过返回值报告。

### `round_records(records, *, row_field="department", col_field="resource_pool",
                  amount_field="amount", **kwargs) -> RoundingResult`

关系（记录字典列表）入参的便捷算子；要求 `(row_field, col_field)` 唯一。
返回同一个 `RoundingResult`，新关系用 `result.to_records(...)` 取出。

### `RoundingResult` 主要字段

| 字段 | 含义 |
| --- | --- |
| `ok: bool` | 是否找到可行最优舍入 |
| `row_keys` / `col_keys` | 按主键顺序排列的行/列键 |
| `matrix: tuple[tuple[int,...],...]` | 新关系的整分矩阵（与键顺序对齐）；失败时为 `None` |
| `values: dict[(r,c), int]` | 新关系的 `(主键,主键) -> 整分` 映射（属性） |
| `row_totals` / `col_totals` | 输出矩阵实际行/列合计（整数） |
| `exact_row_totals` / `exact_col_totals` | 精确合计（`Fraction`，供审计） |
| `total_abs_error: Fraction` | 最小化后的全表绝对舍入误差 |
| `scaled_primary_cost` / `scale` | 主目标的整数缩放值与公分母 |
| `tie_break_order` | 参与字典序决胜的自由格 PK 扫描顺序 |
| `conflicts: list[ConflictItem]` | 不可行时的冲突边际限制集合 |
| `reason: str` | 不可行原因摘要 |
| `diagnostics: dict` | 求解/冲突诊断（迭代次数、MUS 核心 cid、割边证据等） |

方法：`to_records(row_field="department", col_field="resource_pool",
amount_field="amount_cents")` 返回新关系记录列表；`to_jsonable()` 返回可
JSON 化的视图（`Fraction` 渲染为字符串）。

### `ConflictItem`

字段：`cid`、`kind`（如 `locked_cell`、`fixed_row_total`、
`adjacent_row_total`、`fixed_col_total`、`adjacent_col_total`、
`cell_adjacent_margin`、`row_cell_margin_envelope` 等）、`message`、
`limits`（数值边界字典）、`row_key`、`col_key`；`to_dict()` 序列化。

### 最小示例

```python
from cents_rounding import round_cost_matrix

result = round_cost_matrix(
    {"D01": {"P01": "0.6", "P02": "-1.2"},
     "D02": {"P01": "2.5", "P02": "-0.3"}},
    fixed_row_totals={"D02": 2},
    locked={("D01", "P01"): 1},
)
assert result.ok
for rec in result.to_records():
    print(rec)

bad = round_cost_matrix(
    {"D1": {"P1": "0.6"}},
    fixed_row_totals={"D1": 1},
    fixed_col_totals={"P1": 1},
    locked={("D1", "P1"): 0},          # 锁定取 floor，与两个已定合计冲突
)
assert not bad.ok
print([(c.kind, c.message) for c in bad.conflicts])
```

## 4. 实现思路（`cents_rounding/core.py`）

- **精确二进制化**：对非整数格令 `lo=floor(a)`、`f=a-lo∈(0,1)`，决策
  `b∈{0,1}`，输出 `x=lo+b`；该格绝对误差为 `f + b(1-2f)`。去掉与决策无关的
  常数 `Σf` 后，主目标等价于最小化整数线性和 `Σ D_ij b_ij`，其中
  `D = SCALE·(1-2f)`，`SCALE` 取所有系数分母的最小公倍数。
- **下界环流网络**：节点为 `S、各行 R_i、各列 C_j、T`。
  - `S→R_i` 的 `[lo,hi]` 编码行合计边际：已定合计为 `[rb,rb]`；未指定为
    `[floor(F_i), ceil(F_i)]` 对应的二进制余量区间（宽度 ≤1）。
  - `R_i→C_j` 容量 `[0,1]`、费用 `D_ij` 编码单元格二选一；锁定格改为
    `[z,z]`；精确整数格不设变量。
  - `C_j→T` 对称编码列边际；`T→S` 为大容量环流边。
  - 用经典下界变换（超源/超汇 + Dinic 最大流）判定可行性并重建初始流。
- **全局最优**：从可行环流出发，用 SPFA（Bellman-Ford 父链提取 + 负环费用
  校验，Bellman-Ford 作为兜底）寻找负残环并按瓶颈增广消去，直到残网无负环；
  由线性费用环流的最优性判据，得到主目标全局最优。
- **主键字典序唯一**：设自由格数为 `N`，按 PK 扫描排名 `k=0..N-1` 赋位权
  `2^(N-1-k)`，把边费用改为 `W = 2^N·D + 位权`。因主目标差至少为 1 个整数
  单位、而位权项总差不超过 `2^N-1`，标量最小化严格等价于
  「先最小化 `ΣD b`，再最小化 PK 顺序二进制位向量」，无需多次求解即得到唯一
  结果。
- **冲突诊断**：
  - 本地矛盾（锁定值不在相邻整数内、已定合计超出所有格相邻选择可达的合计包络）
    直接返回成对的冲突边际限制（调用方限制 + 对应单元格/行列包络）。
  - 全局不可行时，对每个命名约束（行边际、列边际、锁定格）做删除法
    MUS（minimal unsat core）提取：依次尝试放宽该约束并重跑可行性，若仍不可行
    则丢弃该约束，否则保留；最终核心满足「核心本身不可行、删除任一成员即可行」。
    同时记录不可行流的残量割跨边作为对账证据。

## 5. 验证范围与实测证据

以下均为本工作区本地合成数据，使用题面命令实际执行；最近一次完整运行结果为
**25 个测试全部 OK**（`python3 -m unittest discover -s tests -v`，约 0.5s）。

- **正常场景**：单格就近舍入（`0.6→1`、`0.4→0`）、半值平局按 PK 取小
  （`0.5→0`）；全整数矩阵（含负整数）原样返回且误差为 0；`Decimal` 与 29 位
  长小数串的精确处理；负退款矩阵（`-1.2`、`-0.3` 等）的相邻整数与守恒；
  list-of-lists 输入、`round_records` 关系输入与自定义字段名/JSON 视图。
- **边界**：单格矩阵；精确整数行/列；负的精确合计（如 `-1.5` 的相邻对
  `[-2,-1]`）；整数格与分数格混排（`5`、`-2` 固定，`+0.5/-0.5` 列和恰为 0
  时的交错决胜）；键乱序插入与整数主键数值排序；`row_order` 覆盖默认排序；
  未知键/错误形状/非整数合计的 `ValueError`。
- **多优与交错约束**：2×2 全 `0.5`（每行/列精确和为整数 1，可行解仅两个置换
  矩阵）验证字典序唯一结果为反对角 `((0,1),(1,0))` 且重复运行一致；
  `tests/test_rounding.py::TestRandomizedOracle` 用固定种子生成 **240 个**
  1–3 维随机实例（随机正负分数、整数格、随机已定行/列合计、随机锁定，包含
  故意不可行配置），与独立的 `2^N` 全枚举 oracle 逐格比对矩阵、误差与可行性
  结论；另有 **4 个种子 4×4 用例**（每例最多 2^16 种分配）与全枚举一致。
- **冲突对账**：单锁与已定行/列合计矛盾的标准场景，断言 `ok=False`、冲突集合
  同时包含 `locked_cell` 与行/列合计限制、报告确定性、去掉锁后恢复可行；
  锁值越界、整数格错锁、已定合计超出可达区间、负数列冲突均有专门断言；
  `TestConflictCoreProperties` 用 120 个激进随机约束压力确认凡 oracle 判定
  不可行的请求都返回 ≥2 条冲突；`TestMusCoreMinimality` 白盒复核 3 个案例的
  核心**本身不可行且删除任一成员即可行**，且公开结果与核心一致。
- **规模与稳定性**：种子 24×24（含 3 个已定合计与 2 个锁定）实测约 0.08s
  完成，两次结果完全一致，行/列守恒与所有约束断言通过。更大规模的本地基准
  （非测试断言）显示 50×50 约 3–4s、80×80 无约束约 66s（SPFA 负环消去
  迭代约 300–340 次）；题面测试与本仓断言的规模上限为 24×24。

**未覆盖/局限**：未对接真实数据库或真实数据（题面要求本地合成验证）；未使用
第三方求解器；冲突核心给出的是一个包含极小不可行核心而非全部冲突组合；若输入
值无法被 `Fraction` 精确解析（如自定义对象）会抛出 `TypeError`。

## 6. 目录结构

```
.
├── README.md
├── .gitignore
├── cents_rounding/
│   ├── __init__.py      # 公开导出
│   ├── __main__.py      # python3 -m cents_rounding 演示
│   └── core.py          # 全部算子实现
└── tests/
    ├── support.py       # 暴力枚举 oracle（测试辅助）
    ├── test_rounding.py # 正常/边界/字典序/随机 oracle/性能
    └── test_conflicts.py# 冲突报告与 MUS 核心极小性
```
