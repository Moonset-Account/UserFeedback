# 多链路仿真转发模块（forwarding_sim）

把繁忙流量挪到空闲链路、同时保证**每条流按包序号的接收顺序不变**的离散事件
仿真器。时间单位为整数“拍”(tick)，全部数据为本地合成数据，无网络、无第三方
依赖，仅使用 Python 3.11 标准库。

## 1. 建模与规则

### 输入

- **包** `Packet(flow_id, seq, send_tick)`：按流的包序号与发包时刻。
- **链路** `LinkSpec(link_id, capacity_per_tick, min_delay, max_delay,
  initial_queue=0)`：每拍发送容量、单包延迟上下界、初始排队量。
- **排空回执** `DrainReceipt(flow_id, link_id, watermark_seq, drain_tick)`：
  声明某链路上某流在某时刻已排空到给定水位（含该序号）。

### 调度规则（对应题面）

1. **容量按已经安排的发送计算**。每条链路每拍最多安排 `capacity_per_tick`
   个包；槽位满后包在该链路上排队，实际出发拍 `departure_tick` 顺延。
   `initial_queue` 个初始排队包按每拍容量预填到从第 0 拍开始的槽位。
2. **流空闲达到阈值才可换链**。空闲拍数 = 本包发包时刻 − 本流上一已安排包的
   实际出发拍；空闲需**严格大于** `idle_threshold` 才允许评估换链。
3. **换链顺序安全不等式**。若旧链路上末包的最晚到达时间
   `latest_arrival` **严格晚于**新链路首包（含新链路排队后的出发拍）的最早
   到达时间 `earliest_arrival`，则换链不安全：
   - `POLICY_STAY`（默认）：维持老路；
   - `POLICY_WAIT`：挂起该包，直到收到把旧链路对本流在途数据排空的回执，再
     改走新链路；仿真结束仍未等到则记入 `blocked`。
4. **同拍相邻包不可被换链拆开**。同一流同一发包拍的相邻包强制留在同一条链路
   上按序号连续安排。
5. 包的接收区间：
   `earliest_arrival = departure_tick + min_delay`，
   `latest_arrival   = departure_tick + max_delay`。

事件循环把发包与回执按时间合并，**同一拍先处理回执、再处理发包**，因此同拍
到达的回执可立即用于同拍发包的换链判断。

## 2. 公开 API

```python
from forwarding_sim import (
    # 模型
    LinkSpec, Packet, DrainReceipt, ScheduledPacket, BlockedPacket, SimResult,
    # 调度器与策略
    ForwardingScheduler,
    POLICY_STAY, POLICY_WAIT,
    SelectorContext, least_loaded_selector,
    # 决策标记（ScheduledPacket.decision）
    DECISION_INITIAL, DECISION_STAY, DECISION_SWITCH, DECISION_AFTER_RECEIPT,
    # 重放与独立复核
    ReceiveWindow, receive_windows, flow_trajectory, validate_schedule,
)
```

### ForwardingScheduler

```python
scheduler = ForwardingScheduler(
    links,                 # list[LinkSpec]，至少一条，id 不可重复
    idle_threshold,        # int，空闲需严格大于该值才可换链
    switch_policy=POLICY_STAY,   # 或 POLICY_WAIT
    selector=least_loaded_selector,  # 可选自定义选择器
)
result = scheduler.simulate(packets, receipts=None)  # -> SimResult
```

- `selector` 签名为 `(SelectorContext) -> link_id`；
  `SelectorContext` 暴露 `flow_id / seq / send_tick / current_link /
  candidates / planned_load / idle_ticks`。默认选择器选已安排发送总数最少
  的链路，平局取 id 字典序最小者。
- `SimResult.scheduled`：按 `(flow_id, seq)` 排序的 `ScheduledPacket`；
  `SimResult.blocked`：未能安排的包（目前仅 wait 策略下等不到回执）。
- 便捷方法：`result.packet(flow_id, seq)`、`result.flow_packets(flow_id)`。

### 重放与独立复核（不依赖调度器内部状态）

- `receive_windows(scheduled, links)`：逐包重算接收区间，并断言与调度记录
  一致，返回按 `(flow_id, seq)` 排序的 `ReceiveWindow`。
- `flow_trajectory(scheduled, links, flow_id)`：单条流按序号的轨迹。
- `validate_schedule(scheduled, links, receipts=None) -> list[str]`：独立
  复核并返回违例描述（空列表表示通过），覆盖：
  - 每拍每链路容量（含 `initial_queue` 预填）与“出发不得早于发包”；
  - 同拍相邻包不得被拆到不同链路；
  - 跨链换链的安全不等式；对 `after_receipt` 换链则独立复核回执确实存在、
    水位覆盖旧链路本流末包、且回执到达不晚于新链路首包出发拍。

## 3. 运行方法

```bash
# 题面指定的测试命令（工作区根目录）
python3 -m unittest discover -s tests -v

# 题面轨迹演示
python3 examples/demo.py
```

在 Python 隔离模式（`-I`，不自动注入当前目录）下，可显式指定路径：

```bash
python3 -I -c "import sys, unittest; sys.path.insert(0, '.'); \
suite = unittest.TestLoader().discover('tests'); \
sys.exit(0 if unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful() else 1)"
python3 -I examples/demo.py
```

## 4. 验证范围

全部用例均使用本地合成数据，共 37 个测试（3 个测试模块）：

- `tests/test_scheduler.py`
  - 题面轨迹：慢链在途时换快链不安全 → stay 维持老路；空闲足够后安全换链；
    wait 下收到回执后换链；等不到回执进 `blocked`；陈旧/别流回执不放行。
  - 同拍突发不被拆开、容量排队顺延、初始排队占用早期槽位、零延迟链路。
  - 空闲阈值边界（恰好等于阈值不换、超过才换）、首包选择器。
  - wait 挂起队列 FIFO、回执先于/同于发包拍到达、空输入、非法选择器。
  - 构造参数与输入校验（重复包、未知链路、非法字段）。
- `tests/test_replay.py`
  - 手算接收区间与重放结果一致、wait 策略回执后区间、流轨迹。
  - `validate_schedule` 对容量超限、同拍拆链、跨链乱序、出发早于发包、
    未知链路、初始排队超槽、回执缺失/水位不足/回执迟到的检出。
- `tests/test_integration.py`
  - stay/wait 两策略端到端 + 多流交错；换链后逐包接收区间按序号有序。
  - 容量跨流共享、每流出发与到达单调。
  - 固定随机种子的 25 组随机拓扑/流量，断言所有调度都通过独立复核。

## 5. 设计边界与取舍

- 仿真为**离线确定性**仿真：全部包与回执一次性给定，事件按拍排序处理；不
  模拟真实时钟、网络 I/O 或并发。
- “链路容量”只按已经安排的发送计数；`initial_queue` 视为仿真开始前已占用
  的容量槽，按每拍容量从第 0 拍起预填。
- wait 策略下挂起的同流包严格 FIFO，后来的包不得超越先挂起的包；回执放行后
  整条挂起队列跟随同一条新链路连续发送。
- 本模块只实现题面规定的防御性顺序/容量判断，不含任何攻击或规避载荷。
