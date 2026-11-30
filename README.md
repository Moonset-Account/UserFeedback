# 离线专线发送编排（Offline Dedicated-Line Orchestration）

固定专线只暴露**发送时刻与档位**（外部链路账单可见），需要找一张**共同发送时间表**，
让若干种可能的合成业务曲线（到达记录）都能在同一张外部可见时间表上按时完成；
档位中空出的单元按填充计费，目标是最小化**最坏情况下的填充量**，
并列时按时间表字典序择优。每条到达记录在共同时间表上**独立回放**分配。

## 1. 离散模型约定

| 概念 | 含义 |
| --- | --- |
| cell | 定长时间单元，从 `0` 开始编号 |
| 档位块 `Block` | 某档位 `tier` 的一个块，含 `capacity` 个连续 cell |
| 切档停顿 `switch_pause` | 相邻两个**不同档位**块之间插入的停顿 cell 数；同档位相邻块之间无停顿。停顿 cell 不可承载任何通知 |
| 通知 `Arrival` | `(notification_id, size, arrival, group_id?)`，占用 `size` 个连续 cell |
| 等待上限 `wait_limit` | 通知可放置窗口为闭区间 `[arrival, arrival + wait_limit]` |
| 不可拆组 | 同 `group_id` 的通知合并为一个整体，必须完整落在**同一个档位块**的连续 cell 中；组窗口为 `[max(arrival), min(arrival + wait_limit)]`，大小为成员 size 之和 |
| 填充 padding | 档位块中未被某条记录使用的 cell，即该记录的填充计费量 |

一条通知（或一个组）的落位 `Placement` 必须满足：

1. 起止 cell 完全落在其窗口 `[release, deadline]` 内；
2. 完整落在某个档位块内（组不可跨块、不可被停顿切割）；
3. 同一条记录内各落位互不重叠；不同记录之间互不影响（独立回放）。

### 优化目标

对一张时间表 `T` 和记录 `r`，记其使用量为 `used(r)`，则填充量
`padding(r) = provisioned(T) − used(r)`，其中 `provisioned(T)` 是所有档位块
容量之和（停顿不计入档位供应）。因此

```
max_r padding(r) = provisioned(T) − min_r used(r)
```

最小化最坏填充等价于**最小化对外供应的总 cell 数 `provisioned(T)`**。
求解器按两级字典序择优：

1. `provisioned` 最小；
2. 再按完整槽位编码元组 `slot_codes` 的 Python 字典序最小
   （档位 cell 记档位名，停顿 cell 记 `"P"`）。

## 2. 公开 API

模块：`orchestrator.py`（仅使用 Python 3.11 标准库，无第三方依赖）。

### 数据类

- `TierConfig(name, capacity)`：档位名与单块容量（正整数）。
- `Arrival(notification_id, size, arrival, group_id=None)`：单条通知。
- `ArrivalRecord(record_id, arrivals)`：一组可能的到达记录。
- `Block(tier, capacity, start_cell, end_cell)`：时间表中的档位块。
- `Placement(item_id, member_ids, block_index, start_cell, end_cell)`：落位；
  组的 `item_id` 形如 `"group:<组id>"`。
- `Timetable(blocks, slot_codes, switch_pause)`：对外可见时间表；
  属性 `provisioned_cells`、`total_span_cells`。
- `ReplayResult(record_id, placements, used_cells, provisioned_cells)`；
  属性 `padding_cells`。
- `Conflict(record_id, window, required_capacity, available_capacity, reason, item_id)`：
  不可行时的冲突窗口与容量。
- `SchedulingResult(timetable, replays, worst_padding, padding_by_record,
  optimal_provisioned_cells, explored_nodes)`。

### 求解器

```python
from orchestrator import (
    Orchestrator, TierConfig, Arrival, ArrivalRecord,
    build_common_timetable, InfeasibleScheduleError,
)

orch = Orchestrator(
    tiers=[TierConfig("A", 2), TierConfig("B", 3)],
    wait_limit=5,
    switch_pause=1,
    node_limit=5_000_000,   # 搜索节点保护阈值，超限抛 OrchestrationError
)
orch.add_record(ArrivalRecord("r1", (
    Arrival("n1", size=2, arrival=0),
    Arrival("n2", size=1, arrival=1, group_id="g1"),
    Arrival("n3", size=1, arrival=2, group_id="g1"),
)))
result = orch.solve()

result.timetable.slot_codes        # 例：('A','A','P','B','B','B')
result.worst_padding               # 最坏填充量
result.padding_by_record           # 各记录填充量
replay = orch.replay(result.timetable, "r1")   # 独立回放
```

便捷入口：

```python
result = build_common_timetable(tiers, records, wait_limit, switch_pause)
```

不可行时抛出 `InfeasibleScheduleError`，其 `conflicts` 字段列出相冲突的
窗口 `[release, deadline]`、所需容量、诊断时间表上的可用容量及原因，覆盖：

- 通知/不可拆组的等待窗口短于占用量（内在不可行）；
- 等待窗口内没有任何单个档位块能容纳该通知/不可拆组；
- 时间轴总容量不足；
- 窗口内容量被其他通知争抢或被停顿切割（碎片化）。

## 3. 求解方法

- 将每条记录归一化为若干可调度单元（单通知或不可拆组），计算各自窗口。
- DFS 枚举块序列：每步选择一个档位追加块；异档位先插入 `switch_pause`
  个停顿，同档位直接相邻。块起点越过最晚截止时刻即终止该分支。
- 每个中间时间表用带回溯的约束判定 `can_replay` 检查**所有记录**是否都可落位；
  全部可落位即得到候选，按 `(provisioned, slot_codes)` 保留最优。
- 剪枝：供应量达到已知最优即停；窗口已完全落在当前游标之前且无足够单块容量即停；
  内在不可行（窗口短于占用、总容量不足）在搜索前直接产出冲突。
- 搜索是完备的（在 `node_limit` 内），因此得到的是全局最优共同时间表。

## 4. 运行方法

```bash
python3 -m unittest discover -s tests -v
```

隔离模式（忽略环境变量与用户站点包）同样通过：

```bash
python3 -I -m unittest discover -s tests
```

## 5. 验证范围

`tests/test_orchestrator.py` 共 28 个测试，全部基于本地合成数据：

- **正常编排**：单档位零填充、填充计费、多块需求、最坏填充目标。
- **切档停顿**：异档位块间恰好插入 `switch_pause` 个停顿且停顿不被占用；
  同档位相邻块无停顿。
- **字典序择优**：供应量并列时取槽位编码字典序最小方案。
- **不可拆组**：组内连续且同块、不可跨块（不可行并给冲突）、窗口取到达极值。
- **窗口边界**：截止时刻恰好落位、release 约束、窗口短于占用即不可行。
- **多记录交错**：同一张表服务多条记录、回放独立且确定性、冲突记录报窗口与容量。
- **空记录与输入校验**：空记录零供应、非法档位/通知/重复 id 的异常。
- **诊断与回放**：未知记录、不兼容时间表回放冲突、碎片化争抢分支、节点上限、
  中等规模性能冒烟（< 5s，且校验填充自洽、落位不压停顿）。
- **穷举交叉验证**：`tests/brute_force.py` 是与生产求解器独立的参考实现，
  直接枚举合法槽位序列。固定场景 + 40 组随机普通实例 + 30 组含不可拆组随机实例，
  逐例断言主求解器与穷举在**供应量与完整槽位编码**上完全一致；
  另有 15 组随机不可行实例，断言双方都判不可行。

### 已知边界

- DFS 为精确枚举，复杂度随档位种类、窗口长度和通知数指数增长；
  提供 `node_limit` 保护，超出会显式报错而非静默返回次优解。
  随机交叉验证刻意保持小规模（容量 ≤ 4、单元数 ≤ 4、窗口 ≤ 6），
  以保证穷举可在亚秒级完成并具备独立核对能力。
- 冲突诊断中的“可用容量”基于一张按档位循环铺设的诊断时间表计算，
  用于定位冲突窗口与容量关系；它是诊断信息，不改变最优性结论。
