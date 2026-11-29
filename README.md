# 双层归档介质块读取规划器（block_planner）

给定双层介质的逻辑区段到物理轨道映射、坏区替代轨道、磁头初始位置和若干有依赖的读请求，
本库求出**总耗时最短的合法读取顺序**，并返回每个请求**何时具备全部数据**。

纯标准库实现，面向 Python 3.11.6 (`python3`)。

---

## 1. 物理模型

### 1.1 双层轨道

每层有 `tracks_per_layer` 条**逻辑轨道**和 `spare_tracks_per_layer` 条**备件轨道**
（坏区替代区）。一层的物理轨道跨度 `stride = tracks_per_layer + spare_tracks_per_layer`：

```
layer 0:  轨道 0 .. stride-1            (逻辑在前，备件在后)
layer 1:  轨道 stride .. 2*stride-1
```

两层相同编号的逻辑轨道在径向上对齐（光头正下方），因此换层时的"对齐轨道"就是
`layer*stride + 该层内轨道号`。

### 1.2 逻辑块与带

逻辑块全局编号 `0 .. 2*tracks_per_layer*tabs_per_track - 1`，按层连续编号。
每层按 `zone_width` 条轨道切成一个**带（band）**，带是坏区的最小替换单位：

- 带 `b` 覆盖 `zone_width * tabs_per_track` 个连续逻辑块；
- 未重映射时，带的物理起点是它在本层逻辑区内的原址；
- `Remap(band, physical_start)` 把整条带搬到某层的任意 `zone_width` 条连续物理轨道上。

`DriveMap` 构造时校验：整条带不跨层、不出介质、不与其它带原址或其它重映射重叠
（坏区替代轨道不得覆盖在册数据）。重映射可以落在**本层或另一层**的备件区——
落在另一层时，块在逻辑上仍与邻居相邻，物理上却跑到介质另一端，这正是题目要求的坏区场景。

### 1.3 读请求与共享

`ReadRequest(request_id, blocks)` 声明一个请求需要的块。块即物理扇区：
**同一个块被多个请求引用时只读一次**，所有引用它的请求同时受益。
依赖体现在"请求在它的最后一块被读到的时刻才具备全部数据"。

### 1.4 计费

计费单位为 tick，全部由几何显式给出（无隐藏常数）：

| 项目 | 规则 |
| --- | --- |
| 同层寻道 | `track_seek_cost * 物理轨道距离` |
| 换层寻道 | `track_seek_cost * 物理轨道距离`，距离从**换层入点**起算 |
| 换层固定开销 | `layer_switch_cost`，仅当两次访问跨层时收取 |

换层入点由 `layer_direction[目标层]` 决定：

- `SAME_DIRECTION`：保持径向相位，从**对齐轨道**起算
  （入点 = 目标层起点 + 源轨道在本层内的偏移）；
- `OPPOSITE_DIRECTION`：从目标层的**带边缘**（该层第一条物理轨道）起算。

两种模式必须分开建模，否则换层后的首段寻道长度会算错。默认
`layer_direction=("same_direction", "opposite_direction")`，可由调用方覆盖；
库本身不对真实螺旋方向作任何假定。

同一轨道上的多个块合并为一次访问（同轨读取不再额外计费）。

---

## 2. 公开 API

### 2.1 常量

| 名称 | 含义 |
| --- | --- |
| `SAME_DIRECTION` / `OPPOSITE_DIRECTION` | 层方向模式字符串 |
| `DEFAULT_TRACK_SEEK_COST` | 默认 1 tick/轨道 |
| `DEFAULT_LAYER_SWITCH_COST` | 默认 4 tick/次 |
| `MAX_INDEPENDENT_BLOCKS` | `15`，独立块上限 |

### 2.2 几何与布局

```python
DriveGeometry(
    tabs_per_track: int,
    tracks_per_layer: int,
    spare_tracks_per_layer: int = 0,
    layers: int = 2,
    layer_direction: tuple[str, str] = (SAME_DIRECTION, OPPOSITE_DIRECTION),
    track_seek_cost: int = 1,
    layer_switch_cost: int = 4,
)
```

只读派生属性与方法：`stride`、`total_tracks`、`total_blocks`、
`band_start(layer)`、`logical_start/logical_end(layer)`、`spare_start/spare_end(layer)`、
`layer_of_track(track)`、`layer_of_block(block)`。

```python
Remap(band: int, physical_start: int, note: str = "")
DriveMap(geometry: DriveGeometry, zone_width: int, remaps: Mapping[int, Remap] = {})
```

`DriveMap` 方法：

| 方法 | 说明 |
| --- | --- |
| `resolve_block(block) -> (physical_track, physical_sector)` | 逻辑块到物理位置 |
| `resolve_blocks(blocks)` | 批量版本 |
| `band_of_block(block)` / `band_physical_start(band)` / `home_start(band)` | 带信息 |
| `layer_of_block(block)` | 块所在物理层 |
| `is_remapped(band)` | 该带是否被重映射 |
| `layout_issues()` | 重新扫描物理区间，返回重叠诊断（空表示无冲突） |

### 2.3 请求

```python
ReadRequest(request_id: str, blocks: tuple[int, ...])
make_request(request_id, blocks)          # 便捷构造
required_blocks(requests) -> tuple[int, ...]   # 并集、升序
candidate_tracks(blocks, drive_map) -> tuple[int, ...]
validate_requests(requests, geometry) -> dict
```

请求内不得重复块、不得为空、块编号必须在介质范围内；请求 id 全局唯一。

### 2.4 规划

```python
HeadState(physical_track: int | None = None)
```

`physical_track=None` 表示磁头位置未知，首次访问不计寻道；给定时按 1.4 计费，
包括首个访问就是换层的情况。

```python
plan_reads(
    drive_map: DriveMap,
    head: HeadState,
    requests: Sequence[ReadRequest],
    max_independent_blocks: int = 15,
) -> Plan

plan_for_order(
    drive_map: DriveMap,
    head: HeadState,
    requests: Sequence[ReadRequest],
    track_order: Sequence[int],
) -> Schedule
```

`plan_reads` 返回全局最优解（见第 3 节）。`plan_for_order` 不优化，只对**给定轨道顺序**
按 1.4 的规则逐段计价，用于复核或对照。

### 2.5 返回结构

`Plan`：`schedule`、`head`、`exact`、`cost_model`、`notes`。

`Schedule`：

| 字段 / 方法 | 说明 |
| --- | --- |
| `steps: tuple[ReadStep, ...]` | 有序访问序列 |
| `first_ready_at: dict[str, int]` | 请求 id → 具备全部数据的 tick |
| `all_ready_at: int` | 全部请求完成时刻（= 总耗时） |
| `total_cost: int` | 总耗时 |
| `independent_blocks` / `tracks` | 覆盖的独立块 / 访问的物理轨道 |
| `request_ready(request_id)` | 便捷查询 |
| `summary()` | 人类可读的逐步账单 |

`ReadStep`：`order`、`track`、`layer`、`sectors`、`blocks`、`move`、`cost`、
`cumulative_cost`、`completes`、`request_ready_at`。

`MoveCost`：`from_track`、`from_layer`、`to_track`、`to_layer`、`layer_changed`、
`seek_origin`、`distance`、`seek_cost`、`switch_cost`、`total`。
**`seek_cost + switch_cost == total` 恒成立。**

### 2.6 独立复核

```python
CostModel(geometry).move(from_track, to_track) -> MoveCost
verify_schedule(plan, drive_map, requests) -> None
```

`verify_schedule` 从零重算：每段迁移是否等于 `CostModel` 的独立计算、累计时间是否逐段正确、
块是否都被读到且只读一次、块是否确实位于被访问的轨道与扇区、每个请求的完成时刻是否等于
其最后一块落地的累计 tick。任何不符抛 `AssertionError`。

### 2.7 异常

`PlanError`（基类，`ValueError` 子类）、`GeometryError`（几何/布局非法）、
`RequirementError`（请求或块数上限非法）。

---

## 3. 算法与最优性

一段读取路线就是对"承载所需块的物理轨道集合"的一个排列。由于两段之间的费用只取决于
**有向轨道对**（换层入点规则是确定的），这是一个非对称 TSP；用 **Held-Karp 子集 DP**
在 `O(n^2 · 2^n)` 内精确求解，`n` 为不同轨道数（≤ 15，因为独立块 ≤ 15）。

- 起点处理：直接以 `head` 的初始迁移开销初始化 DP 的单轨道状态；
- 平局确定性：等值转移保留更小轨道号的前驱，终态同样取更小下标，结果可复现；
- 超过上限抛 `RequirementError`，不会静默退化为启发式；
- 15 块 / 15 轨道实测约 0.4 秒。

最优性由测试中的**暴力全排列**独立对拍（不做任何剪枝），而非自证。

---

## 4. 运行

```bash
# 全部测试（76 项）
python3 -m unittest discover -s tests -v

# 单个文件
python3 -m unittest tests.test_remap -v

# 交互示例（坏区远置场景，输出见 5.4 的账单）
python3 examples/demo.py
```

仓库结构：

```
block_planner/
  __init__.py     # 公开 API 汇总
  model.py        # 几何、带、重映射、请求
  planner.py      # CostModel、Held-Karp、计费与审计
examples/
  demo.py         # 坏区远置的完整示例
tests/
  test_model.py        # 几何/映射/重映射校验（21）
  test_costs.py        # 换层入点、寻道与换层分别计费、逐段累加（14）
  test_planner.py      # 最优性对拍、共享、就绪时刻、参数校验（20）
  test_remap.py        # 坏区远置场景，逐步手算回账（12，见下）
  test_interleaved.py  # 交错/回穿/随机对拍/审计篡改（9）
```

---

## 5. 验证范围（全部来自实际执行）

### 5.1 正常场景

- 双层编号、带划分、扇区局部编号；无备件（`spare_tracks_per_layer=0`）的退化几何可用；
- 单请求、多请求、同轨多块合并为一次访问；
- 同一块被 2~3 个请求共享时只计一次，且完成时刻各自独立；
- `plan_for_order` 复现最优路线时费用与就绪表完全一致，也可用于表达更差的路线。

### 5.2 边界

- 独立块数 0/1/15/16；`max_independent_blocks` 取 0、负数、>15、布尔、浮点；
- 空请求、请求内重复块、块越界、请求 id 重复；
- 磁头在介质外、负数磁头、`physical_track=None`；
- 换层零距离只收 `layer_switch_cost`；同层零距离不收任何费用；
- 重映射跨层被拒、出介质被拒、压到在册带被拒、两条重映射互相重叠被拒。

### 5.3 交错与方向

- 四种 `layer_direction` 组合下逐对枚举 `(from, to)` 全部 256 组，核对入点、距离、
  `seek_cost + switch_cost == total`；
- 最优路线需要两次跨层（回穿）时收费正确；同一次行程跨层两次即收两次换层费；
- 方向模式改变会改变最优总耗时（同方向对齐 vs 反方向入带边缘），测试给出两种模式的
  具体数值差。

### 5.4 坏区重映射（题目重点，`tests/test_remap.py`）

布局：8 逻辑 + 2 备件轨道/层，`zone_width=2`，`tabs_per_track=4`；
带 1（逻辑块 8..15）原址是 layer 0 的轨道 2..3，被搬到 **layer 1 备件区轨道 18..19**。

逐步回算（磁头初始在物理轨道 2）：

| 段 | 迁移 | 类别 | 入点 | 距离 | seek | switch | 累计 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 2 → 0 | 同层 | — | 2 | 2 | 0 | 2 |
| 2 | 0 → 18 | 换层（入 L1 为反方向） | 10（L1 带边缘） | 8 | 8 | 4 | 14 |
| 3 | 18 → 19 | 同层 | — | 1 | 1 | 0 | 15 |

测试同时**手工枚举全部 6 种访问顺序**，得到费用
`{(0,18,19):15, (0,19,18):16, (18,19,0):26, (18,0,19):37, (19,18,0):26, (19,0,18):38}`，
断言最优点为 `(0,18,19)`、总耗时 15，并逐段核对 `seek_origin/distance/seek_cost/
switch_cost/cumulative_cost`。对照实验证明：若带 1 未坏（在原址），同样请求更便宜；
若顺着逻辑顺序先读远置坏区，费用升至 26。

### 5.5 对拍与审计

- 小规模随机几何（单层 4/6 轨道、四种方向、不同单价、磁头已知/未知）40 例，
  `plan_reads` 与全排列暴力最优值逐一相等；
- 交错随机（含随机重映射、多请求共享块）25 例，同样对拍，并独立重算每个请求的就绪时刻；
- `verify_schedule` 接受真实计划，并对"篡改总耗时 / 篡改单段费用 / 漏读块"三类
  篡改计划抛 `AssertionError`。

### 5.6 未覆盖 / 已知限制

- 仅支持两层（`layers != 2` 直接拒绝）；
- 计费模型不含旋转延迟与传输时间，只有寻道与换层两项；
- 不做坏区检测，也不存在"某块当前不可读"的状态——坏区由调用方通过 `Remap` 表达；
- 独立块 > 15 直接拒绝，没有近似解；
- 头位置未知时的初始迁移视为免费（无参照可计费），这是明确约定而非物理断言。
