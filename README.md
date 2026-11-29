# 光终端上行周期授权规划器

多个光终端（ONU）共用一根上行光纤，中心控制器必须为每个终端规划发射窗口，
使各信号抵达中心的时刻互不相撞。本包用整数时隙模型实现精确的周期授权规划，
输出**中心接收时间表**与**各终端本地发射时间表**，并提供独立的回放检查器。

## 建模约定

| 概念 | 约定 |
| --- | --- |
| 时间单位 | 全部为整数时隙；窗口采用半开区间 `[start, end)`，占用 `end-start` 个时隙 |
| 单程/往返时延 | `Terminal.one_way_delay` 为单程传播时延，`rtt = 2 * one_way_delay`（题面规定） |
| 帧 | 不可拆分，必须在同一终端、同一档位的一次连续发送内完成 |
| 档位速率 | `Gear.rate` 为每时隙承载字节数；帧发送时隙 = `ceil(bytes / rate)` |
| 前导 | 每个突发（一次开光）计一次 `Scenario.preamble`；同终端同档位连续多帧只算一次 |
| 新突发 | 切换终端或切换档位都会开启新突发，突发窗口包含前导区间 |
| 保护间隔 | 新突发所属终端的 `guard[(上一突发档位, 本突发档位)]`；缺省键按 0；同档位键通常配 0 |
| 授权链路 | 授权最早在中心时刻 0 下发；突发前导开始时刻 `>= rtt + processing_time`，即 `grant_send + one_way_delay + processing_time <= 本地发射开始`，规划结果取等号 |
| 最晚抵达 | 帧的中心接收右端点 `<= Frame.deadline` 才算如期；等号成立即如期 |
| 周期边界 | `Scenario.period=None` 时只受各帧 deadline 约束；给出整数时所有窗口右端点 `<= period` |

本地坐标与中心坐标严格相差一个单程传播时延：
`local = center - one_way_delay`，
授权下发时刻 `grant_send = burst_center_start - rtt - processing_time`。

### 优化目标（字典序）

1. 最大化如期抵达的总字节数（无法如期的帧直接不调度，不产生“迟到帧”）；
2. 总字节相同时，最小化周期末尾占用时刻 `tail_time`（最后一个中心接收突发的右端点）。

规划采用子集动态规划，状态为 `(已选帧掩码, 末帧, 末帧档位)`，
对至多 12 帧精确枚举所有可行的帧顺序与档位组合，复杂度约 `O(2^n · n^2 · g^2)`。

> 说明：在“字节优先、tail 最小”且档位无额外使用成本的目标下，最快档位恒不劣，
> 因此最优解不会主动降速切档；切档机制（保护间隔+新前导）仍完整实现，
> 并通过手工构造的多突发时间表在回放器中验证。

## 公开 API

```python
from onu_scheduler import (
    Gear, Terminal, Frame, Scenario,  # 输入模型（frozen dataclass，构造时校验）
    Burst, FrameWindow, Schedule,     # 输出时间表
    plan,                             # plan(scenario) -> Schedule
    replay, ReplayReport,             # replay(scenario, schedule) -> ReplayReport
    render_schedule,                  # 两套时间表的可读文本
)
```

- `plan(scenario: Scenario) -> Schedule`
  - `Schedule.center_timetable`：按中心抵达时刻排序的 `Burst` 序列
  - `Schedule.terminal_timetables`：各终端本地发射 `Burst` 序列
  - `frame_center_windows` / `frame_local_windows`：单帧两套坐标窗口
  - `on_time_bytes`、`tail_time`、`selected_frame_ids`
  - 无任何帧可如期时返回空规划（空元组、零字节、tail=0）
- `replay(scenario, schedule) -> ReplayReport`
  - 独立于规划器重放，字段 `ok / violations / warnings / scheduled_frames / on_time_bytes / tail_time`

回放检查覆盖：引用完整性与帧不重复、中心窗口（含前导）互不相撞、
帧背靠背与时隙数 `ceil(bytes/rate)`、突发间 guard、每突发前导、
授权链路非负且满足处理时间、deadline 与 period 边界、
本地/中心坐标严格相差单程时延、终端本地突发互不重叠、汇总字段自洽。

## 运行方法

```bash
python3 -m unittest discover -s tests -v   # 全部测试（无第三方依赖，标准库）
python3 demo.py                            # 三终端合成数据端到端演示
```

环境：Python 3.11.6，仅使用标准库。

## 验证范围与证据

测试共 26 个（`tests/` 下三个文件），全部通过：

- `test_basics.py`：单帧时刻换算与授权取等号、deadline 等号边界、
  period 边界、同终端同档单次前导、手工多突发验证切档 guard/前导、
  guard 缺省键按 0、跨终端 guard 由 DP 生效、两终端交错与本地坐标、
  rtt=2·owd、全部输入校验（含 12 帧上限）。
- `test_optimality.py`：40 组随机合成场景（1–6 帧、2–3 终端、多档位、
  随机 guard/紧 deadline/period）与**独立暴力枚举**（全排列 × 档位组合）
  逐组比对 `(如期字节, tail)` 完全一致；12 帧规模计时（实测最坏约 0.9 s，
  断言 < 10 s）且回放通过；手工字典序 tie-break；
  两类时间表篡改（相撞/授权矛盾、越过 deadline）均被回放器判违规。
- `test_edge_cases.py`：零前导零处理、传播过远全部丢弃、
  字节最大子集取舍、三终端交错且同终端帧合并为单次开光、
  重复运行确定性、tail tie-break、period 拒绝本可如期的帧。

暴力参照与回放器均独立于 DP 规划器实现；所有断言均来自本机实际执行，
未联网、未安装第三方依赖。
