# 内存复合键参照约束模块

纯 Python 3.11.6、零第三方依赖的内存关系表参照约束实现。父表存放“替代支持”行
（同一复合键可由多行父行支持），子行按复合键引用父行。

## 语义

| 子行复合键 | 判定 |
| --- | --- |
| 全部列为空（`None`） | 立即满足，不需要任何父行，永远不会被报告为失败 |
| 部分列为空 | 只按非空列匹配；父行在这些列上相等即可。**至少一个**父行支持才能提交 |
| 全部列非空 | 必须存在键完全相同的父行 |

- 父行任意更新（移动键）或任意删除都可能移走子行的最后一个支持。
- 事务只在**最终状态**校验：可以同一事务先删支持、后补支持，也可以把子行更新到
  另一组键列。
- `commit()` 只返回最终仍无支持的子行（全空键子行除外）。
- 一旦有子行无支持，整个事务被拒绝，父表、子表与派生支持关系一起回退；
  存储状态与事务开始前完全一致。
- `delete_parents` 把多个父行的删除折叠成一次原子批量操作；中间状态不校验。因此
  一次删掉某子行的最后两个替代支持是可能的，尽管把其中任一删除单独对初始表检查
  都会通过。

“支持关系”从不单独存储，始终由父行实时派生，所以父子表与支持关系只能同进同退。

## 公开 API

```python
from refconstraints import RefConstraints, UnsupportedChildren
```

### `RefConstraints`（存储 / 检查器）

| 成员 | 说明 |
| --- | --- |
| `RefConstraints(key_columns=(), parents=(), children=())` | 创建存储；`key_columns` 为映射行的键列名，元组键直接接受；不指定时键宽由首次写入确定 |
| `.transaction()` | 开启隔离事务，返回 `Transaction` |
| `.add_parent(key, payload=None)` | 立即提交式写入一个父行，返回父行 id |
| `.add_child(key, payload=None)` | 立即提交式写入一个子行；无支持时抛出 `UnsupportedChildren` |
| `.seed_child(key, payload=None)` | 不做校验地装载子行（用于初始批量导入） |
| `.parent_rows()` / `.child_rows()` | 只读快照，返回 `ParentRow`/`ChildRow` 元组 |
| `.matching_parents(child_key)` | 匹配该子键的父行 |
| `.support_count(child_key)` | 支持父行数；`-1` 表示全空键“立即满足” |
| `.check(child_key)` | `support_count != 0` |
| `.explain(child_key)` | 人类可读的判定说明 |
| `.unsupported_children()` | 当前无支持且非全空键的子行 |
| `.snapshot()` | `(parents, children)` 规范化状态，便于断言回退 |
| `.version` / `.commit_log` | 成功提交计数与日志 |

### `Transaction`

| 成员 | 说明 |
| --- | --- |
| `.add_parent(key, payload=None)` / `.update_parent(id, new_key=None, payload=...)` | 父行增改 |
| `.delete_parent(id)` / `.delete_parents(ids)` / `.delete_parents_by_key(keys)` | 单删 / 原子批量删 |
| `.add_child(key, payload=None)` / `.update_child(id, new_key, payload=...)` / `.delete_child(id)` | 子行增改删 |
| `.support_count(key)` / `.check(key)` / `.explain(key)` | 事务视图内的判定 |
| `.matching_parents(key)` / `.parent_rows()` / `.child_rows()` | 事务视图 |
| `.unsupported_children()` | 当前事务状态下的失败子行 |
| `.journal` | 已执行操作的记录；批量删除记为单条 |
| `.commit()` | 校验最终状态；成功应用，失败返回 `CommitResult(committed=False, ...)` 并整体回退 |
| `.commit_or_raise()` | 失败时抛出 `UnsupportedChildren` |
| `.rollback()` | 丢弃工作副本 |

### 结果与异常

- `CommitResult`：`committed`、`unsupported`（`UnsupportedChild` 元组）、`reason`；可迭代、可取长度、真值等于 `committed`。
- `UnsupportedChild`：`key` / `composite_key`、`payload`、`child_id`。
- `ParentRow` / `ChildRow`：`id`、`key`、`payload`。
- `ConstraintViolation` 及子类 `TransactionClosed`、`StaleTransaction`、`UnsupportedChildren`。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
python3 examples/demo_last_two_supports.py    # 退出码 0 表示演示成立
```

## 演示：一次删掉两个替代支持

`examples/demo_last_two_supports.py`：

- 初始父行 `(1, "a")`、`(1, "b")`，子行 `(1, None)` 由二者共同支持。
- 分别只用**初始表**检查单删 A、单删 B：都还剩 1 个支持，都提交成功。
- 同一事务 `delete_parents([A, B])` 一次删两个：最终支持数为 0，
  提交返回 `unsupported=(UnsupportedChild(key=(1, None), ...),)`，
  父表与子表完整回退到初始状态。

实测输出（`python3 examples/demo_last_two_supports.py`，退出码 0）：

```
initial parent rows : (ParentRow(id=0, key=(1, 'a'), ...), ParentRow(id=1, key=(1, 'b'), ...))
initial child rows  : (ChildRow(id=0, key=(1, None), payload={'name': 'partial child'}),)
child (1, None)     : supported by 2 parent row(s) on non-empty column(s) [0]

initial-table check, delete A alone -> 1 support(s) left, commit=True  (would pass)
initial-table check, delete B alone -> 1 support(s) left, commit=True  (would pass)

bulk delete removed : [(1, 'a'), (1, 'b')]
supports left       : 0
commit              : CommitResult(committed=False, unsupported=(UnsupportedChild(key=(1, None), ...),), reason='rollback: 1 child row(s) have no final support')
rolled back?        : True
final parent rows   : [(1, 'a'), (1, 'b')]
commit_or_raise     : rejected -> 1 child row(s) lost their last support
```

## 验证范围

全部为本地合成数据、离线普通功能测试，无网络、无真实账户/设备/外部系统。
`python3 -m unittest discover -s tests -v` 共 72 个测试，覆盖：

- `tests/test_matching.py`：全空键、部分空键、完整键、父行空列不匹配非空子值、
  多替代计数、键宽校验、只读视图不可变与 payload 拷贝、可哈希化键分量。
- `tests/test_transaction.py`：成功/失败提交、只返回最终无支持子行、父行更新移走最后
  支持、批量删除整体回退、先删后补、移走再移回、子行改依赖另一组列、`commit_or_raise`、
  重复 id 批量删除、事务关闭后拒绝复用、版本冲突（`StaleTransaction`）、提交日志。
- `tests/test_interleaved.py`：无列名时读取不锁定键宽、显式列锁定键宽、单列/零列键、
  删全部再补一个、删后改子行键、部分键收窄/放宽、批量三替代、id 保持、payload 上报。
- `tests/test_demo.py`：对演示脚本本身的回归，含“单删在初始表上可行”“一次批量删两个
  被拒并回退”“存在第三个支持时同一批量删除可通过”。
- `tests/test_property.py`：固定随机种子的属性测试，把匹配判定、无支持子行集合和整
  个事务的 all-or-nothing 结果与一份独立的暴力参考实现逐轮对比（40 轮匹配 + 30 轮集合
  + 40 轮事务，含随机 `rollback`）。

未验证项：持久化、并发隔离级别、真实 SQL 引擎行为、性能压测；本模块仅实现内存模型。
