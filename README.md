# 四值数字总线事件仿真内核

一个逐事件（event-driven）的数字总线仿真内核，信号取值为 **0 / 1 / 高阻 Z / 未知 X**。
纯 Python 3.11 标准库实现，无第三方依赖。

## 信号与总线裁决

`bus_sim.values`

- `Value.ZERO / ONE / Z / X`：四值电平（`str` 枚举，可直接与 `'0'/'1'/'Z'/'X'` 互转）。
- `resolve(drivers)` / `resolve_bus(drivers)`：多驱动总线裁决，规则：
  1. 忽略所有高阻驱动；
  2. 没有有效驱动 → `Z`；
  3. 存在未知驱动，或 0 与 1 争用 → `X`；
  4. 有效驱动全相同 → 该值。
- `DelayMode.TRANSPORT / INERTIAL`：连线延迟模式。

## 构件

`bus_sim.components`

| 构件 | 含义 |
| --- | --- |
| `Source(name, node, waveform, initial)` | 外部激励；`waveform` 为 `(时刻, 值)` 严格递增序列 |
| `Gate(name, kind, inputs, output, initial)` | 组合门；`kind ∈ NOT/BUF/AND/OR/NAND/NOR/XOR/XNOR`，零时延、在微步内传播 |
| `Wire(name, source, target, delay, mode, rejection, initial)` | 延迟连线；`delay==0` 为透明零时延连接 |
| `OscillationReport` | 振荡检测报告（时刻、微步、重复微步、锚点、参与分量、被强制节点） |

门的四值语义：高阻输入按未知参与运算；AND/OR 支持确定控制位短路；门输出永不为高阻。

## 内核 API

`bus_sim.Simulator`

建模（初始化后冻结结构，再修改会抛 `SimulatorError`）：

- `add_node(name, initial=Z)`
- `add_source(name, node, waveform, initial=Z)`
- `add_gate(name, kind, inputs, output, initial=Z)`
- `add_wire(name, source, target, delay, mode=INERTIAL, rejection=None, initial=Z)`

运行与查询：

- `step()`：推进一个最小步骤（一个微步或一个物理时刻的全部同刻事件），返回 `{phase,time,microstep}`
- `run(limit=None)` / `run_until(t)`：推进到空闲或到达时间边界
- `value(node)`、`waveform(node=None)`（仅含电平变化记录）、`pending_events()`
- `oscillations()`、`forced_nodes()`、`has_work()`、`time` / `microstep` / `phase`

保存 / 恢复（完整内核状态，含待撤销传播事件与微步序号）：

- `to_json()` / `save(path)`
- `Simulator.from_json(data)` / `Simulator.load(path)`

## 语义约定

### 时间模型

- 物理时间为非负整数；同一物理时刻的全部驱动**先一起更新**，之后进入微步（delta）循环做组合传播，微步内时间不前进。
- 物理事件用最小堆按 `(时刻, 序号)` 排序，序号保证稳定 FIFO，结果与构件插入顺序无关、可复现。
- 每个微步内所有受影响的门基于上一微步的稳定快照**并行求值**，再统一提交，避免串行求值读到同微步中间值。

### 延迟模式（`Wire`）

设传播延迟 `d`、抑制极限 `r`（`0 ≤ r ≤ d`，惯性模式默认 `r=d`）：

- **传输延迟 TRANSPORT**：保留每个边沿，`r` 固定为 0。
- **惯性延迟 INERTIAL**（VHDL 风格）：新边于 `now` 到达时
  1. 丢弃已到期（`≤ now`）的本线待发边；
  2. 撤销抑制窗口 `(now, now+r]` 内与新值**不同**的待发边，同值边合并保留；
  3. 在 `now+d` 安排新值边。
  因此窄于门槛的脉冲会被吞掉；`r=0` 退化为传输延迟。
- `delay=0` 的连线是透明连接：其源节点的有效驱动直接内联到目标节点参与裁决，不作为独立争用方。

### 零时延振荡

- 每个微步开始保存全局节点快照；同一物理时间内出现完全重复的快照即判定为真正的振荡。
- 用 Tarjan 强连通分量找出真正处于环上的节点与参与分量，把环上节点强制为 `X` 并记录 `OscillationReport`；环外的纯输入（如使能端）保持原值。
- 其余独立网络不受影响，继续仿真。
- 上电时无环组合网络按拓扑序一次性建立到不动点；环上的门尊重用户声明的门初值，在首个输入事件前保持稳定。

## 运行方法

```bash
# 运行全部测试（44 个）
python3 -m unittest discover -s tests -v

# 端到端冒烟演示（打印四类场景的真实波形）
python3 -I demo.py
```

## 验证范围

测试位于 `tests/`，全部基于本地合成数据，无网络 / 无外部依赖：

| 文件 | 覆盖内容 |
| --- | --- |
| `test_values.py` | 总线裁决：空总线、高阻忽略、单驱动、同值驱动、0/1 争用、未知驱动、字符串转换 |
| `test_gates.py` | 八种门的四值真值表、控制位短路、高阻按未知、非法门类型、门在仿真中的传播 |
| `test_delay.py` | 窄脉冲被惯性延迟吞掉、传输延迟保留每个边沿、部分抑制窗口、抑制极限校验、同值合并、待发事件撤销、零时延透明连线 |
| `test_bus.py` | 同刻驱动先一起更新、争用结果与插入排列无关、未知驱动、全高阻、微步组合传播次序 |
| `test_oscillation.py` | 事件触发振荡检测与强制 X、参与分量识别、环外输入不被强制、独立网络继续运行、自洽环不误报、未知传播收敛、零时延连线环 |
| `test_checkpoint.py` | 待撤销传播跨恢复保留、文件 JSON 往返、微步序号保留、振荡状态恢复、初始化后结构冻结 |
| `test_integrated.py` | 题面综合验收：窄脉冲 + 振荡环 + 同时稳定总线在两种驱动排列下波形逐字段一致；回放中途保存再恢复后波形、报告、强制节点完全一致 |

## 安全说明

本内核只实现题面规定的防御性建模与判断（电平裁决、延迟撤销、振荡隔离、状态快照），
不包含任何利用、入侵、攻击或规避载荷，也不进行任何网络访问或凭据读取。
