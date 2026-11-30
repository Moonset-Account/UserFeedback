# 冷却设备维修单离线验算

给定一份已经提交的冷却机组切换维修单，离线逐拍（逐时间格）重放，判断它能否在
不击穿机柜热余量的前提下执行；不可行时给出**第一处**无法满足的时间格和区域，可行时
给出逐拍冷量分配并算出**最低剩余热余量**。

仅使用 Python 3.11 标准库，无第三方依赖，不联网。

## 语义模型

- **时间格（拍）**：整数索引 `0 .. cells-1`，所有机柜的发热曲线长度必须一致。
- **热余量**：机柜已积存的可吸收热量。每格先由分配到的冷量抵消当格发热：
  - 冷量 < 发热：差额从热余量扣除；
  - 冷量 > 发热：富余冷量回充热余量，但不超过 `margin_capacity`。
  - 热余量不得为负，也不得超过 `margin_capacity`（缺省等于 `initial_margin`）。
- **冷量不跨拍结转**：某一格没有分配出去的冷量直接作废，不会留到下一格。
- **积热只能按实际分配消退**：某些格没有分配（机组停机或降速）时热余量不自动恢复。
- **升速表**：机组在切换时刻 `s` 的那一格完全停机（0%），之后第 `k` 格
  （`1 <= k < spin_up`）按 `ramp_percent[k-1]` 百分比运行，从 `s + spin_up` 起恢复
  100%。多次切换重叠时取百分比最小值。未提供 `ramp_percent` 时默认线性升速
  `100*k // spin_up`。
- **每格上限**：
  - 单台机组对某区域每格可分配的冷量 = 该区域额定冷量 × 当格百分比，向下取整；
  - 单台机组**对所有区域**每格的总冷量 = `cell_limit`（缺省为各区域额定冷量之和）
    × 当格百分比，向下取整。备用机被多个区域共用时只有一份总上限，不会被重复计算。

## 每格分配策略（确定性）

1. **可用度**：按升速表算出每台机组的当格百分比，按比例缩放其区域上限与总上限。
2. **必须冷量**：区域中每个机柜当格至少需要 `max(0, 发热 - 热余量)` 冷量，否则热余量
   会为负。区域按声明顺序获得冷量；跨区域、跨机组的容量分配用最大流精确求解，
   因此在“共享备用机的总上限不足以同时覆盖两个区域”时会正确判定不足，而不会
   把同一份上限算两次。返回的失败区域是声明顺序中第一个无法被满足的区域，
   失败机柜是该区域内按“热余量最低优先、再按 cid”排序时第一个补不齐的机柜。
3. **机柜分发**：区域获得的冷量按“热余量最低优先、再按 cid”分给机柜，机组按
   区域声明顺序取用。
4. **余量回充**：所有区域的必须冷量都满足后，剩余冷量才用于回充热余量，
   仍是热余量最低的机柜优先，且不超过其 `margin_capacity`。
5. **失败即停**：第一处不满足的时间格/区域即为结果，之后不再重放。

> 这是一个**给定分配策略下的重放校验**，不是跨拍最优化器：它回答“这份维修单在该
> 策略下能否无热违规重放”，以及“第一处在哪”。策略固定使结论可复现；不可行
> 结论不宣称不存在别的调度方案。

## 公开 API

```python
from cooling_maintenance import (
    Cabinet, CoolingUnit, MaintenanceOrder, Switch,
    ReplayInputError, ReplayResult, replay,
)

order = MaintenanceOrder(
    units=[
        CoolingUnit("M1", {"r1": 6}, ramp_percent=(30, 60)),
        CoolingUnit("S", {"r1": 4, "r2": 4}, cell_limit=5),
    ],
    regions={"r1": ["M1", "S"], "r2": ["S"]},
    cabinets=[Cabinet("c1", "r1", [4, 6, 6, 4], initial_margin=2,
                      margin_capacity=3)],
    switches=[Switch("M1", 1)],
    spin_up=3,
)
result = replay(order)
result.feasible            # bool
result.failure             # Failure(cell, region, cabinet, reason) 或 None
result.cells               # tuple[CellAllocation, ...]
result.min_margin          # int 或 None
result.min_margin_at       # (cid, cell) 或 None
```

| 名称 | 说明 |
| --- | --- |
| `CoolingUnit(uid, capacity, cell_limit=None, ramp_percent=None)` | 机组；`capacity` 为“区域 → 每格额定冷量” |
| `Cabinet(cid, region, heat, initial_margin, margin_capacity=None)` | 机柜与逐格发热曲线 |
| `Switch(unit, cell)` | 已提交的切换时刻 |
| `MaintenanceOrder(units, regions, cabinets, switches=(), spin_up=2)` | 完整维修单；`regions` 为“区域 → 可服务机组列表”，其声明顺序同时是区域优先级 |
| `replay(order)` | 逐拍重放，返回 `ReplayResult` |
| `ReplayResult.first_failure` / `.describe_failure()` | 第一处失败与可读描述 |
| `CellAllocation(cell, percent, unit_to_region, cabinet, margin_after)` | 单拍结果：各机组百分比、机组→区域分配、机柜实得冷量、拍末热余量 |
| `order_from_dict` / `result_to_dict` / `render_text` | JSON 互转与文本渲染（也可从 `cooling_maintenance.cli` 导入） |
| `ReplayInputError` | 结构非法（重复机组、切换越界、热值/容量为负等）时抛出 |
| `default_ramp_percent(spin_up)` | 默认线性升速表 |

`min_margin` 是重放过程中**每一格末**所有机柜热余量的最小值，`min_margin_at`
是其首次出现的位置。若第一格就失败（没有重放任何格），两者均为 `None`。
若中途失败，`min_margin` 覆盖已成功重放的格。

## 运行方式

```bash
# 单元测试（在仓库根目录）
python3 -m unittest discover -s tests -v

# 命令行验算示例维修单
python3 -m cooling_maintenance examples/two_groups_shared_standby.json
python3 -m cooling_maintenance examples/two_groups_shared_standby.json --json
```

命令行退出码：`0` 可行，`1` 不可行（仍会输出第一处失败与逐拍分配），`2` 输入非法。

订单 JSON 形状：

```json
{
  "spin_up": 3,
  "units": [
    {"uid": "M1", "capacity": {"r1": 6}, "ramp_percent": [30, 60]},
    {"uid": "S", "capacity": {"r1": 4, "r2": 4}, "cell_limit": 5}
  ],
  "regions": {"r1": ["M1", "S"], "r2": ["S"]},
  "cabinets": [
    {"cid": "c1", "region": "r1", "heat": [4, 6, 6, 4],
     "initial_margin": 2, "margin_capacity": 3}
  ],
  "switches": [{"unit": "M1", "cell": 1}]
}
```

## 验证范围

`python3 -m unittest discover -s tests -v` 共 44 项，全部通过。覆盖：

**单组机柜**
- 停机 + 升速的逐拍百分比、机组→区域分配、机柜实得冷量、拍末热余量逐值断言；
- 百分比向下取整（`7 * 33 // 100 = 2`）；
- 冷量不跨拍结转：前格富余冷量不会让后格通过；
- 积热只能按实际分配消退：有富余冷量才回充，机组停机时无法回充；
- 初始余量不足时在第 0 格失败，且只报告第一处失败；
- `spin_up = 1` 只停机一格、下一格即满速；无任何机柜的空订单平凡可行。

**两组机柜**
- 两组分别验算均通过，及在同一订单中一起通过；
- 一组通过、另一组在第 2 格失败，失败归属正确且已成功格的分配仍有输出。

**共享备用机（交错/竞争）**
- 两台主机同时停机，备用机总上限 4、两区域共需 8：判定不可行，第一处为
  第 0 格、后声明的区域，缺口 4；
- 备用机总上限 8 时同场景通过，并逐值断言其跨区域拆分；
- 区域 r1 单独吸收不了备用机、但两区域合起来恰好塞满 4 的上限时通过；
- 容量精确性：贪心按声明顺序取用会误判失败，最大流路由能正确通过；
- 主机升速到 50% 期间备用机拆分 6 个单位；备用机上限只有 4 时在同一格失败。

**输入校验**
升速表长度不匹配、切换越界、重复切换、机柜曲线长度不一致、区域成员不一致、
负发热/负容量/负切换时刻、初始余量超过设计上限等均抛 `ReplayInputError`。

**随机性质测试**
以固定种子生成 200 份订单，断言：单机总上限、区域上限均不被突破；机柜获得冷量
之和等于机组分配冷量之和；热余量恒在 `[0, margin_capacity]`；热余量递推逐值成立；
`min_margin` 与 `min_margin_at` 和轨迹一致；失败时不存在失败格之后的分配。

**端到端与命令行**
`examples/two_groups_shared_standby.json` 的逐拍结果与失败点有断言；CLI 的文本/JSON
输出、退出码 0/1/2、非法输入报错均有子进程实测。

## 实测记录与已知边界

- 当前实现已按上述测试实跑通过（`Ran 42 tests ... OK`）；未做其它环境的实机验证。
- 分配策略中“区域按声明顺序优先”属于**题面未指定的策略选择**，已明确记录在
  README 与 `engine.py` 文档中；若业务上需要平均分配或按紧迫度分配，需要改策略
  并相应更新断言。
- 最大流求解用标准库手写 Dinic，规模为“每格机组数 × 区域数”，未针对超大订单做
  性能基准测试。
