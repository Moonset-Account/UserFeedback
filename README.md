# 正关系代数执行器（袋语义 + 来源溯源）

一个纯本地、零依赖的小型正关系代数执行器。支持**投影、袋并、等值连接**，
为基表行分配永久编号，并对每条输出元组同时给出：

1. **当前多重度**（bag multiplicity，派生路径总数）；
2. **全部包含极小来源集合**（minimal witnesses，支撑该元组存在的极小基表行编号集合）；
3. **最小删除集合**（minimal hitting sets，整体删除后该元组彻底消失、且自身关于包含关系极小的编号集合）。

仅使用 Python 3.11 标准库，离线、确定性运行，不访问任何外部系统。

## 语义约定

- 基表是袋（bag）：值完全相同的两行拥有不同的永久编号，因此是不同来源。
- 行编号在 `Database` 内单调分配、全局唯一，删除后**永不复用**。
- 投影与连接都保留袋多重度；袋并把两侧派生直接相加。
- 等值连接为自然连接风格：输出 = 左表全部列 + 右表非连接键列，
  右表连接键不重复输出（单键自连接输出即该键本身）。
- **自连接**中同一基表行可以左右各用一次；来源集合是编号的*集合*，
  同一编号在 witness 中只出现一次，因此删除该编号时左右用途同时失效。
- 较大的支持集合即使被更小集合包含，仍计入 `witness_counts` 并贡献多重度；
  但它不会出现在 `minimal_witnesses` 中。
- 最小删除集合等价于极小 witness 族的**极小击中集（超图横贯）**：
  击中全部极小 witness 即击中全部派生路径。

## 公开 API

包名：`ralgebra`

### 数据与库

| 名称 | 说明 |
| --- | --- |
| `Row(id, values)` | 不可变基表行：永久编号 `id` 与值元组 `values` |
| `Database(schemas=None)` | 命名基表的袋集合 |
| `db.add_relation(name, columns)` | 建表（列名不可重复、至少一列） |
| `db.insert(relation, values) -> int` | 追加一行，返回永久编号 |
| `db.delete(relation, row_id) -> None` | 按编号撤回；重复撤回抛 `KeyError` |
| `db.rows(relation) -> list[Row]` | 当前存在的行（按编号升序） |
| `db.row_ids(relation=None) -> list[int]` | 当前编号；不给表名则返回全库编号 |
| `db.restrict(keep) -> Database` | 仅保留给定编号的拷贝（编号不变，计数器延续），用于模拟删除而不改原库 |
| `db.schema(name) -> list[str]` | 列名 |

### 查询计划节点（均继承 `Node`）

| 节点 | 构造 | 含义 |
| --- | --- | --- |
| `Base(relation)` | 基表扫描 |
| `Project(child, columns)` | 投影到给定列（可重排、可重复列） |
| `BagUnion(left, right)` | 袋并；两侧列名必须完全一致，否则 `ValueError` |
| `EquiJoin(left, right, left_keys, right_keys=None)` | 等值连接；`right_keys` 缺省与 `left_keys` 同名；支持多键与自连接 |

节点方法：

- `node.schema(db) -> list[str]`：输出列名，并做完整模式校验；
- `node.run(db) -> dict[tuple, Result]`：执行计划，仅含当前存在的输出元组；
- `node.explain(db, target) -> Result`：对任一给定元组复算来源证据，
  不存在时返回多重度 0、证据与删除集合均为空的 `Result`。

模块级便捷函数：`evaluate(node, db)`、`explain(node, db, target)`，
以及工具函数 `inclusion_minimal(sets)`、`minimal_hitting_sets(family)`。

### 结果对象 `Result`（frozen dataclass）

| 字段 | 含义 |
| --- | --- |
| `tuple_value` | 输出元组 |
| `multiplicity` | 当前袋多重度（= `sum(witness_counts.values())`） |
| `minimal_witnesses` | 全部包含极小来源集合（`frozenset[int]` 的有序元组） |
| `minimal_deletions` | 全部最小删除集合（极小击中集） |
| `witness_counts` | 每个不同来源集合的派生次数；被包含的大集合仍在此贡献多重度 |
| `exists()` | 多重度是否大于 0 |

边界约定：对不存在的元组调用 `explain`，返回
`multiplicity=0, minimal_witnesses=(), minimal_deletions=(), witness_counts={}`。
`minimal_hitting_sets` 对空族返回 `(frozenset(),)`（空删除即可）；
族中含空集时返回空元组（空 witness 无法被删除破坏）。

## 运行方法

要求 Python 3.11（开发与验证环境为 3.11.6），无需安装任何依赖。

```bash
# 运行全部测试（题目指定方式）
python3 -m unittest discover -s tests -v

# 端到端演示（合成数据）
python3 demo.py
```

## 最小示例

```python
from ralgebra import Database, Base, EquiJoin, Project, explain

db = Database({"R": ["a", "b"], "S": ["b", "c"]})
r1 = db.insert("R", (1, 10))
r2 = db.insert("R", (1, 10))  # 同值、不同永久编号
s1 = db.insert("S", (10, 90))

plan = Project(EquiJoin(Base("R"), Base("S"), ["b"]), ["a", "c"])
res = explain(plan, db, (1, 90))
# multiplicity == 2
# minimal_witnesses == (frozenset({r1, s1}), frozenset({r2, s1}))
# minimal_deletions == (frozenset({s1}), frozenset({r1, r2}))

db.delete("R", r1)  # 单行撤回，r1 编号永不复用
explain(plan, db, (1, 90)).multiplicity  # 1
```

## 验证范围

全部测试仅使用本地合成数据，不接触真实账户、设备或外部系统，
不包含任何攻击、漏洞利用或绕过内容。共 33 个测试，分布在 `tests/`：

- `test_base_project_union.py`：永久编号区分同值行、投影保袋、
  列重排/重复列、袋并加多重度与证据合并、模式不一致报错、空关系。
- `test_join_selfjoin.py`：等值连接的袋乘积与输出模式、多键连接、
  左右异名键、无匹配键、嵌套投影、连接与袋并混合；
  自连接同一行左右复用只记一个编号、按单编号删除同时消灭两侧用途、
  被包含大集合仍贡献多重度。
- `test_containment.py`：包含关系下的极小 witness 与多重度贡献、
  极小击中集在合成集合族上的击中性与极小性、空族/含空集/单集合边界。
- `test_updates_interleave.py`：插入/撤回交错执行、编号不复用、
  重复撤回报错且不破坏状态、对已给结果反复 `explain` 与全量执行一致、
  `restrict` 模拟删除且不改变原库。
- `test_boundary.py`：空库上的各类计划、编号单调性与复用禁止、
  宽度/未知表/未知列/空键等输入校验、重复列名建表拒绝。
- `test_empirical_properties.py`：内置一个**独立朴素袋求值器**
  （只算值、不涉及编号与溯源），在固定随机种子生成的 40 个随机实例、
  20 个随机自连接实例及手工嵌套计划上做穷举复核：
  - P1 执行器多重度 == 朴素求值器计数；
  - P2 每个极小 witness 保留时元组存在、去掉其中任一编号后不再支撑（包含极小性）；
  - P3 每个最小删除集合删除后元组消失、缺任一编号则不再消失（极小性），
    且与每个极小 witness 相交；
  - P4 `witness_counts` 之和等于多重度。

此外，开发期还对 `minimal_hitting_sets` 用 3000 个随机集合族做了
与暴力枚举（枚举宇宙的全部子集再做包含极小化）的一次性交叉验证，结果完全一致；
该交叉验证通过临时脚本执行，未固化进仓库。

## 已知范围限制

- 等值连接输出若出现同名非键列（如多列自连接）会显式抛出 `ValueError`，
  需要在计划中先投影/改名以消除歧义；单列键自连接无此问题。
- 袋并要求两侧列名顺序完全一致；列名不同但宽度相同不会自动对齐。
- 极小击中集计算为精确枚举，输入规模按教学/小型研究库设定；
  族中集合数量很大时属于超图横贯的固有组合复杂度。
