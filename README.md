# bagquery —— 袋语义查询树等价对照库

用 Python 3.11（仅标准库）实现的小规模**袋语义（bag semantics）查询对照库**。
输入是由**列投影、等值连接、左外连接、去重、并集**组成的两棵查询树，以及每张
基表的候选元组、逐候选最大重数、可空列与唯一约束；库在约定输入范围内穷举
重数向量，判定两棵树是否等价；若不等价，按题面次序返回**最小实例**与两侧
输出的**重数差**。

- 运行环境：Python 3.11.6（开发与实测版本 `/usr/local/bin/python3`，
  Homebrew `python@3.11 3.11.6_1`），无第三方依赖、无网络访问。
- 规模硬边界（题面）：最多 3 张表、每表最多 4 个候选元组；重数上限随输入给出。

---

## 1. 语义约定（严格按题面）

| 主题 | 约定 |
| --- | --- |
| 袋语义 | 每个输出行携带非负整数重数；投影/连接/并集都保留并累加重复份 |
| 列投影 `Project` | 按 0-based 位置选列；不同输入行投影成同一行时重数相加 |
| 等值连接 `EquiJoin` | 条件为若干等值对的合取；匹配行重数相乘 |
| 连接空值 | 任一比较值为 `NULL`（Python `None`）时条件按**未知**处理：`NULL = NULL` 也不匹配 |
| 左外连接 `LeftOuterJoin` | 左行全部保留；未匹配左行的右列补 `NULL`，重数沿用左行；匹配时与内连接相同 |
| 去重 `Distinct` | 每个不同输出行恰好 1 份；同位置 `NULL` 视作相等（元组相等/哈希天然满足） |
| 并集 `Union` | **袋并**（等价 SQL `UNION ALL`），两侧重数相加；需要 SQL 式去重并集时写 `Distinct(Union(...))` |
| 可空列 | `TableSpec.nullable` 声明允许 `NULL` 的列；候选在非可空列出现 `NULL` 直接报 `SpecError` |
| 唯一约束 | 键中**所有列均非 NULL** 时，相同键的实际行数（含同一候选重复展开、不同候选撞键）不得超过 1；键含 `NULL` 的行不参与冲突，**允许多行含空键** |
| 共享取值 | 两棵树、树内对同一表的多次引用（如自连接）都使用同一个 `QueryDomain` 与同一向量构造出的同一个实例 |

---

## 2. 目录结构

```
workspace/
├── bagquery/                  # 库包（公开 API 见 __init__.py）
│   ├── __init__.py            # 统一导出
│   ├── errors.py              # BagQueryError / SpecError / QueryShapeError
│   ├── model.py               # Bag、DiffEntry、Relation、TableSpec、QueryDomain、有序向量枚举与约束判定
│   ├── ast.py                 # Scan/Project/EquiJoin/LeftOuterJoin/Distinct/Union、schema_of、query_from_dict
│   ├── evaluate.py            # 袋语义求值器
│   ├── checker.py             # check_equivalence / 最小反例 / BoundaryInfo / EquivalenceReport
│   ├── io.py                  # spec_from_dict / problem_from_dict / load_problem（JSON 输入）
│   ├── cli.py / __main__.py   # `python -m bagquery check <problem.json> [--json]`
│   └── testing.py             # 测试/示例辅助构造
├── tests/
│   ├── test_bag_model.py           # 袋、规格校验、向量次序、唯一约束（20 例）
│   ├── test_evaluate.py           # 五类算子 + 空值规则 + 共享引用（20 例）
│   ├── test_checker.py             # 最小性/字典序平局/边界报告/约束口径/最大规模（9 例）
│   ├── test_duplicate_left_rows.py # 题面点名场景：仅两份相同左表行可区分（4 例）
│   ├── test_io_cli.py              # JSON 夹具、字典建树、CLI（7 例）
│   ├── test_random_crosscheck.py   # 160 个随机合成域 × 独立朴素预言机交叉复核（1 例测试）
│   └── fixtures/mandated_case.json # 题面场景的声明式输入
├── examples/
│   └── duplicate_left_case.py      # 题面场景的逐向量演示脚本
└── README.md
```

---

## 3. 运行方法

在工作区根目录（本 README 所在目录）执行：

```bash
# 题面指定的验证命令（实测：Ran 61 tests ... OK）
python3 -m unittest discover -s tests -v

# 不带 -v 的摘要
python3 -m unittest discover -s tests

# 题面点名场景的可运行演示（会逐向量打印两侧袋结果与最终最小反例）
python3 examples/duplicate_left_case.py
# 该查询对确实不等价，脚本按惯例以退出码 1 结束；打印内容即为判定证据

# 对 JSON 题面运行 CLI（人类可读报告；找到反例时退出码 1，等价时 0）
python3 -m bagquery check tests/fixtures/mandated_case.json
python3 -m bagquery check tests/fixtures/mandated_case.json --json
```

测试仅使用标准库与本地合成数据，不联网、不安装任何依赖。

---

## 4. 公开 API

所有公开名字都从 `bagquery` 顶层导出：

```python
from bagquery import (
    Bag, DiffEntry, Relation, Instance,
    TableSpec, QueryDomain,
    Scan, Project, EquiJoin, LeftOuterJoin, Distinct, Union,
    evaluate, evaluate_on_vector, schema_of, query_from_dict,
    check_equivalence, find_counterexample,
    EquivalenceReport, Counterexample, BoundaryInfo,
    TableSpec, SpecError, QueryShapeError, BagQueryError,
    load_problem, problem_from_dict, spec_from_dict,
)
```

### 4.1 定义输入域

```python
TableSpec(
    name="L",                              # 表名，域内唯一
    columns=("k", "u", "a"),              # 列名，非空且唯一
    candidates=((1, None, "x"),),         # 1..4 个候选元组，顺序即“给定候选顺序”
    caps=(2,),                             # 与候选等长的逐候选最大重数（非负整数）
    nullable=frozenset({"u"}),            # 允许 NULL 的列
    unique_keys=(("k", "u"),),             # 唯一键（列名元组），可为多个
)

# 所有候选共用一个上限时：
TableSpec.uniform_cap("R", ("k", "b"), ((1, "y"),), cap=1)

domain = QueryDomain((left_spec, right_spec))   # 1..3 张表
domain.slots          # 展平后的槽位：(L#0, R#0)，顺序 = 表顺序 × 候选顺序
domain.caps_vector()  # (2, 1)
domain.raw_vector_count()   # Π(cap_i+1) = 6
list(domain.iter_vectors()) # 按 (总行数, 向量字典序) 排列的全部向量
domain.build_instance((2, 1))          # -> {表名: Relation(columns, Bag)}
domain.constraint_problems_for_vector((2, 1))  # -> () 或违规说明元组
```

### 4.2 构造查询树（列引用为 0-based 位置下标）

```python
joined = EquiJoin(
    left=Scan("L"),
    right=Scan("R"),
    on=((0, 0),),          # L 的第 0 列 = R 的第 0 列；多条件为合取
)
q1 = Project(joined, columns=(2, 4))           # 取连接输出的第 2、4 列
q2 = Distinct(Project(joined, columns=(2, 4)))

# 其余节点
LeftOuterJoin(left, right, on=((0, 0),))
Union(q1, q2)                                  # 袋并，要求两侧元数相同
schema_of(q1, domain)                           # 计算输出列名模式并校验形状
```

### 4.3 求值与对照

```python
from bagquery import evaluate, check_equivalence

relation = evaluate(q1, domain.build_instance((2, 1)))
relation.bag.as_dict()     # {('x', 'y'): 2}

report = check_equivalence(domain, q1, q2)
report.equivalent          # False
ce = report.counterexample
ce.vector                  # (2, 1)
ce.total_base_rows         # 3
ce.vector_label            # '(L#0=2, R#0=1)'
ce.instance                # 实际 Instance（Relation + Bag），两棵树共用
ce.diff                    # (DiffEntry(row=('x','y'), q1_count=2, q2_count=1), ...)
ce.to_dict()               # JSON 安全的完整反例（实例、两侧输出、重数差）
report.boundary            # BoundaryInfo：原始/合法/过滤/已求值向量数与每表边界
report.describe()          # 中文完整边界 + 结论的可读文本
report.to_json()           # 机器可读 JSON

find_counterexample(domain, q1, q2)          # 只返回 Counterexample | None
check_equivalence(domain, q1, q2,
                  enforce_constraints=False) # 不做唯一约束过滤的无约束口径
```

`DiffEntry` 字段：`row`（输出行元组，`None` 即 NULL）、`q1_count`、
`q2_count`、`delta = q1_count - q2_count`。

### 4.4 声明式 JSON 输入

```bash
python3 -m bagquery check path/to/problem.json --json
```

```json
{
  "tables": [
    {
      "name": "L",
      "columns": ["k", "u", "a"],
      "candidates": [[1, null, "x"]],
      "max_multiplicities": [2],
      "nullable": ["u"],
      "unique_keys": [["k", "u"]]
    }
  ],
  "queries": {
    "q1": { "op": "project", "columns": ["a", "b"],
            "child": { "op": "join", "on": [["k", "k"]],
                       "left":  { "op": "scan", "table": "L" },
                       "right": { "op": "scan", "table": "R" } } },
    "q2": { "op": "distinct",
            "child": { "op": "project", "columns": ["a", "b"],
                        "child": { "op": "join", "on": [["k", "k"]],
                                   "left":  { "op": "scan", "table": "L" },
                                   "right": { "op": "scan", "table": "R" } } } }
  }
}
```

字典建树（`query_from_dict` / `problem_from_dict` / `load_problem`）中，
列引用既可以是整数位置下标，也可以是列名字符串（在所在子节点输出模式中
必须唯一；连接条件的左右列分别在各自子树模式中解析）。算子别名包括
`join/equi_join/inner_join`、`left_join/left_outer_join`、
`union/union_all`、`dedup` 等；表重数上限也支持统一标量
`"max_multiplicity": 2`。

---

## 5. 最小反例选择与“完整检查边界”

1. 槽位按 **表输入顺序 → 表内候选给定顺序** 展平为
   `(k_{L#0}, k_{L#1}, …, k_{R#0}, …)`；每个 `k_i ∈ [0, cap_i]`。
2. 枚举次序严格为键 `(Σ k_i（基表总行数）, k 向量字典序)` 升序
   （生成器按总行数分层、层内递归按槽位升序产出，与
   `sorted(product(...), key=lambda v:(sum(v), v))` 逐向量一致，
   该一致性有专门测试）。
3. 默认先剔除违反唯一约束的向量（可空列在规格构造时校验）；被剔除数量
   与原始/合法向量数都写入 `BoundaryInfo` 并在 `report.describe()` 中
   说明。`enforce_constraints=False` 可切换为全向量口径。
4. 每个合法向量只构造一次实例，两棵树在同一实例上求值并比较袋；
   第一个不一致向量即题面要求的最小反例（等价于在全部反例中取
   `(总行数, 向量)` 最小者，随机交叉复核用独立穷举实现验证了这一点）。
5. 若全部合法向量一致，报告给出完整检查边界：表数/候选数/槽位顺序、
   每表列与可空列、候选元组与上限、唯一约束、`Π(cap_i+1)` 原始向量数、
   约束过滤数、实际求值数与语义约定。

---

## 6. 题面点名场景：只有两份相同的左表行才能区分的查询

`tests/test_duplicate_left_rows.py` 与 `examples/duplicate_left_case.py`
固定了三组查询对，其中主场景（亦在 `tests/fixtures/mandated_case.json`
与 CLI 中复现）：

- 左表 `L(k,u,a)`：唯一候选 `(1, NULL, 'x')`，`cap=2`，
  `nullable=["u"]`，`UNIQUE(k,u)`；
- 右表 `R(k,b)`：唯一候选 `(1,'y')`，`cap=1`；
- `q1 = SELECT L.a, R.b FROM L JOIN R ON L.k=R.k`（袋，保留重数）；
- `q2 = SELECT DISTINCT L.a, R.b FROM L JOIN R ON L.k=R.k`。

实测有序枚举（`python3 examples/duplicate_left_case.py`）：

```
vector=(0, 0) total=0 q1={} q2={} -> 一致
vector=(0, 1) total=1 q1={} q2={} -> 一致
vector=(1, 0) total=1 q1={} q2={} -> 一致
vector=(1, 1) total=2 q1={('x', 'y'): 1} q2={('x', 'y'): 1} -> 一致
vector=(2, 0) total=2 q1={} q2={} -> 一致
vector=(2, 1) total=3 q1={('x', 'y'): 2} q2={('x', 'y'): 1} -> 差异
```

库返回的最小反例为向量 `(L#0=2, R#0=1)`（基表总行数 3）：左表恰有
**两份相同行** `(1,NULL,'x')`，因唯一键含 NULL 而合法；两侧差异为
`('x','y'): q1=2, q2=1, delta=+1`。所有更早的向量（包括只有一份左表行
的 `(1,1)`）两侧都一致——即该查询组只能由两份相同左表行区分。
专项测试还覆盖了更纯粹的单表 `Project(L.v)` vs `Distinct(...)`
（最小反例 `(2,)`，总行数 2）以及左外连接未匹配 NULL 补全场景
（最小反例 `(2,0)`，差异行 `('x', None): 2 vs 1`），并反向验证
左表 `cap=1` 时同一查询对在整个 4 向量域内等价。

---

## 7. 验证范围与实测证据

所有证据均来自本工作区实际执行（Python 3.11.6，macOS/Darwin）：

1. **`python3 -m unittest discover -s tests -v`：61 个用例全部通过**
   （`Ran 61 tests in ~0.25s — OK`，进程退出码 0）。分布：
   - `test_bag_model.py`（20）：袋合并/差异/含 NULL 与混合类型的确定性
     排序；规格校验（元数、非可空 NULL、未知列、重复列、非法 cap、
     3 表/4 候选上限、表名唯一）；枚举次序与
     `sorted(product, key=(sum,lex))` 对 7 组 cap 序列逐向量一致；
     实例展开/槽位合并/越界拒绝；唯一约束的重复候选、跨候选撞键、
     含空键多行允许。
   - `test_evaluate.py`（20）：投影重数合并与重复列；内连接重数相乘、
     多条件合取、空条件笛卡尔积；连接 NULL 未知（双侧 NULL 不匹配、
     合取中 NULL 断链）；左外连接的 NULL 补全、未匹配重数保持、
     多右匹配相乘、匹配行不补 NULL；Distinct 折叠重数与同位置 NULL
     相等；Union 袋加和与跨侧重叠、`Distinct(Union(...))`；
     同表两次扫描共享同一袋（自连接 3×3=9）；未知表/元数错误。
   - `test_checker.py`（9）：最小反例的 `(总行数, 向量)` 选择与
     同层字典序平局（含 `(0,2)` 先于 `(2,0)`、不均 cap 的总层数优先）；
     等价结论的完整边界计数与中文报告/JSON；唯一约束把 9 向量域收缩到
     4 合法向量并恢复等价、`enforce_constraints=False` 仍能找到
     `(0,2)`；**上限规模冒烟：3 表 × 4 候选、cap 全 1 的 4096 个向量
     约 0.16s 检查完毕**；形状错误清晰抛出。
   - `test_duplicate_left_rows.py`（4）：第 6 节三组场景 + cap=1
     反向等价对照，全部断言到具体向量与 `DiffEntry`。
   - `test_io_cli.py`（7）：JSON 夹具端到端得到 `(2,1)` 与差异；
     报告可 JSON 序列化；列名歧义报错；缺查询报错；CLI 人类/JSON
     输出与退出码（差异=1、等价=0）。
   - `test_random_crosscheck.py`（1 个测试方法，内含 160 个固定种子
     随机案例，种子 `20261202`）：随机生成 1–2 表、1–3 候选、
     cap 0–2、随机可空列/唯一键，以及深度受控、形状合法的随机查询树
     （覆盖全部五类算子与同表重复引用）；用**独立的朴素列表语义
     预言机**（展开重复行 + 嵌套循环 + `dict.fromkeys` + `Counter`，
     `itertools.product` 暴力选最小反例，约束判定独立重写）逐案例比对
     合法向量数、最小反例向量、两侧完整计数与 diff。实测
     **160 例中 138 例非等价、22 例等价，全部一致**；并断言非等价
     案例数 ≥ 40，确保交叉验证确实覆盖反例路径。
2. **示例脚本** `python3 examples/duplicate_left_case.py` 实际输出与
   第 6 节一致（6 个向量逐层核对，首个差异为 `(2,1)`）。
3. **CLI** `python3 -m bagquery check tests/fixtures/mandated_case.json --json`
   实际输出包含完整 `boundary`（`raw_vector_count=6,
   valid_vector_count=6, filtered=0, evaluated=6`）与
   `counterexample.vector=[2,1]`、两侧输出 `[["x","y"],2]` /
   `[["x","y"],1]` 及 `delta=1`（命令以退出码 1 表示检出差异）。
4. 全部源码通过 `python3 -m compileall bagquery tests examples`。

未做的事（如实说明）：未在题面上限之外（如 cap 很大导致
`Π(cap_i+1)` 爆炸）做性能/内存压测；库本身不限制向量总数，复杂度为
`O(V · E)`，`V=Π(cap_i+1)` 为向量数、`E` 为单棵树一次求值的
袋迭代代价；题面“足够小的实例”与本任务合成输入均在可穷举范围内
（上限配置 4096 向量实测约 0.16s）。

---

## 8. 设计口径与扩展说明

- 列引用采用位置下标而非全局列名，避免连接后同名列歧义；字典输入层提供
  无歧义列名解析，歧义时明确报错并给出可用下标。
- `Union` 明确为袋并；若上层输入把“并集”定义为 SQL `UNION`（自带
  去重），用 `Distinct(Union(left, right))` 组合即可，测试中已有覆盖。
- 库只实现题面规定的判定与防御性校验，不包含任何攻击/利用载荷；
  不读取凭据、不访问网络、不上传材料、不安装依赖。
