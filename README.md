# 独占 CPU 时长核算（cpu_accounting）

性能值班台需要回答：在两个函数 `A`、`B` 之间，谁真正占用了更多 CPU，以及在
给定证据下这个差值 `exclusive(A) - exclusive(B)` 的可能区间。

本模块用纯标准库（Python 3.11）实现一个精确求解器。输入是带不确定发生时刻的
有序栈切换事件、定时采样相位候选、以及实测样本；输出是差值可达下界、上界，
以及两端各自的完整时间线证据（可逐条复核）。

## 语义模型

- 观察窗口为整数时刻 `[start, end)`，即 `start .. end-1`。
- 每个线程有一串有序栈切换事件。第 `i` 个事件可在整数区间 `[lo_i, hi_i]` 内任一
  时刻发生，实际时刻未知但严格递增。事件发生那一刻把该线程的栈切换为 `stack`。
- 首个事件之前线程使用 `initial_stack`；末个事件之后其栈保持到窗口结束。
- 栈用帧列表表示，`stack[0]` 为栈顶。空元组表示休眠栈。
- **独占时长**：区间 `[a, b)` 内，只有运行栈的栈顶帧在实际执行。若某函数是该
  区间栈顶，记 `b - a`；递归调用中位于栈顶下方的同名帧不重复计时；休眠区间不计
  给任何人。
- **采样**：采集器有周期 `P` 与若干候选相位 `phi`，节拍为 `phi + k*P`。同一采集
  器下所有线程共用同一相位（相位在候选集合中选一个）；不同采集器独立选择。
- 样本 `Sample(tick_index, mode, frames)`：
  - `mode="top"`：只辨认栈顶帧，`frames` 恰为一个元素。
  - `mode="full"`：辨认整栈，`frames` 为完整帧列表。
  - 若节拍时刻落在休眠栈上、落在窗口之外，或观测到的帧与当时栈不符，则该赋
    值不可行。
- 事件在时刻 `t` 切换后，`[t, ...)` 即生效（左闭区间），因此恰在 `t` 的采样看到
  的是切换后的新栈。

求解对象：在所有满足事件区间、严格递增、样本约束、共享相位的赋值上，求
`exclusive(A) - exclusive(B)` 的最小值与最大值。两端各返回一个见证（每线程一条
实现时间线 + 每采集器相位），可用 `verify_witness` 独立复核。

## 公开 API

```python
from cpu_accounting import (
    Collector, Event, Sample, Thread, Problem,
    account, difference_bounds, format_witness, verify_witness,
    InfeasibleProblemError,
)
```

### 输入类型

| 类型 | 字段 | 说明 |
| --- | --- | --- |
| `Collector` | `collector_id: str`, `period: int>0`, `phases: tuple[int,...]` | 采样器；`phases` 至少一个 |
| `Event` | `stack: tuple[str,...]`, `lo: int`, `hi: int` | `lo<=hi`，且 `lo..hi` 必须落在窗口整数时刻内 |
| `Sample` | `tick_index: int`, `mode: "top"|"full"`, `frames: tuple[str,...]` | `top` 恰一帧；非空 |
| `Thread` | `thread_id`, `collector_id or None`, `initial_stack`, `events`, `samples=()` | 有样本时必须绑定采集器；事件时刻须递增 |
| `Problem` | `start`, `end`, `target_a`, `target_b`, `collectors`, `threads` | `start<end`；id 唯一；采集器引用有效 |

栈字段既可传元组也可传列表；`None` 归一为休眠栈 `()`。

### 结果类型

- `Result`: `lower`, `upper`（可达下/上界），`min_witness`, `max_witness`。
- `Witness`: `phases`（每采集器选中的相位）、`threads`（`ThreadSolution` 元组）、
  `total_a`、`total_b`、`difference`。
- `ThreadSolution`: `event_instants`（实际事件时刻）、`segments`（`Segment`
  左闭区间序列）、`function_times`（各函数独占时长）、`time_a`、`time_b`、
  `difference`。
- `Segment`: `start`, `end`, `stack`，属性 `top`、`length`。

### 函数

- `account(problem) -> Result`：精确求两端与见证；无可行赋值时抛
  `InfeasibleProblemError`。
- `difference_bounds(problem) -> (lower, upper)`：便捷封装。
- `format_witness(witness) -> str`：把见证渲染为可逐行核对的文本时间线。
- `verify_witness(problem, witness) -> bool`：独立重放见证（重新构建区间、重算独占
  时长、复查样本与相位共享），与求解器 DP 无共享代码。

## 运行

```bash
python3 -m unittest discover -s tests -v
```

测试只依赖标准库，沙箱内离线执行。

## 验证范围

已实际执行并通过（`43` 个用例全部 `ok`）：

- **独占与递归**：整窗单栈、递归同名帧只计栈顶、目标帧被压在栈顶下方时零计。
- **休眠**：休眠区间不计；起点即休眠得 0；休眠后再唤醒的上下界。
- **交错与边界**：A/B 交替、两事件相邻的零长区间、事件落在窗口末刻、负坐标窗口。
- **有序与区间**：严格递增约束、不满足顺序时判为不可行、事件越界在构造期拒绝、
  宽区间放大上界。
- **采样**：top/full 两种模式、整栈不匹配即不可行、休眠处采样不可行、节拍越窗不
  可行、左闭导致“事件时刻的采样看到新栈”、`period>1`、同刻多条样本、窗口内负相位。
- **相位共享**：同采集器多线程强制统一相位、采集器无可行公共相位时判不可行、
  相位影响是否落在窗口、跨采集器独立、无线程采集器仍出现在见证。
- **见证复核**：正常见证可重放；被篡改的事件时刻被 `verify_witness` 拒绝。
- **构造校验**：坏窗口、重复 id、引用未知采集器、坏样本模式、top 样本帧数、采样
  线程缺采集器、非 `Problem` 入参。

### 与独立暴力枚举的交叉验证

`tests/_oracle.py` 是与求解器无共享代码的穷举器：枚举所有合法事件时刻与相位组
合，逐条重放并返回真实可达区间。`OracleCrossCheckTests` 用固定种子 `20261205`
的 120 个随机小实例逐一对拍下界、上界，并要求两端见证都能被重放；其中可行实例
数断言 `>40`。开发期另以多个随机种子累计跑过约 4600 个实例（含大量不可行实例），
求解器与穷举器在界值和可行性判定上全部一致。

边界说明：求解器对整数时刻精确；复杂度约为每线程 `O(事件数 × 窗口长度)`，适合
值班台量级的事件/样本规模，并非面向超大窗口的流式实现。

## 样例

```python
from cpu_accounting import Collector, Event, Problem, Sample, Thread, account, format_witness

problem = Problem(
    start=0, end=6, target_a="A", target_b="B",
    collectors=(Collector("c", 1, (0,)),),
    threads=(
        Thread("t", "c", ("A",), (Event(("B", "A"), 0, 3),),
               (Sample(2, "top", ("B",)),)),
    ),
)
result = account(problem)
print(result.lower, result.upper)      # -6 -2
print(format_witness(result.min_witness))
```
