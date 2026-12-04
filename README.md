# 增量候选键模块（candidate_keys）

数据迁移场景下，从旧表中发现**真正足以标识每一行的最小唯一列组（候选键）**，
并在按事务到来的增删改中增量维护。纯 Python 3.11 标准库实现，无第三方依赖。

## 解决的问题

- 输入最多 **16 列**、稳定行号、按事务到来的插入 / 删除 / 更新。
- 每列有独立的**等值归并表**（merge table），未登记的值按自身等值。
- 带空值的键支持两种表级策略：
  - `nulls_equal=True`：两个空值视为相等；
  - `nulls_equal=False`（默认）：某列只要有一方为空就忽略该列上的比较，
    即含空的行对不会污染不含该列的列组。
- 返回**包含意义下的全部最小唯一列组**，并对每个最小键删去其中任一列，
  给出冲突的两个稳定行号（证人）。
- 每次 `commit` 返回相对上次提交**新增 / 消失**的最小键。
- 支持命名保存点与嵌套保存点的**回滚**；回滚后不残留本次已删除行
  所产生的任何键证据。

## 算法

列组用 n 位掩码表示（n ≤ 16，共 2^n 个）。对任意两行计算其 agreement
掩码 A（在哪些列上按本列规则相等），则 A 的全部子掩码列组都被该冲突行对
污染。每个列组维护一个冲突行对集合：

- 列组唯一 ⇔ 冲突集为空；
- 最小唯一 ⇔ 自身唯一，且删去任意一列后的真子集都不唯一；
- 最小键的证人直接取自其真子集冲突集中的一个行对。

前向 `insert / delete / update` 按行对增量增减冲突集；保存点保存当时的
**行表深快照**，`rollback` 恢复快照并整体重建冲突集——这条权威恢复路径
在结构上保证不可能保留已删除行的过期证据，也不存在日志重放顺序问题。

## 公开 API

```python
from candidate_keys import CandidateKeyEngine, KeyWitness, CommitResult

engine = CandidateKeyEngine(
    column_names=["a", "b", "c"],
    merge_tables={0: {1: "x", 2: "x"}, "b": {"p": "P"}},  # 可按索引或列名
    nulls_equal=False,
)
```

### 事务与写入

| API | 说明 |
| --- | --- |
| `begin(name=None) -> str` | 开启事务或建立可嵌套的命名保存点 |
| `commit() -> CommitResult` | 提交；无活动事务时自动开启并提交空事务 |
| `rollback(name=None)` | 回滚到命名保存点，或回滚整个当前事务 |
| `insert(row_id, values)` | 插入稳定行号；重复行号抛 `ValueError` |
| `delete(row_id)` | 删除；未知行号抛 `KeyError` |
| `update(row_id, values)` | 整行替换，行号保持稳定 |

写入操作在无活动事务时会自动开启一个匿名事务。

### 查询

| API | 说明 |
| --- | --- |
| `minimal_keys() -> list[tuple[int, ...]]` | 全部最小唯一列组（列索引元组，升序） |
| `minimal_key_masks() -> list[int]` | 同上，以位掩码返回 |
| `is_unique(columns) -> bool` | 给定列组当前是否唯一 |
| `conflict_pairs(columns) -> set[tuple[int, int]]` | 该列组上取值相同的冲突行对（副本） |
| `witnesses_for(columns) -> list[KeyWitness]` | 最小键每删一列对应的冲突行号对 |
| `all_witnesses() -> list[KeyWitness]` | 当前全部最小键的证人 |
| `get_row(row_id)` / `row_count()` | 行数据与行数 |

`KeyWitness` 字段：`key`、`removed_column`、`row_a`、`row_b`。
`CommitResult` 字段：`minimal_keys`、`appeared`、`disappeared`、`witnesses`。

边界约定：空表与单行表上，空列组 `()` 本身唯一且是最小键（不足两行，
无证人）；列数必须 1 ≤ n ≤ 16，否则构造抛 `ValueError`。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

## 验证范围

测试位于 `tests/`，并包含一个与增量实现完全独立的朴素暴力参考实现
`tests/oracle.py`（枚举全部行对 × 全部列组重算冲突集与最小键）做对拍。

- `test_basic.py`：最小键发现、包含意义最小性、超集不重复上报、
  证人指向真实冲突、按索引/列名给归并表、完全重复行无键。
- `test_nulls.py`：两种空值策略，含双方为空与一方为空；空值相等时
  含空列组的证人；与参考实现对拍。
- `test_incremental.py`：跨提交的新增/消失差异、空事务、增删改交错、
  复合最小键的出现与证人、重复行号/列数/未知行等错误路径。
- `test_savepoint.py`：嵌套保存点部分回滚、插入/删除/更新/混合操作
  回滚、**删除期间零证据且回滚后逐掩码精确恢复**、提交后保存点清空。
- `test_boundary.py`：16 列上限（2^16 个列组容器）、17 列与 0 列拒绝、
  空表/单行表/两行边界、列索引越界。
- `test_stress.py`：固定种子的 400 步随机增删改（两种空值模式 + 归并表
  + 约 10% 空值），每一步都与参考实现逐掩码对拍；以及 25 轮随机保存点
  回滚对拍。固定种子保证结果可复现。

所有验证均基于本地合成数据，未访问任何真实目标或外部服务。
