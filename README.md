# 周期门控逐跳遥测帧调度回放器

厂区网的发送门按固定周期循环开闭。本包输入每条跳链路的周期、相位、
各优先级开放区间、单跳传输耗时与链路传播延迟，对一组按时到站的
遥测帧做逐跳事件驱动仿真，并提供回放查询：任意一帧在每一跳的实际
开传/发完时刻、最终送达时刻，以及挡住它的帧或门区间证据。

## 调度语义（约定）

| 主题 | 约定 |
| --- | --- |
| 时间单位 | 整数时间单位（微秒/时隙由调用方自行解释），避免浮点边界误差 |
| 门区间 | 半开区间 `[start, end)`；门在 `start` 已开、在 `end` 已关 |
| 放得下 | `开传时刻 + transmit_time <= 窗口右端`，整帧必须在允许窗口内发完 |
| 周期/相位 | 周期起点为 `phase + k*period`，区间以周期内偏移量给出 |
| 跨周期拼接 | 末段结束于 `period` 且首段开始于 `0` 时，首尾开放段视为同一连续窗口 |
| 优先级 | 整数，数值越大优先级越高；同优先级严格 FIFO |
| 仲裁 | 每跳取各非空队列队首参选；队首被门挡住只跳过该优先级，其他开放优先级仍可参选（队首阻塞） |
| 非抢占 | 已开传的低优先级帧不可被抢占，链路被整帧占用到发完 |
| 同刻顺序 | 同一时刻先结算全部“传完”与“新到达”，再统一仲裁（end → arrival → wake） |
| 传播延迟 | 发完时刻 + `propagation_delay` 才到达下一跳；延迟为 0 时仍按“到达事件”同刻结算 |
| 终止 | 默认运行到事件堆耗尽；`horizon` 可截断未来唤醒；`max_events` 为收敛性兜底 |

阻塞原因共五种（`BlockReason`）：

- `LINK_BUSY`：链路正被已开传的帧占用（带 `blocking_frame_id`）
- `QUEUE_AHEAD`：同优先级 FIFO 队列前方还有帧（带 `blocking_frame_id`）
- `GATE_CLOSED`：该优先级门当前关闭（`gate_window` 为闭合段 `[now, next_open)`；
  门永不开放时右端为 `None`）
- `WINDOW_TOO_SHORT`：门开着，但当前连续窗口剩余长度放不下整帧
  （`gate_window` 为当前开放窗口）
- `PRIORITY_WAIT`：本帧可以发，但更高优先级帧赢得链路（带 `blocking_frame_id`）

## 目录结构

```
gatesim/
  __init__.py     # 对外 API
  model.py        # HopSpec / FrameSpec / 轨迹与阻塞观测等不可变数据模型
  gate.py         # GateSchedule：周期门窗口、跨周期拼接、next_open 计算
  simulator.py    # Replayer：事件驱动仿真与全部回放查询
tests/
  test_gate.py        # 门控窗口单元测试（纯函数，可手工核对）
  test_simulator.py   # 端到端仲裁/回放测试（本地合成数据，无外部依赖）
```

## 使用示例

```python
from gatesim import HopSpec, FrameSpec, simulate, BlockReason

hop = HopSpec(
    hop_id="H",
    period=10,
    phase=0,
    open_intervals={
        3: [(8, 10)],   # 高优先级每周期只在 [8,10) 开放
        1: [(0, 10)],   # 低优先级整周期常开
    },
    transmit_time=2,
    propagation_delay=1,
)
frames = [
    FrameSpec("hol", priority=3, arrival=0),
    FrameSpec("low", priority=1, arrival=0),
]
rep = simulate([hop], frames)

rep.start_time("low", "H")   # 0：高优先级队首被关闭的门挡住，低优先级仍参选
rep.end_time("low", "H")     # 2
rep.start_time("hol", "H")   # 8
rep.end_time("hol", "H")     # 10
rep.delivery_time("hol")     # 11（10 发完 + 1 传播延迟）

rep.blockers("hol")
# [BlockingObservation(time=0, hop_id='H', frame_id='hol',
#  reason=BlockReason.GATE_CLOSED, gate_window=(0, 8), ...)]

for event in rep.events():   # 全局有序时间轴，逐条回放
    print(event.time, event.kind, event.frame_id)
```

跨周期拼接：周期 10 的 `[0,2)` 与 `[8,10)` 会被识别为两个连续窗口
`[-2,3)` 与 `[8,12)`；在 `t=9` 开传、耗时 3 的帧可以在 `[8,12)` 内
于 12 前发完（`9+3 <= 12`）。

## 回放查询 API

- `trace(frame_id)`：整路径 `FrameTrace`（每跳到达/开传/发完/离开时刻、送达状态）
- `leg(frame_id, hop_id)` / `start_time` / `end_time`：单跳实际起止
- `delivery_time(frame_id)`：末跳发完并经过传播延迟后的送达时刻
- `on_time(frame_id)`：与帧自带 `deadline` 比对（未设期限返回 `None`）
- `blockers(frame_id)`：按时间顺序的全部阻塞观测（帧或门区间证据）
- `blocker_at(frame_id, time)`：指定时刻的等待原因（不在等待返回 `None`）
- `events()` / `frame_events(frame_id)`：全局/单帧语义事件时间轴
- `gate_schedule(hop_id, priority)`：直接取门控表核对窗口计算

## 离线核对测试

仅使用 Python 标准库，无需联网或安装依赖，在工作区根目录执行：

```
python3 -m unittest discover -s tests -v
```

测试覆盖：周期/相位/跨周期拼接窗口、半开区间边界、常开与永不开放、
非抢占、严格优先级与同优先级 FIFO、队首阻塞、同刻结算顺序、
窗口太短与视界终止、门永不开放的未送达判定、多跳传播延迟、
期限判定、唤醒事件去重与输入校验。

## 边界与取舍说明

- 每跳的 `transmit_time` 为该链路固定值（所有帧等长传输耗时模型）；
  帧级长度差异通过为不同链路配置不同跳来表达。
- 门窗口永远放不下整帧时仿真不会自行终止：可用 `horizon` 截断并取得
  “未送达”轨迹；不设视界时由 `max_events` 抛出 `RuntimeError` 防止失控。
- 所有观测只做本地合成数据回放，不包含任何网络访问或攻击面逻辑。
