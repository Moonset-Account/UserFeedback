# access_path_planner — 部分索引访问路径规划器

用 Python 3.11（仅标准库）实现的关系数据库访问路径规划器。输入表的可空整数列
及其值域、表级 `CHECK` 约束、带参数的查询条件、至多 8 个部分索引及各自扫描
成本；规划器在**全表扫描**与**多个部分索引合并（按主键去重、回表复查）**之间，
选择成本最低且**对参数范围内每一种绑定都不漏行**的方案，并能为指定的不可用
索引组合给出一条合法行与参数作为反例依据。选出的计划还可以在本地合成的具体
表上与全表查询逐行核对。

## 实现的语义（与题面一致）

- 谓词支持比较（`=`、`!=`/`<>`、`<`、`<=`、`>`、`>=`）、`IS NULL` /
  `IS NOT NULL`，以及三值逻辑的 `AND` / `OR` / `NOT`；参数写作 `:name`。
- 三值逻辑采用 SQL 语义：比较任一操作数为 `NULL` 得 `UNKNOWN`；
  `NOT UNKNOWN = UNKNOWN`；`AND`/`OR` 分别取 `FALSE < UNKNOWN < TRUE`
  序的最小/最大值。
- **`CHECK` 为 `UNKNOWN` 时行仍合法**：一条 `CHECK` 仅在条件为 `FALSE` 时
  违规（`TRUE`/`UNKNOWN` 都放行）。例如 `CHECK (x >= 0)` 允许 `x IS NULL`
  的行。
- **部分索引只收录谓词恰好为 `TRUE` 的行**：谓词为 `FALSE` 或 `UNKNOWN`
  的行都不在索引中。因此 `x >= 0` 索引不含 `x IS NULL` 的行。
- 查询 `WHERE` 只接受谓词为 `TRUE` 的行（`UNKNOWN` 行被过滤）。
- 合并计划的完整性条件：对任意参数绑定（在声明区间内）和任意满足全部
  `CHECK`（非 `FALSE`）的行，若查询为 `TRUE`，则该行至少属于所选索引中的
  一个（即至少一个索引谓词为 `TRUE`）。执行时并集按主键去重，再回表用
  真实绑定重算查询谓词；去重与回表不会丢行。
- 成本模型：全表扫描成本取 `table_scan_cost`；索引合并成本为所选各索引
  `scan_cost` 之和（每个索引扫描一次）。成本相同时候选按“索引合并优先、
  索引数少、名称字典序”确定性决胜。

## 运行方法

要求 Python 3.11.6（开发与实测版本），无第三方依赖、无需联网或安装包。

```bash
# 1) 运行全部测试（题目要求的命令）
python3 -m unittest discover -s tests -v

# 2) 运行题面示例的端到端演示（打印候选计划、反例依据、16 个绑定的逐行核对）
python3 -m access_path_planner
```

实测记录（本机 Python 3.11.6, macOS）：`python3 -m unittest discover -s tests`
共 **73 个测试全部通过**，耗时约 2.1 秒；`python3 -m access_path_planner`
退出码 0。

## 快速上手（公开 API）

```python
from access_path_planner import (
    Column, Parameter, IndexSpec, PlannerConfig, Planner, ConcreteTable,
    Plan, evaluate_evidence,
)

config = PlannerConfig(
    columns=[
        Column("id", 1, 1000, nullable=False),   # 主键列也在列清单中，必须 NOT NULL
        Column("x", -10, 100, nullable=True),    # 可空整数列 + 闭区间值域
    ],
    primary_key="id",
    checks=["x >= 0"],                            # 表级 CHECK，字符串或 AST 均可
    query="x IS NULL OR x = :p",                  # 带参数的查询
    parameters=[Parameter("p", -5, 10)],          # 参数绑定范围（闭区间）
    indexes=[
        IndexSpec("idx_x_nonneg", "x >= 0", 10.0),
        IndexSpec("idx_x_null",   "x IS NULL", 3.0),
        IndexSpec("idx_x_positive", "x > 0", 5.0),  # 在 x=0 处有边界缺口
    ],
    table_scan_cost=100.0,
)

result = Planner(config).plan()
print(result.best)
# Plan(kind='index_merge',
#      index_names=('idx_x_nonneg', 'idx_x_null'), cost=13.0)

# 指定的不可用组合 -> 一条合法行 + 参数作为依据（完整组合返回 None）
w = result.witness_for(("idx_x_nonneg",))
print(w.summary())
# legal row (id=1, x=None); parameters {:p=0}; query=TRUE;
# CHECKs [x >= 0=UNKNOWN]; index predicates [idx_x_nonneg=UNKNOWN]

# 手工构造的证据元组也可以独立复核
assert evaluate_evidence(
    config, ("idx_x_positive", "idx_x_null"),
    {"id": 2, "x": 0}, {"p": 0},
) is True   # x=0 落在 x>0 与 x IS NULL 两个索引的缺口上
```

在具体合成表上逐行核对（参数范围小时默认枚举全部绑定）：

```python
table = ConcreteTable(config, [
    {"id": 1, "x": None},   # CHECK 下合法（UNKNOWN），非负索引漏收
    {"id": 2, "x": 0},      # 0 边界：x>0 索引漏收
    {"id": 3, "x": 1},
    {"id": 4, "x": 7},
    {"id": 5, "x": 42},
    {"id": 6, "x": 100},
])

report = table.verify(result.best)          # 对 p∈[-5,10] 的全部 16 个绑定
print(report.ok)                            # True
print(report.summary())                    # verified 16/16 bindings

# 也可以执行任意计划并查看索引命中集、并集、回表丢弃的行
execution = table.execute(
    # 故意选有缺口的组合
    Plan(
        kind="index_merge",
        index_names=("idx_x_positive", "idx_x_null"), cost=8.0,
    ),
    {"p": 0},
)
print(execution.matched_pks)                # [1]，而全表查询为 [1, 2]
```

合成数据助手：`boundary_table(config)`（NULL/端点/0 的边界组合，自动过滤
违反 CHECK 的行并分配主键）、`random_legal_table(config, n_rows, seed)`
（确定性种子随机合法表）、`iter_bindings / all_bindings /
critical_bindings / verification_bindings`（绑定枚举与边界套件）。

## 公开 API 一览

| 符号 | 作用 |
| --- | --- |
| `Tri` / `tri_not` / `tri_and` / `tri_or` | 三值逻辑枚举与运算 |
| `parse_predicate(text)` / `render(expr)` / `ParseError` | 谓词解析与 SQL 式渲染 |
| `eval3(expr, row, params)` | 单行单绑定的精确三值求值 |
| `Column(name, lo, hi, nullable)` | 可空整数列与闭区间值域 |
| `Parameter(name, lo, hi)` | 查询参数的绑定区间 |
| `IndexSpec(name, predicate, scan_cost)` | 部分索引（谓词为字符串或 AST） |
| `PlannerConfig(...)` | 规划输入；构造时做名称/引用/数量/成本校验（索引 ≤ 8） |
| `Planner(config).plan()` / `plan_access_paths(config)` | 枚举全部 ≤255 个子集并选最优 |
| `PlanResult.best / reports / report_for / witness_for` | 最优计划、全部候选报告、反例 |
| `Witness.row / .parameters / .query_truth / .check_truth / .index_truth` | 反例证据 |
| `CounterexampleSolver(config).find(names)` | 底层反例搜索（可独立使用） |
| `evaluate_evidence(config, names, row, params)` | 独立判定一组行/参数是否为真反例 |
| `ConcreteTable(...)` | 本地具体表（校验域、主键唯一、CHECK 合法） |
| `ConcreteTable.execute(plan, binding)` / `.full_scan_pks(binding)` / `.verify(plan, bindings)` | 计划执行与逐行核对 |
| `boundary_table` / `random_legal_table` / `iter_bindings` 等 | 本地合成数据与绑定生成 |

## 规划器如何判定“不漏行”

`CounterexampleSolver` 把问题写成有限域上的存在性约束：是否存在列赋值
（`NULL` 或区间内整数）与参数绑定，使得

1. 每个 `CHECK` 的三值结果 ∈ {`TRUE`, `UNKNOWN`}；
2. 查询结果恰好为 `TRUE`；
3. 所选每个索引的谓词结果 ∈ {`FALSE`, `UNKNOWN`}（行不在任一索引中）。

搜索采用确定性回溯：变量按“被约束根表达式引用次数多、域小”优先；取值按
`NULL`（可空列）→ 谓词常量与 `0` → 域端点 → 两端交错的顺序惰性枚举，
便于首先命中边界反例。每个节点先用**可靠的抽象解释**（`possible_tris`，
对有限值域求表达式可能取到的三值集合；是真实可达值的超集）剪枝，根中变量
全部赋值时改用精确 `eval3`；叶子再用精确求值复核并构造 `Witness`。因此搜索
对声明的有限域是**完备**的：返回 `None` 即不存在反例（组合完整）。

复杂度上界为变量域基数的笛卡尔积（剪枝与常量优先序大幅缩减实际搜索）；
索引子集枚举为 `2^n - 1`，`n ≤ 8`，即最多 255 个组合。题面规模的合成域
（宽度几十到几百、列数 1–3）下整套测试约 2 秒；8 索引、域宽约 200 的
全量枚举实测约 0.3 秒。对百万级超宽域的“需穷举证明完整”的极端组合，
纯 Python 回溯可能较慢（实测个别矛盾证明约十几秒），但这不影响题目要求的
本地合成验证场景；若需要更大规模，可在 `PlannerConfig` 中收窄值域。

## 验证范围（全部来自实际执行与断言）

`tests/` 下 8 个测试文件、73 个测试方法：

- `test_trivalue.py`（10）：三值真值表；`NULL` 比较、`IS NULL`、`NOT`/`AND`/
  `OR` 的未知传播；`CHECK` 未知合法。
- `test_parser.py`（18）：全部比较算子、`IS [NOT] NULL`、`:param`、负数字面量、
  优先级与括号、大小写/空白、解析错误、渲染往返。
- `test_canonical_example.py`（10）：题面示例的完整断言——最优计划恰为
  `{idx_x_nonneg, idx_x_null}`（成本 13 < 全表 100）；`{idx_x_nonneg}` 的
  反例为合法行 `x=NULL, :p=0`（CHECK=UNKNOWN）；`{idx_x_positive,
  idx_x_null}` 的反例为边界行 `x=0, :p=0`；非法负行不能作证据；最优计划在
  具体表上对全部 16 个绑定与全表查询逐行一致；被否决的边界组合在 `p=0`
  时确实漏掉主键 2。
- `test_planner_rules.py`（17）：9 索引拒绝/8 索引 255 子集；重名与引用
  校验；成本最低选择、合并优于单个宽索引、全表扫描在更便宜或无完整组合时
  胜出；成本平局确定性；参数区间窄时完整、放宽后出现反例；三段交错索引 +
  `x=21` 点索引的缺口与最小完整组合。
- `test_execution_verification.py`（9）：并集按主键去重；回表复查过滤索引
  宽命中行；全表计划；CHECK/域/主键校验；边界表；种子随机合法表的确定性；
  **性质测试**：随机多列多索引表上，所有被判定完整的组合在 231 个绑定上
  都与全表查询逐行一致；验证器能发现有缺口组合的漏行。
- `test_witness_evidence.py`（6）：`NOT (x=:p)` 下 NULL 行不匹配、普通等值
  查询不需要空值索引；多个 CHECK 共同约束（第二个 CHECK 失败的行不是证据）；
  所有场景中每个不完整组合的 witness 都通过独立 `evaluate_evidence` 复核且
  取值落在声明域内。
- `test_solver_bruteforce.py`（2）：**差分测试**——120 个随机微型配置
  （随机列域/可空性/参数区间/谓词/CHECK/索引）与独立的朴素笛卡尔积暴力
  预言机逐组合比对“是否存在反例”，并在 40 个端到端随机配置上比对规划器
  所选成本是否等于预言机给出的最低完整成本；全部一致。
- `test_cli.py`（1）：以子进程运行 `python3 -m access_path_planner`，断言
  退出码 0、选中计划、两类反例文本、`missing_pks=[2]` 与 16 个绑定全部 OK。

复现实验的命令与结果即：

```bash
$ python3 -m unittest discover -s tests -v
...
Ran 73 tests in ~2.1s

OK
```

## 目录结构

```
access_path_planner/
  trivalue.py        # 三值逻辑
  expressions.py     # AST 与 SQL 渲染
  parser.py          # 词法 + 递归下降解析
  evaluator.py       # 精确 3VL 求值 + 有限域抽象解释
  model.py           # Column/Parameter/IndexSpec/PlannerConfig/结果类型
  solver.py          # 反例搜索（完备有限域判定）与证据复核
  planner.py         # 子集枚举与成本优化
  execution.py       # 具体表、计划执行、逐行核对、合成数据
  demo.py            # 题面示例场景与报告
  __main__.py        # python3 -m access_path_planner
tests/               # 上述 8 个测试文件
README.md
```

本实现只包含题面规定的防御性/规划逻辑，不涉及任何外部服务、凭据、网络访问或
依赖安装；所有数据均为本地合成数据。
