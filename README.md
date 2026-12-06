# 隐私发布模块（五的整数倍受控舍入）

把一张非负整数交叉表发布为所有公开值均为 **5 的整数倍** 的新表，并保证
行边际、列边际、总计与实际公开单元格严格对账，同时最小化加权单元格
绝对误差。仅使用 Python 3.11 标准库，无任何第三方依赖。

## 发布规则

1. 每个格子只能发布其原值**向上或向下最近的五的倍数**；原值本身已是五的
   倍数时只能保持不变。
2. 标记为禁止出现记录的格子必须发布为 `0`。
3. 每行边际、每列边际、总计都必须等于实际公开单元格相加的结果，且边际、
   总计本身也只能取各自原数向上/向下最近的五的倍数。
4. 在所有满足约束的发布表中，最小化
   `sum(weight[i][j] * |published[i][j] - original[i][j]|)`。
5. 目标值相同时，取**行优先字典序最小**的整张发布表。
6. 支持锁定上一稿已获准的公开值；锁定导致无解时，返回一组
   **包含意义下最小的冲突锁定集**（整体不可行，且删去其中任意一条即可
   恢复可行），方便退回修改。

## 公开 API

包入口 `privacy_publish` 重新导出以下名称。

### `solve_publish(table, forbidden=None, weights=None, locks=None) -> PublishResult`

- `table`：非负整数二维列表（矩形）。
- `forbidden`：必须发布为 0 的格子坐标列表，如 `[(0, 1)]`。
- `weights`：每格非负权重；可为二维数组、标量（统一权重）或 `None`
  （权重全为 1）。
- `locks`：`Lock` 列表，也接受简写元组或字典（见下）。

返回 `PublishResult`：

| 字段 | 含义 |
| --- | --- |
| `table` | 发布后的二维表（元素均为 5 的非负倍数） |
| `row_marginals` | 行边际，等于对应行公开单元格之和 |
| `column_marginals` | 列边际，等于对应列公开单元格之和 |
| `total` | 总计，等于全部公开单元格之和 |
| `objective` | 加权单元格绝对误差之和 |
| `locks` | 归一化后的锁定列表 |

异常：

- `InfeasibleError`：无锁定的基础问题本身无解（例如禁止格原值不小于 5，
  无法发布为 0；或禁止格使某边际无法取到合法五倍数）。
- `LockConflictError`：锁定导致无解；其 `conflicting_locks` 属性是满足
  「删去任一项即可行」的最小冲突锁定集。
- `ValueError`：输入形状/取值非法，或某条锁定值根本不是该对象允许的
  五倍数舍入选项。

### `Lock`

用静态构造方法创建，`lock_id` 可选、会在冲突回报中原样带回：

```python
Lock.cell(i, j, value, lock_id=None)
Lock.row(i, value, lock_id=None)
Lock.column(j, value, lock_id=None)
Lock.total(value, lock_id=None)
```

也接受简写：

```python
("cell", i, j, value)
("row", i, value)
("column", j, value)
("total", value)
{"kind": "cell", "target": (i, j), "value": value}
```

## 用法示例

```python
from privacy_publish import solve_publish, Lock, LockConflictError

result = solve_publish(
    table=[[1, 2], [3, 4]],
    forbidden=[(0, 0)],
    weights=[[1, 2], [1, 1]],
)
print(result.table)             # [[0, 0], [5, 5]]
print(result.row_marginals)     # [0, 10]
print(result.column_marginals)  # [5, 5]
print(result.total)             # 10
print(result.objective)         # 8.0（加权绝对误差之和）

# 锁定上一稿的部分公开值
result = solve_publish(
    [[1, 1, 1]],
    locks=[Lock.cell(0, 0, 5, lock_id="A"), Lock.row(0, 5, lock_id="R")],
)

# 锁定冲突时拿到最小冲突集
try:
    solve_publish(table, locks=locks)
except LockConflictError as exc:
    for lock in exc.conflicting_locks:
        print(lock.label())
```

## 实现方法

- 对每个格子写 `published = base + 5 * z`，其中 `base` 是向下取整到 5 的
  倍数，`z ∈ {0,1}` 是舍入变量；禁止格与已是五倍数的格子结构性固定。
- 行/列/总计的合法舍入区间转化为二分网络上的带上下界边，得到一个
  带下界的最小费用流（费用即加权舍入误差增量）。
- `privacy_publish/flow.py` 实现带边上下界的最小费用流：下界边 + 超源超汇
  变换，先用 Dinic 判可行流，再用严格负费用环消除达到最小费用；总费用
  由最终边流量直接重算。
- 锁定即把对应边收紧为单点容量。冲突分析采用删除过滤（deletion filtering）
  得到包含意义下最小的不可行锁定子集。
- 字典序决胜通过逐格「尝试固定为向下值、只要仍存在最优解就固定」实现。

## 运行测试

```bash
python3 -m unittest discover -s tests -v
```

全部测试仅使用本地合成数据，离线运行，不接触任何真实账户、设备或外部
系统，也不包含任何攻击、利用或绕过内容。

## 验证范围

`tests/` 下共 52 个测试：

- `test_basic.py`：基础舍入、边际/总计对账、权重导向、禁止格、与暴力
  枚举参考实现的逐例对比。
- `test_lexicographic.py`：同分场景下的行优先字典序决胜（含构造的真实
  同分案例），并与暴力枚举的字典序最优一致。
- `test_locks.py`：四类锁定（格子/行/列/总计）生效、简写输入、冲突最小集
  的「整体不可行且删任一项可行」性质、无关锁定不进入冲突集、非法锁定值
  报错、禁止格锁定限制。
- `test_edge_cases.py`：1x1、单行/单列、零表、大数值、全禁止格可行与
  不可行、输入形状与取值校验。
- `test_randomized.py`：120 个随机小实例与暴力枚举在**最优表（含字典序）
  和最优目标值**上完全一致，并覆盖真实不可行分支；40 个较大实例只校验
  全部硬性不变量与目标值重算；确定性（重复运行结果相同）。

此外，开发期间还以独立脚本对 300 个随机实例做了求解器与暴力枚举的零
分歧交叉验证、对 200 个随机锁定组合验证了锁定生效与冲突集最小性
（脚本为一次性验证，未保留在仓库中）。
