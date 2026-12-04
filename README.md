# 随机舍入算子（Stochastic Rounding of Sparse Gradients）

把分布式训练中的稀疏梯度（有理数）按全局坐标合并后，用**公平随机比特**随机舍入成
低精度整数。纯 Python 3.11 标准库实现，无第三方依赖。

## 数学定义

对合并后的有理数 `p/q`（`q > 0`，`Fraction` 精确表示）：

- `base = floor(p/q)`（向负无穷，负数同样按数学定义）
- 余数 `r = p - base*q`，满足 `0 <= r < q`
- 随机舍入：以概率 `r/q` 取 `base + 1`（UP），以概率 `(q-r)/q` 取 `base`（DOWN）
- 期望 `E = base + r/q = p/q`，即**无偏**
- `r == 0`（恰好为整数）时直接返回 `base`，**不消费任何随机位**

### 公平比特 → 任意分母的无偏选择（无拒绝采样）

逐位比较 `f = r/q` 的二进制展开与位带 `S = 0.b1 b2 ...`：`S < f` 则 UP，
`S > f` 则 DOWN，前缀相等则继续。长除法驱动一个有限状态机（`z` 为当前余数）：

| 条件 | 输入位 | 动作 |
|---|---|---|
| `2z < q`，`z ← 2z` | `1` | DOWN（位带前缀已大于 f） |
| `2z < q` | `0` | 继续 |
| `2z ≥ q`，`z ← 2z−q` | `0` | UP |
| `2z ≥ q`，新 `z ≠ 0` | `1` | 继续 |
| `2z ≥ q`，新 `z = 0` | `1` | DOWN（`S == f` 的零测 tie，按 `S ≥ f` 归 DOWN） |
| `z = 0`（f 展开已尽） | `1` / `0` | DOWN / 继续（永不 UP） |

余数 `z` 只取 `1..q−1`，转移构成有限自动机，状态序列必然进入**可枚举的短循环**
（`z=0` 为有限展开的终止态），因此 UP/DOWN 概率可用精确分数枚举，
极限严格等于 `r/q` 与 `(q−r)/q`。

位带只追加、消费位置单调前进；位用完时坐标进入 `PAUSED`，追加公平位后从断点
（含余数 `z`）继续，不重放已消费的位。

## 目录结构

```
src/stochastic_rounding.py    # 算子实现（仅标准库）
tests/test_rounding.py        # 整数/负数/暂停续跑/位计数/暴力交叉验证
tests/test_merge.py           # 重复发片、换并行度、换序归并、分片幂等、独立位带
tests/test_probabilities.py   # 短循环枚举、精确概率、无偏期望、蒙特卡洛
scripts/verify_independent.py # 额外独立验证（蒙特卡洛 + 大分母对拍）
```

## 运行方法

```bash
python3 -m unittest discover -s tests -v
# 隔离模式（推荐，避免工作区同名模块干扰）：
python3 -I -m unittest discover -s tests -v
# 额外独立验证：
python3 -I scripts/verify_independent.py
```

## 公开 API

### `StochasticRounder`（有状态主接口）

| 方法 | 说明 |
|---|---|
| `submit_shard(step, tensor, items, *, worker=None, shard_id=None)` | 提交工作机分片；`items` 为 `(coordinate, value)` 可迭代，同坐标分数精确累加。给 `shard_id` 后重发同一分片幂等忽略 |
| `append_bits(step, tensor, coordinate, bits)` | 向该坐标的**独立位带**追加公平位（`"0101"` 串 / bytes / `0,1` 整数序列），返回待消费位数 |
| `process_coordinate(step, tensor, coordinate)` | 推进单个坐标，返回 `RoundingResult` |
| `process(step=None, tensor=None)` | 推进一个张量 / 一步 / 全部坐标 |
| `get_result(step, tensor, coordinate)` | 随时取回当前结果（已完成坐标重复取回不变） |
| `snapshot(step, tensor, coordinate)` | 可延续快照：位带、消费位置、长除法余数 `z`、分母 `q` |
| `pending_bits(step, tensor, coordinate)` | 尚未消费的公平位串 |
| `coordinates(step, tensor)` / `stats()` | 坐标清单 / 汇总统计 |

### 数据对象

- `RoundingResult`：`value`（精确 `Fraction`）、`result`（整数或 `None`）、
  `status`、`bits_consumed`、`floor_value`、`ceil_value`、`fraction_up`、`done`
- `Status`：`PENDING` / `PAUSED` / `COMPLETED` / `EMPTY`
- `CoordSnapshot`、`Stats`

### 模块级函数

- `stochastic_round_once(value, bits) -> (result, bits_consumed, status)`：
  无状态一次性舍入（位不足返回 `PAUSED`）
- `enumerate_outcomes(r, q, max_depth) -> {"up","down","pending"}`：
  枚举至多 `max_depth` 个公平位下各结局的**精确分数概率**（三者之和恒为 1）
- `exact_probabilities(r, q)`：无限位极限 `UP=r/q`、`DOWN=(q−r)/q`
- `remainder_cycle(r, q)`：枚举长除法余数序列直到归零或回到已见状态（短循环）
- `fair_bits(seed, n)`：确定性 LCG 公平位源，仅用于演示/测试；算子本身不内置随机源

`value` 支持 `int` / `Fraction` / `Decimal` / 数值字符串（`"1/3"`、`"0.25"`）/
有限 `float`；拒绝 `bool`、`NaN`、`Infinity` 与非 `0/1` 位。

## 换并行度为何结果一致

1. 合并是有理数加法，满足交换律/结合律——分片如何切分、到达顺序如何，
   同一 `(step, tensor, coordinate)` 合并出的 `p/q` 完全相同；
2. 随机位带按全局坐标 `(step, tensor, coordinate)` 独立寻址，与工作机数量无关；
3. 状态机是确定性的：相同 `p/q` + 相同位带 ⇒ 相同整数结果与相同消费位数。

## 验证范围（50 个 unittest 全绿）

- **边界**：零、正负整数（0 位消费）、负分数（floor 向负无穷、小数部分为正）、
  dyadic 有限展开、`S == f` 零测 tie-break、空位带 PAUSED、非法输入拒绝
- **暂停/交错**：逐位喂入与一次性喂入结果逐字段一致；多次暂停-续跑；
  已完成坐标重复取回不可变；`z=0` 等待路径；分片交错到达
- **合并语义**：重复坐标精确求和、单工作机 vs 四工作机、值再拆分两半、
  分片到达顺序全排列（6 种）、分片内逆序、`shard_id` 幂等重发、
  不带 id 的重复提交累加、step/tensor/coordinate 位带隔离、list/tuple 坐标归一化
- **概率**：枚举概率和为 1、单调收敛且不越界、dyadic 有限步终止、
  短循环结构（含闭合验证）、枚举 vs 状态机 vs 区间参考实现三方对拍
  （`q=2..8` 全部位串至深度 7）、朴素位串计数复核递归枚举、
  无偏期望恒等式 `floor + r/q = p/q`（含负数）、8000 次蒙特卡洛频率复核

## 安全说明

本模块仅实现题面规定的确定性数值判断，不含任何网络、凭据读取或外部执行逻辑；
无第三方依赖，建议以 `python3 -I` 运行。
