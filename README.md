# 位平面索引模块（bit-plane index）

分析数据库风格的本地练习：有符号定宽整数列按**位平面**存储，外加一张
**空值位图**。所有谓词、加法与求和都直接对位平面操作，不把整列物化成
Python 整数数组。仅依赖 Python 3.11 标准库，全程离线、使用合成数据，
不访问任何真实账户、设备或外部系统。

## 存储模型

- 列宽 `w` 必须是 8 的正整数倍（8/16/32/64）。有符号整数以二进制补码
  保存，平面 `w-1` 即符号平面。
- 行按每块 `WORD_BITS = 64` 条切分。每个位平面在每个块上是一个 64 位
  机器字；同一字的 64 个 bit 对应 64 行，块内运算一次并行处理 64 行。
- `null_words` 是空值位图，置 1 表示该行是 NULL。
- 每个块额外维护非空值的 `min/max` 摘要，供稀疏扫描跳过整块。
- 比较时把补码按“偏置码”视角处理（仅翻转符号平面），使有符号序等价于
  无符号序；加法直接在补码平面上做位串行行波进位，两种变换互不混用。

## 公开 API

```python
from bitplane import (
    WORD_BITS, MASK,
    ALL, ANY,              # Predicate 组合子
    ROLLBACK, NULLIFY,     # 溢出策略
    ArithmeticOverflowError,
    OpStats, Range, Predicate,
    BitPlaneColumn, BitPlaneTable,
)
```

### BitPlaneColumn(name, width=32)

- `append(values)`：批量追加，元素为 `int` 或 `None`；整批先校验，非法
  宽度不会造成部分写入。返回 `OpStats`。
- `get(row)` / `to_list()`：物化单行或整列（主要用于校验与测试）。
- `range_mask(block, Range(...))`：块级范围选择，返回 lane 掩码。
- `add_constant_block(block, sel, delta)`：对选中 lane 加有符号常数，
  返回 `(updated_mask, overflow_mask)`；未选中与 NULL lane 逐位保持不变。
- `set_null(block, lane_mask)`：把指定 lane 写入空值位图。
- `sum_block(block, lane_mask)`：块内精确求和（Python 大整数）。

### BitPlaneTable(schema)

`schema` 为 `[(列名, 位宽), ...]` 或同名 dict，多列共享行号。

- `append(rows)`：行可为 dict 或按列顺序的 tuple；全批校验后落库。
- `selection(predicate) -> (masks, OpStats)`：基于**当前快照**求每块
  选择掩码。
- `update_add(target, delta, predicate, overflow_policy=ROLLBACK) -> OpStats`
  - 谓词只在语句开始时求值一次；同语句内重叠范围通过掩码
    并/交保证每行最多更新一次。
  - `ROLLBACK`：任一选中行有符号溢出则整句回滚并抛
    `ArithmeticOverflowError`，平面与空值位图逐字恢复。
  - `NULLIFY`：仅把溢出行置空，其余行正常提交。
  - NULL 目标行不参与更新；谓词中的 NULL 行永不匹配范围。
- `group_sum(value_column, group_column) -> (dict, OpStats)`：
  - 精确总和（任意精度 Python int，不用浮点累加器）。
  - 空值不参与求和；全空组返回 `None`；组键为 NULL 的行按 SQL 惯例忽略。

### 谓词

- `Range(column, low=None, high=None)`：闭区间，`None` 表示该侧无界。
- `Predicate(terms, combinator=ALL)`：`ALL` 为各项 AND，`ANY` 为 OR；
  空谓词匹配所有存活行。

### OpStats

每次语句返回实际触及情况：`touched_blocks`（读/写过平面或位图字的块）、
`written_blocks`（存在选中行而被写入的块）、`skipped_blocks`（靠摘要或
空选择跳过、未读任何平面字的块），以及 `rows_selected / rows_updated /
rows_nullified`。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

无需安装任何第三方依赖。

## 验证范围（全部基于本地合成数据）

- `tests/test_append.py`：各列宽边界值往返、块边界与不完整末块、非法
  值整批拒绝的原子性、表级 dict/tuple 追加。
- `tests/test_selection.py`：单/双侧有界与负数边界、ALL/ANY 复合谓词、
  NULL 不匹配、重叠范围每行只选中一次、空谓词、摘要驱动的稀疏跳过及
  块计数。
- `tests/test_update.py`：
  - 超过一个机器字长（多块 + 不完整末块）的进位与符号传播，并与纯
    Python 参考实现逐行比对；
  - 块间进位不串块、随机数据多轮 ANY 谓词 + 负增量的 NULLIFY 对照；
  - 上溢/下溢的整句回滚（含逐字恢复）与仅溢出行置空；
  - 快照语义与语句交错：同语句只更新一次，后续语句看到新快照；
  - 实际触及/跳过块数、NULL 目标行不更新。
- `tests/test_group_sum.py`：基础分组、全空组返回 `None`、NULL 组键
  忽略、跨多块精确求和对照参考实现、64 位列总和超过有符号 64 位范围、
  32 位多块总和超过 2^53 以证明非浮点累加、NULLIFY 后再求和。
- `tests/test_bitplane.py`：直接断言平面字与空值位图的二进制布局、
  部分块死 lane 不泄漏、独立列块级加法的溢出掩码、交错语句统计。

## 设计取舍与边界

- 求和使用 Python 任意精度整数，因此列宽不限制总和范围。
- 稀疏跳过依赖块级 min/max；`NULLIFY` 提交后会重建受影响列的摘要。
- 回滚通过在模拟阶段保存每个被改块的平面字与空值字快照实现，溢出时
  原样写回，不做任何部分提交。
- 本模块只实现题面规定的防御性数据判断（宽度、空值、溢出、谓词匹配），
  不含任何利用、入侵或绕过逻辑。
