# 交换机虚拟接收口 · 条带接收端模型（Python 3.11 标准库实现）

本仓库用纯 Python（仅标准库）实现题面要求的接收端模型：虚拟接收口把一条数据条带
分散到多条物理通道，各通道按自己的时钟送符号；模型覆盖通道排列、数据/空闲符流、
固定模数滚动的对齐标记、缓冲深度、接收端读节拍、初次锁定（同一轮标记且时差小于
半个标记周期）、锁定后按条带顺序交织、仅在规定空闲符组内增删的漂移补偿、标记丢失/
缓冲溢出结束当前有效区间、连续两轮共同标记后重新锁定，并输出有效条带、未能判定的
区间与首次失锁依据。

所有验证均使用仓库内 `stripe_receiver/synth.py` 生成的本地合成数据，不访问网络、
不读取凭据、不安装任何依赖。

## 目录结构

```
workspace/
├── README.md                  # 本文件：公开 API、运行方法、验证范围
├── demo.py                    # 可直接运行的四个合成场景演示
├── requirements.txt           # 声明：无第三方依赖
├── .gitignore
├── stripe_receiver/
│   ├── __init__.py            # 公开 API 导出
│   ├── model.py               # 符号/事件/配置/结果数据结构、滚动号解绕
│   ├── engine.py              # 逐 tick 缓冲-读节拍仿真、标记相关、锁定状态机、补偿器
│   └── synth.py              # 本地合成流构造器（轮次、偏斜、丢标记、突发、漂移）
└── tests/
    ├── test_01_basic.py            # 配置校验、正常锁定、条带交织（含每通道 2 数据符）
    ├── test_02_wraparound.py       # 两轮编号回绕（mod 4：3→0）+ 回绕与迟一拍组合
    ├── test_03_late_channel.py     # 某通道迟一拍；半周期严格边界（含奇数周期）
    ├── test_04_marker_loss_relock.py # 标记丢失、区间边界、两轮重锁、仅一轮不重锁、静默超时
    ├── test_05_overflow.py          # 缓冲溢出（突发/深度边界）与溢出后两轮重锁
    ├── test_06_compensation.py     # 漂移增删仅发生在指定空闲组 + 补偿器边界单测
    └── test_07_read_beat.py        # 读周期/相位对消费与锁定时刻的影响
```

## 运行方法

环境：Python 3.11.6（在本机 `/usr/local/bin/python3` 验证），无需安装依赖。

```bash
# 运行全部测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 运行合成场景演示（回绕+迟拍、丢标记重锁、溢出重锁、漂移补偿）
python3 demo.py

# 仅运行某个测试模块
python3 -m unittest tests.test_04_marker_loss_relock -v
```

测试文件自带把仓库根目录加入 `sys.path` 的引导，因此在仓库根目录按题面命令运行
即可；`python3 -m unittest` 也会把当前目录加入 `sys.path`。

最近一次实测结果（本环境实际执行）：

```
Ran 28 tests in 0.011s
OK
```

`python3 -m compileall stripe_receiver tests demo.py` 同样通过。

## 模型语义（与题面逐条对应）

### 1. 符号与帧结构

每条物理通道是一条有序符号流，符号有三类：

- `data(payload: int)`：数据符号，`payload` 为整数码；
- `idle(group: int)`：空闲符号，携带空闲组号；只有配置
  `compensable_groups` 中列出的组（默认 `{0}`）允许漂移补偿增删，其余空闲组
  （例如测试中的 `group=1`）永远不被触碰；
- `marker(tag: int)`：对齐标记，`tag = 逻辑轮次 % modulus`，按固定模数滚动。

一个标记轮次在通道上的布局为：

```
Marker(r % M) | Data × D（D = data_per_stripe，默认 1）
              | 规定空闲组 Idle(g) × N（漂移补偿只在这一段增删）
              | 其它空闲组（不参与补偿）| Marker((r+1) % M)
```

输入事件 `Event(symbol, tick)` 给出该符号被通道时钟送达全局读节拍网格的整数
tick；同一通道同一 tick 内的多个事件按给出顺序入队。

### 2. 配置 `ReceiverConfig`

| 字段 | 含义 |
| --- | --- |
| `channels: tuple[str, ...]` | 通道排列，即条带交织顺序与每 tick 读通道顺序；不可重复 |
| `modulus=8` | 标记滚动模数（≥2） |
| `marker_period=16` | 标记周期 `T`（全局读 tick 的名义间隔）；半周期判据用整数精确表达为 `2*spread < T`（严格小于 `T/2`） |
| `buffer_depth=8` | 每通道 FIFO 容量（符号数）；到达时 FIFO 已满即溢出，新符号被丢弃并记一次溢出 |
| `read_period=1` / `read_phase=0` | 接收端读节拍：在 `(t-read_phase) % read_period == 0` 且 `t>=read_phase` 的 tick，从每个非空通道 FIFO 队首弹出 1 个符号 |
| `data_per_stripe=1` | 每通道每轮贡献的数据符号数 `D` |
| `compensable_groups=frozenset({0})` | 允许增删的空闲组集合 |
| `max_compensation=2` | 每通道每轮增删空闲符的上限 |
| `symbol_tick=1` | 一个通道符号对应的名义全局 tick 数，用于把标记间隔漂移换算成空闲符调整数 |
| `marker_timeout=None` | 锁定后某通道超过该 tick 数无标记则判标记超时；默认 `2*marker_period` |

### 3. 逐 tick 仿真与判定流程

`Receiver(config).run(streams, horizon=None)` 返回 `ReceiverResult`：

1. **到达入队**：每个 tick 先投递 `arrival_tick == t` 的事件到各通道 FIFO；
   容量不足产生 `LossEvent(reason="buffer_overflow")`，超出的到达符号丢弃。
2. **读节拍消费**：读 tick 上按通道排列顺序各弹一个符号，交给通道帧解析器；
   空读只计入 `stats.empty_read_beats`，本身不是失锁原因。
3. **标记相关**：每消费一个标记，就用“首通道锚定 + 同 tag 最近邻”把各通道
   同一轮标记配成 `RoundMatch`，并要求所有标记到达 tick 的极差
   `spread = max - min` 满足 `2*spread < marker_period`。该窗口小于一个标记
   周期，因此模数回绕造成的同 tag 重复轮次（相隔 `modulus` 个周期）不会误配。
4. **编号回绕解绕**：`TagUnwrapper` 把 `0..M-1` 的 tag 序列还原为单调递增的
   `round_seq`（首个锁定轮以其 tag 数值为基），例如 M=4 时
   `tags 2,3,0,1,2 → seq 2,3,4,5,6`。
5. **初次锁定**：搜索态遇到**第一个**通过半周期判据的共同轮即锁定
   （`LockEvent(kind="initial", required_consecutive_rounds=1)`）。
6. **锁定后成条带**：锁定轮的标记之后，各通道累计满 `D` 个数据符号时，立即按
   通道排列做轮转交织生成 `Stripe`：
   `interleaved = [data[c][k] for k in 0..D-1 for c in channels]`（D=1 时就是
   通道排列顺序）。条带记录每通道数据、各空闲组计数、标记到达 tick、spread 与
   该轮补偿动作。
7. **漂移补偿**：一轮段落在下一个**连续 tag** 标记闭合后，`DriftCompensator`
   比较该通道实测标记间隔与名义 `T`：
   - 间隔偏短（通道时钟快）→ 在指定空闲组内**删除**空闲符，数量
     `min(max_compensation, 可用指定组空闲数, |drift|//symbol_tick)`；
   - 间隔偏长（通道时钟慢）→ 向该轮出现的第一个指定空闲组**插入**空闲符，
     数量受 `max_compensation` 限制；
   - 漂移不足一个符号节拍、或下一个标记 tag 不连续（说明边界轮已丢失）时不做
     补偿。所有动作都是 `CompensationAction(operation="add"|"delete", group,
     count, drift_ticks, ...)`，且 `group` 必属于 `compensable_groups`；模型
     不修改原始输入流。
8. **失锁与区间**：锁定态下出现以下任一情况即结束当前有效区间：
   - 标记 tag 跳变（`marker_lost`，给出期望 tag、实收 tag、跳过轮数与按
     上一标记间隔外推的发生时刻 `occurrence_tick`）；
   - FIFO 溢出（`buffer_overflow`）；
   - 长时间无标记（`marker_timeout`）。
   引擎追加 `LossEvent` 与 `InvalidInterval(start_tick=occurrence_tick,
   end_tick=None, loss=...)`，进入恢复搜索，要求**连续两轮**共同标记且 tag 依次
   滚动（`LockEvent(kind="relock", required_consecutive_rounds=2)`）；在第二
   轮锁定时闭合区间（`end_tick/relock_tick/relock_round_tag`）。恢复的第一轮
   只计数、不产出条带。若仿真结束仍未凑齐两轮，区间保持 `end_tick=None`。
9. **初次锁定失败**：若整段仿真从未锁定（如偏斜恰好等于/超过半周期），结果中
   追加一个 `reason="initial_acquisition_failed"` 的 `InvalidInterval`，detail
   给出最优候选 tag 与 spread；此时 `first_loss` 为 `None`（没有“失锁”，只有
   未判定区间）。

### 4. 输出 `ReceiverResult`

```python
@dataclass(frozen=True)
class ReceiverResult:
    stripes: tuple[Stripe, ...]            # 有效条带（按产出顺序）
    interleaved_data: tuple[int, ...]       # 所有条带按条带顺序、通道顺序展平的数据
    invalid_intervals: tuple[InvalidInterval, ...]  # 未能判定的区间
    loss_events: tuple[LossEvent, ...]     # 全部检测到的失锁条件证据
    first_loss: LossEvent | None           # 首次导致有效区间结束的失锁依据
    lock_events: tuple[LockEvent, ...]     # 初次/重锁事件（含 tick、tag、seq、spread）
    compensation: tuple[CompensationAction, ...]  # 全部漂移补偿动作
    stats: ReceiverStats                  # 仿真 tick、事件/读取/空读/溢出/标记计数
    horizon: int
```

`Stripe` 关键字段：`index, round_tag, round_seq, order, data[ch]=(payload...),
interleaved, locked_at_tick, data_ready_tick, spread,
marker_arrival_ticks[ch], channels[ch].idle_group_counts / marker_interval /
compensation`。

## 公开 API 快速示例

```python
from stripe_receiver import ReceiverConfig, Receiver, standard_stripe_scenario

channels = ("A", "B", "C", "D")
cfg = ReceiverConfig(
    channels=channels,
    modulus=4,              # 标记按模 4 滚动
    marker_period=8,        # T=8，锁定要求 2*spread < 8
    buffer_depth=16,
    read_period=1,
    compensable_groups=frozenset({0}),
)
# 合成：轮次 2..6（tag 2,3,0,1,2 覆盖 3->0 回绕），D 通道整体迟 1 tick
scenario = standard_stripe_scenario(
    channels, rounds=(2, 3, 4, 5, 6), modulus=4, period=8,
    skews={"A": 0, "B": 0, "C": 0, "D": 1},
)
result = Receiver(cfg).run(scenario.channel_inputs())

for s in result.stripes:
    print(s.round_tag, s.round_seq, s.interleaved)
print(result.first_loss, result.invalid_intervals)
```

也可以用 `Scenario` 手工编排任意事件：

```python
from stripe_receiver import Scenario, ReceiverConfig, Receiver, data, marker, idle

sc = Scenario(("A", "B"))
sc.add("A", marker(0), tick=0).add("A", data(42), tick=1).add("A", idle(0), tick=2)
sc.add_round("B", 0, modulus=8, marker_tick=1, data_payloads=43, idle_len=3)
res = Receiver(ReceiverConfig(channels=("A", "B"))).run(sc.channel_inputs())
```

公开导出还包括：`run_receiver`（便捷函数）、`DriftCompensator`、
`TagUnwrapper`、`correlate_matches`、`Event`、`ChannelInput`、
`LossReason`、`LockKind`、`synth.Scenario`、`synth.standard_stripe_scenario`、
`synth.payload`。

## 验证范围（本地合成数据，均有断言实测）

| 测试文件 | 覆盖的题面要求 / 边界 |
| --- | --- |
| `test_01_basic.py` | 配置非法值校验；缺失/多余通道输入；4 轮正常锁定、条带 tag/seq/交织载荷/标记 tick/spread；`D=2` 时按 `[A0,B0,C0,A1,B1,C1]` 轮转交织；事件 tick 合法性 |
| `test_02_wraparound.py` | **两轮编号回绕**：M=4 下 tag 序列 `2,3,0,1,2` 与解绕 seq `2..6`，回绕对 `(tag3,seq3)→(tag0,seq4)` 不产生误锁/失锁；`TagUnwrapper` 同 tag 跨整周期；**回绕与某通道迟一拍组合**（D 恒晚 1 tick，spread=1） |
| `test_03_late_channel.py` | **某通道迟一拍到达**（4 通道 T=10，D 晚 1 tick，逐轮校验标记时刻）；半周期严格边界：T=8 spread=4（恰为 T/2）拒绝锁定并产出 `initial_acquisition_failed` 区间，spread=3 锁定；奇数 T=9 时 spread=4 通过、spread=5 拒绝 |
| `test_04_marker_loss_relock.py` | B 丢失第 3 轮标记：首次失锁依据（tick=33 检测、occurrence=25、期望 tag3/实收 tag0、跳过 1 轮）；区间 `[25,42]`；初次锁 tick=2、第二轮共同轮（r5/tag1/seq5）tick=42 重锁且 `required_consecutive_rounds=2`；有效条带仅 r0..r2 与 r5..r7，恢复第一轮 r4 不成条带；**只有一轮恢复共同标记时不重锁、区间保持开放**；通道完全静默时看门狗 `marker_timeout`（tick=27、occurrence=18） |
| `test_05_overflow.py` | 深度 4 时同 tick 7 突发 → 3 次溢出、3 个符号被丢弃（`symbols_read == events_seen-3`）；首次失锁为 `buffer_overflow@45/A`；区间 `[45,82]`，r4/r5 两轮共同标记后 tick=82 重锁，条带 `r0,r1,r2,r5`；深度 1 同 tick 两符号溢出 1 次且区间开放 |
| `test_06_compensation.py` | 端到端漂移：名义 16 / 快通道 15（每轮删 1 个 group0 空闲）/ 慢通道 17（每轮增 1 个 group0 空闲），4 轮共 8 个动作，全部 `group∈{0}`；非指定 group1 空闲每轮每通道 2 个且计数不变；数据载荷不受补偿影响、原始流不被修改；补偿器单测覆盖删除受可用指定空闲数限制、增加受 `max_compensation` 限制、无指定组不动、漂移不足一个符号节拍不动、零漂移/间隔缺失不动 |
| `test_07_read_beat.py` | `read_period=2` 时奇数 tick 到达的 B 标记延迟到 t=2 读节拍才消费，初始锁定 tick=2；符号步长与读节拍匹配时全部事件被读取、无溢出、存在空读节拍；`read_phase=1` 把读网格移到奇数 tick，标记 t=0 等到 t=1 消费、数据 t=3 才成条带 |

`demo.py` 的四个场景（回绕+迟拍、丢标记两轮重锁、溢出两轮重锁、漂移补偿）
实际运行输出与上述断言一致，可手动复核。

## 设计约定与边界说明

- 时差判据基于**标记到达 tick**（通道各自时钟送达接收口的物理时刻）；锁定/消费
  时刻受读节拍影响，二者在结果中分别保留（`marker_arrival_ticks` 与
  `LockEvent.tick` / `data_ready_tick`）。
- “小于半个标记周期”按严格不等式实现为 `2*spread < marker_period`；整数 tick
  下奇数周期的半周期为小数（如 T=9 时限值为 spread≤4）。
- 读节拍每个读 tick 对每个通道至多消费 1 个符号；空 FIFO 读不判失锁（流中
  可存在空闲间隙），只有题面规定的“标记丢失”和“缓冲溢出”（以及实现中补充的
  标记静默超时）结束有效区间。
- 初始锁定只需 1 个合格共同轮；失锁后的重锁按题面要求需要连续 2 个合格共同轮，
  两者在 `LockEvent.required_consecutive_rounds` 中可区分。
- 本仓库只实现题面规定的防御性接收判定与本地合成验证，不包含任何利用、入侵、
  攻击或规避载荷，也不连接任何真实目标。
