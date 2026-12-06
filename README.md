# stmt_audit — 语句级过渡表审计执行器

面向“数据审计订阅数据库每条语句的过渡表”这一需求的小型事务执行模块。它在
**一条语句 = 一个事务边界**的粒度上执行父/子两张表的批量更新或删除，并在语句
结束时统一检查唯一约束与外键约束，为每张表产出“语句开始时 / 结束时”的行像
（过渡表）。

纯 Python 3.11 标准库实现，无第三方依赖，仅用于本地合成数据验证。

## 运行

```bash
python3 -m unittest discover -s tests -v
```

## 公开 API

```python
import stmt_audit as sa
```

### 模式描述

* `sa.Table(name, columns, key_columns, *, row_id_column="__row_id",
  unique_columns=(), foreign_key=None, parent=None)`
  * `key_columns` 是**可修改的业务主键**，在检查时按唯一约束对待。
  * `row_id_column` 是稳定行号：它不是业务列，从不改变，也不随主键改名而改变。
  * `unique_columns` 可声明额外唯一键（如 `(("note",),)`）。
* `sa.Table.child_of(parent, *, name, columns, key_columns, fk_columns,
  row_id_column="__row_id", unique_columns=())` — 创建子表，外键列
  `fk_columns` 与父表 `key_columns` **逐位对齐**（支持复合键）。
* `sa.ForeignKey(child_columns, parent_columns)` — 也可手工构造。

### 操作与执行

* `sa.Update(table, row_id, values)` — 修改某行的一个或多个业务列。
* `sa.Delete(table, row_id)` — 删除某行。
* `sa.Database(parent, child, *, rows=...)` — 输入父、子表模式与初始行。
  * `rows` 形如 `{"parent": {row_id: {column: value}}, "child": {...}}`，
    也可用 `Table` 实例作键；也接受包含 `row_id_column` 的行字典列表。
  * 初始行必须完整（所有业务列）并满足约束，否则抛 `TableConfigError`。
* `db.execute(operations, *, statement_id=None)`（别名
  `execute_statement`）— 执行一条语句。`operations` 是单个操作或其可迭代
  集合。返回 `StatementResult`。

### 结果对象

* `StatementResult`
  * `committed`、`before_version`、`after_version`、`statement_id`。
  * `transitions: Mapping[str, TableTransition]` — **仅提交时非空**；失败时为空，
    即两表变化与所有待发过渡表通知一并撤去。
  * `violations: tuple[ConstraintViolation, ...]` — 失败原因（`UNIQUE` /
    `FOREIGN_KEY` / `INVALID_OPERATION`）。
  * `transition(table)`、`to_dict()`。
* `TableTransition` — 过渡表
  * `before: Mapping[row_id, RowImage]`、`after: Mapping[row_id, RowImage]`，
    两侧用**同一稳定行号**对齐；删除行只出现在 `before`。
  * `changes: tuple[RowChange, ...]`、`row_ids`、`change_for(row_id)`、
    `has_row`、`is_deleted`、`changes_by_row_id`、`to_dict()`。
  * 只包含本语句**实际受影响**的行：状态在语句前后确实不同的行。
* `RowChange` — 单行的完整变更：`before`、`after`（删除时为 `None`）、
  `causes`（`"user"` / `"cascade"`，可同时包含）。
* `StateSnapshot` / `db.snapshot()`、`db.rows(table)`、`db.row(table, row_id)`
  — 语句之间的只读提交状态。

## 语义要点

1. **稳定行号对齐**：行号来自输入，永不变化；主键改名不改变行号，过渡表两侧
   及用户操作都按行号定位。
2. **父键改名级联**：子行外键在**语句开始时的键空间**中被解析到它所指的父
   行，再写入该父行**语句结束时**的键。因此：
   * 交换两个父键（`P1→P2`，`P2→P1`）每条映射只计算一次，不会二次套用；
   * 同一父行在一句内多次改名，子行最终落到最终键；
   * 用户同句把子行显式改指到某起始态键时，随后仍会跟随该父行的最终键；
   * 若用户写入的外键值在起始态中不对应任何父行（例如同句刚创建的新键），
     则该值按“已是最终值”处理，交由语句结束时的外键检查判定。
3. **约束统一在语句结束时检查**：唯一（主键及各 `unique_columns`）与外键都只
   检查一次最终状态，因此语句内可安全出现瞬时的重复或悬空。
4. **原子回滚**：任一约束失败，整条语句的工作副本被丢弃，`transitions` 为空，
   版本号不变，下一条语句从原状态继续。
5. **一行只出现一次**：一行既被用户修改又被级联时，过渡表中仅有一条
   `RowChange`，`causes` 同时含 `user` 与 `cascade`；净效果为零的行（如改后
   又改回）不计入受影响行。

## 验证范围（本地合成数据）

`tests/` 覆盖：

| 文件 | 覆盖 |
| --- | --- |
| `test_statement_basics.py` | 单操作更新/删除、级联、多操作单语句、版本与语句号、快照只读与深拷贝 |
| `test_cascade_and_swap.py` | 父键互换、同句多次改名、用户改与级联同现（只出现一次）、用户改指后级联、改子+改父交错 |
| `test_constraints.py` | 主键/额外唯一键、语句内瞬时重复可提交、外键悬空、删父前移走子行、失败回滚不发布任何过渡表且下一条语句从原状态继续 |
| `test_composite_and_interleaved.py` | 复合键（跨区域同值）、复合键互换、复合键唯一冲突、连续三条语句的行像衔接、回滚后无级联残留 |
| `test_transition_shape.py` | 净效果为零的行、指向同句新键、指向起始态键再被级联、before/after 行号对齐、删除行、深拷贝隔离、`to_dict()` |
| `test_validation.py` | 模式校验（外键形状、主键列、行号列、初始行完整性与一致性、重复行号）、行不存在/未知列/未知表的语句级失败、空语句 |
| `test_row_id_and_readme.py` | 自定义稳定行号列、README 示例（互换） |

尚未验证 / 不在范围内：

* 并发、持久化、网络订阅与真实数据库连接均未实现或测试；所有验证都是单进程、
  离线、合成输入的普通功能测试。
* 仅支持两级（父 + 子）模式；父表自身不得再含外键。
* 行号限定为 `str` / `int`；行值需可哈希才能参与唯一/外键比较。
* 语句内的“插入”操作不在题面范围，模块只处理更新与删除。
