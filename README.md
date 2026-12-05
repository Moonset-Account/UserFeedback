# 供电轨迹复核库（power_review）

封存温度记录仪的电池曾被换下，存在若干没有设备日志的分钟段。本库在给定
逐分钟充电电流档、工作/待机耗电、电池上限、换电事件和表头读数区间的前提下，
对指定缺口求：

- 所有可行供电解释中，**缺口内最长连续关机分钟数**的**最小值**与**最大值**；
- 分别达到这两个极值的完整充放电、换电、开关机序列；
- 当约束无解时，给出**最早无法满足的表头读数**。

电量一律以整数单位记录，时间按分钟离散化。

## 语义模型

整数时刻 `t` 是分钟边界（`t=0` 为初始边界），第 `t` 分钟位于边界 `t` 与
`t+1` 之间，共 `horizon` 个分钟、`horizon+1` 个边界。

1. **充放电顺序**：第 `t` 分钟先按充电档 `charge[t]` 充电，超过电池上限
   `capacity` 的多余输入丢弃，再扣除当分钟耗电；扣电后电量必须为非负整数，
   否则该转移不可行。
2. **关机**：不产生工作/待机耗电，也不产生开机耗电，但充电照常进行。
3. **重新开机**：设备从关机变为开机（含换电后首次开机）需要一次额外耗电
   `boot_cost`，在开机分钟内与档位耗电一起扣除。
4. **换电**：在边界发生，换上的电池电量可取给定整数闭区间内任意值，换电后
   设备必然关机。同一边界至多一个换电事件。
5. **表头读数**：在边界处生效，给出该边界电量的整数闭区间。换电与读数位于
   同一边界时，读数约束换电后的新电量。
6. **强制分钟**：`required_on` 中的分钟必须开机，`required_work` 中的分钟
   必须处于工作档（隐含必须开机）；其余分钟（含缺口）可自由选择开关机以及
   工作/待机。
7. **最长连续关机时长**：只统计完全落在缺口 `[gap_start, gap_end]` 内的
   连续关机分钟；缺口外的关机不计入。

## 公开 API

```python
from power_review import (
    Problem, Reading, SwapEvent, Explanation, ReviewResult,
    review, validate,
    POWER_ON, POWER_OFF, MODE_WORK, MODE_STANDBY,
)
```

### 输入

- `Problem`：复核问题的完整描述。
  - 标量：`horizon`、`capacity`、`work_draw`、`standby_draw`、`boot_cost`、
    `initial_level_low/high`、`gap_start/gap_end`、`initial_power`。
  - 序列：`charge`（长度 `horizon` 的非负整数充电档）。
  - 集合：`required_on`、`required_work`（`frozenset[int]` 分钟下标）。
  - 事件：`swaps: list[SwapEvent]`、`readings: list[Reading]`。
- `Reading(time, low, high)`：边界 `time` 的电量满足 `low <= level <= high`。
- `SwapEvent(time, low, high)`：边界 `time` 换上电量位于 `[low, high]` 的电池。

### 输出

`review(problem) -> ReviewResult`：

- `feasible`：是否存在满足全部约束的轨迹。
- 可行时：`min_longest_off_run`、`max_longest_off_run`，以及对应的
  `min_explanation`、`max_explanation`（`Explanation`）。
- 不可行时：`earliest_unsatisfiable_reading` 为最早无法满足的读数（若无解
  并非由读数导致则为 `None`），`reason` 给出文字说明。

`Explanation` 的逐分钟/逐边界序列：

| 字段 | 长度 | 含义 |
| --- | --- | --- |
| `power` | T | 每分钟 `on`/`off` |
| `mode` | T | 每分钟 `work`/`standby`/`off` |
| `charge_input` | T | 逐分钟充电档（丢弃前的输入） |
| `draw` | T | 逐分钟总耗电（档位耗电 + 开机额外耗电） |
| `boot` | T | 该分钟是否发生重新开机 |
| `level_before` | T | 各分钟充放电前电量（换电分钟为新电池电量） |
| `level_after` | T | 各分钟结束电量 |
| `swapped` | T | 各分钟开始时是否换电 |
| `swap_level` | T+1 | **按边界索引**的换电电量，非换电边界为 `None`（含最终边界换电） |
| `longest_off_run` | 标量 | 缺口内最长连续关机分钟数 |

`validate(problem)` 单独校验输入合法性，非法时抛出 `ValueError`；`review`
内部也会先调用它。

## 算法

- **可达性诊断**：以 `(电量, 设备状态)` 为状态沿分钟推进，逐边界应用换电与
  读数过滤。开机/关机即使电量相同也是不同状态（影响后续开机耗电），不做
  合并；首个使可达层为空的读数即最早无法满足的读数。
- **极值动态规划**：状态键为 `(电量, 设备状态, 缺口内当前连续关机分钟数)`，
  保存该状态下“缺口内最长连续关机分钟数”的最小/最大可达值，并为每个状态
  保留带类型标记的 parent 指针（`init`/`minute`/`swap`）。
- **序列重建**：从最终边界的极值状态沿 parent 链回溯，再做一次独立的正向
  模拟，断言充放电、换电区间、开机耗电、强制分钟、读数区间和最长关机时长
  全部自洽后才返回 `Explanation`。

复杂度为时间/空间 O(T · C · G)，其中 G 为缺口长度（连续关机计数的上界）。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

仅依赖 Python 3.11 标准库，无需安装任何第三方依赖，全部测试离线运行，
只使用本地合成数据，不接触真实账户、设备或外部系统。

## 验证范围

测试目录 `tests/`：

- `test_basic.py`：正常场景极值、充电溢出丢弃、电量不足无法开机、缺口边界
  （零长度缺口、缺口外关机不计入、缺口覆盖全程、强制开机）、工作/待机档与
  开机额外耗电、解释序列自洽，以及“同电量开/关机状态不可合并”的回归测试。
- `test_swap_reading.py`：换电强制关机与开机耗电、换电电池区间作为优化变量、
  边界 0 与最终边界换电、换电与读数同边界、最早不可满足读数、多换电与读数
  交错、缺口内换电对连续关机段的影响。
- `test_validation.py`：全部输入校验分支，以及单分钟时域、零开机耗电、
  充满丢弃、恰好耗到 0、耗成负数无解、全强制下极值相等等边界条件。
- `test_random_crosscheck.py`：120 个随机小规模合成实例，与独立暴力枚举器
  `tests/brute_force.py` 的最小/最大值逐项比对，并用
  `tests/explanation_checker.py` 对返回的两个极值解释做独立正向校验。
- 开发期另离线运行过 300 个更广随机实例与一个 T=300、容量 50 的大规模实例，
  结果均与暴力枚举一致或通过结构校验。

暴力枚举器与解释校验器均独立于被测 DP 实现，仅用于测试。
