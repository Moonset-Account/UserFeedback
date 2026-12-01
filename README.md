# lightseq — 滚动快门取证影像时序核对库

合成取证影像中，两盏指示灯各只持续亮起一次。画面只能记录每行**曝光期间**
是否曾经亮过，而滚动快门逐行曝光，再叠加遮挡行、掉帧与片间读出模式切换，
"画面里先看见甲" 并不等于 "甲真实先亮起"。本库在整数刻度上枚举全部可行解释，
输出两灯起点（真实亮起时刻）的全部可行先后关系，并为每种关系给出一条
**可重绘的曝光轨迹**；无可行解释时给出相互矛盾的观察核。

仅使用 Python 3.11 标准库，无第三方依赖。

## 语义约定

- 所有未知时刻（帧起点、灯起点、灯时长、步长）都取自整数刻度；`Problem.tick`
  记录刻度间距（正整数，默认 1），求解在刻度索引上进行。
- 行 `r` 的曝光为半开区间 `[e_r, e_r + E)`，`E` 为全片固定曝光长度。
  - 自上而下（`TOP_DOWN`）：`e_r = 帧起点 + r * step`
  - 自下而上（`BOTTOM_UP`）：`e_r = 帧起点 + (行数-1-r) * step`
- 灯亮区间也是半开区间 `[t, t + d)`。**半开区间严格相交**
  （`a_lo < b_hi 且 b_lo < a_hi`）才算该行曾经亮过；端点相切不算。
- 观察状态：
  - `LIT`：曝光期间至少一盏灯与该曝光区间相交；
  - `DARK`：两盏灯都不与该曝光区间相交；
  - `OCCLUDED`：遮挡行，不提供任何约束。
- 掉帧只跨过整帧周期：下一帧起点 = 上一帧起点 + `(dropped_before + 1) * 帧周期`。
- 一个片段共用同一读出模式；全程**最多切换一次**模式，且切换只能发生在
  `mode_switch_allowed_after` 标记的片间空档。
- 全局视界（可选）只约束未知**起点**；灯可以在视界外熄灭。未显式给视界时，
  由全部曝光窗口（含遮挡行）外扩推出。

## 公开 API

```python
from lightseq import (
    # 枚举
    Direction,        # TOP_DOWN / BOTTOM_UP
    RowState,         # LIT / DARK / OCCLUDED
    Relation,         # A_BEFORE_B / SIMULTANEOUS / A_AFTER_B
    # 输入模型
    ReadoutMode,      # ReadoutMode(direction, step_ticks)
    FrameSpec,        # FrameSpec(start_lo, start_hi, row_states, dropped_before=0)
    SegmentSpec,      # SegmentSpec(frames, mode_candidates, frame_period_ticks)
    LightSpec,        # LightSpec(start_lo=None, start_hi=None,
                      #            duration_lo=1, duration_hi=None)
    Problem,          # Problem(segments, exposure_ticks, light_a, light_b,
                      #         mode_switch_allowed_after=frozenset(),
                      #         horizon_lo_ticks=None, horizon_hi_ticks=None, tick=1)
    row_offset_ticks, # row_offset_ticks(mode, row, n_rows) -> int
    # 求解与结果
    solve,            # solve(problem) -> SolveResult
    SolveResult,      # .feasible .relations .witnesses .contradiction
                      # .n_readout_configs .describe()
    Trajectory,       # 可重绘轨迹：.render_text() / .light_interval(which)
    FrameTrace, RowTrace,
    Contradiction,    # .reasons .conflicting_observations .stage .describe()
    verify_trajectory,  # 独立复核，返回错误信息列表（空列表即通过）
)
```

`Relation` 的含义按真实亮起时刻比较：

- `A_BEFORE_B`：`t_a < t_b`（甲严格先于乙）
- `SIMULTANEOUS`：`t_a == t_b`（同时）
- `A_AFTER_B`：`t_a > t_b`（甲严格晚于乙）

`SolveResult.witnesses` 是 `{Relation: Trajectory}`，每种成立的关系恰好一条
见证轨迹；`Trajectory` 内含每个片段的读出模式、各帧起点、两灯的起点与时长，
以及逐行的半开曝光区间和每行被哪盏灯照亮（`lit_by_a` / `lit_by_b`）。

不可行时 `Contradiction.stage` 区分三个阶段：

- `readout`：没有满足帧起点范围、掉帧整周期与片间切换规则的读出配置；
- `light_domains`：灯的整数候选域（含视界交集）为空，与观察无关；
- `observations`：亮/暗行观察在全部读出配置与灯候选下都无法同时满足，
  `conflicting_observations` 给出贪心最小化后的矛盾核（删除核内任一观察即恢复可行）。

## 求解方法

1. **读出配置枚举**：按片段回溯枚举模式选择（强制最多一次切换、只能在标记空档）
   与各帧整数起点（由首帧范围 + 掉帧整周期递推）。
2. **灯候选枚举**：固定读出配置后，对每盏灯枚举整数 `(起点, 时长)`，
   只保留不与任何暗行相交的候选，并记录相交行位集；同一基线下保留位集互不相同
   的全部时长（短时长可能只扫过遮挡行，这是"画面先看见甲、乙却真实在先"
   一类见证所必需的，不能只留最长时长）。
3. **配对与定序**：两灯候选两两配对，要求亮行位集被两灯位集的并集覆盖，
   按 `t_a` 与 `t_b` 的比较归类三种关系，每种关系存档第一条见证。
4. **矛盾最小化**：不可行时贪心删除观察，定位不可缺少的最小矛盾核。

`verify_trajectory` 不依赖求解器内部结构，按题面规则逐条重算全部约束，
供测试与审计使用。

## 运行方法

```bash
# 完整测试（31 个用例，含 85 个随机实例的独立暴力预言机核对）
python3 -m unittest discover -s tests -v

# 端到端演示（遮挡陷阱与文本时序图）
python3 demo.py
```

## 验证范围

全部断言均在本地用合成数据实测通过（Python 3.11.6，无网络、无第三方依赖）：

- 正常场景：严格先于唯一关系、三关系并存、唯一同时关系、自下而上读出反转。
- 半开区间边界：灯在曝光结束时刻亮起 / 在曝光开始时刻熄灭都判定为不相交。
- 遮挡行：不参与亮暗判定，允许灯只扫过遮挡行而在画面中完全不可见。
- 视界：显式视界与灯范围取交集；候选域为空时给出 `light_domains` 阶段诊断；
  默认视界由曝光窗口推出。
- 掉帧：相邻帧起点差必须恰好是整数倍帧周期，越界在 `readout` 阶段报矛盾。
- 片间模式切换：标记空档允许切换、未标记空档拒绝切换、三片段两次切换被拒、
  步长候选被暗行约束筛选。
- 题面关键陷阱：
  - 上半帧先看见甲、乙真实起点仍可严格更早（乙的亮光只落在遮挡行）；
  - 片间空档 + 重叠帧起点范围让画面播放顺序与真实定序脱钩，三种关系全部成立；
  - 跨帧行窗口交错时，行号/帧序不能决定真实先后。
- 不可行诊断：贪心最小矛盾核，测试断言删除核内任一观察即恢复可行；
  并覆盖篡改轨迹被 `verify_trajectory` 捕获的审计场景。
- 随机化性质测试：60 个单片段 + 25 个双片段随机小实例，与独立实现的
  暴力全枚举预言机逐例比对可行关系集合，结果完全一致。

## 已知边界

求解器面向题面设定的有限整数小域做穷举，候选规模随帧起点范围与灯时长范围
线性/乘积增长；随机测试覆盖的实例规模为 2–4 行、1–2 帧/片段、视界 ≤ 10 刻度。
更大规模输入需要额外的区间传播/剪枝，当前版本未实现。
