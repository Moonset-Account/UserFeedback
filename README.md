# 嵌入式运行时小对象尺寸档选择器 / slab 分配规划器

为一组已知的小规模分配/释放轨迹，选择**同一张**不超过四档的尺寸表（每档给出槽位
字节宽度与每段连续页数），使所有轨迹在执行期间达到的**最坏已申请页数峰值**最小；
峰值相同时，按**累计槽内浪费字节**择优。每条轨迹同时输出一份可逐事件回放的具体
方案：每个对象的字节地址、所用段与槽、以及整段归还（还页）的精确时刻。

## 规则映射（题面 → 实现）

| 题面规则 | 实现位置 |
| --- | --- |
| 一段连续页只服务一个尺寸档 | `Segment` 绑定唯一 `class_index`；同一段内槽宽恒定 |
| 槽起点须满足对象对齐 | 槽地址 `start_page*page_size + slot*slot_size` 必须是 `alignment` 的倍数（2 的幂） |
| 释放后原槽可重用，对象地址保持到释放 | 槽位占用集合在 free 时移除；存活期间地址永不迁移 |
| 整段对象全部退出才允许还页 | 仅当段内无存活对象时生成 `return segment` 事件 |
| 还页后形成可供其他档重新占用的连续空洞 | `inspect_free_space` 合并最大自由区间；新段可放入任意够大的洞 |
| 系统按页号从尾端扩展，尾部整段空闲可收缩 | 新段默认放在当前尾页；还页后尾页回退到最高存活段末端 |
| 峰值 = 执行期间达到过的最高尾页编号 | `Schedule.peak_pages`（最高尾页号；`peak_page_index` 为最高零基页号） |
| 多条轨迹共用同一尺寸表，不能换档 | `optimize_size_table` 对候选档的 1..4 元子集逐一穷举，所有轨迹用同一元组 |
| 同峰按累计槽内浪费择优 | 目标元组 `(peak_pages, cumulative_slot_waste)` 字典序最小 |
| 每轨迹至多 12 次分配 | `validate_trace` 强制 `MAX_ALLOCS_PER_TRACE = 12` |

### “总空闲页数相同、能否放下下一段却不同”的核对

一段只能落在**一个连续空洞**里，不能拼接多个洞。`InventorySnapshot` 同时提供
`total_free_pages`（所有自由页之和）与 `can_fit(run_pages)`（是否存在单个够长的
洞）。`tests/test_inventory.py` 构造了两个自由页总数相同（均为 3 页）的时刻：

- 分散布局：自由洞 `[0,1) [2,3) [4,5) [5,6)`，最大洞 1 页，放不下 2 页段；
- 紧凑布局：自由洞 `[3,6)`，3 页连续，放得下 2 页段。

端到端轨迹 `TRACE_FRAGMENT` 进一步在真实规划中复现：两个 1 页洞共 2 个自由页，
但第二个 2 页段无法放入，必须申请新页，峰值因此被抬高。

## 公开 API

```python
from slab_alloc import (
    SizeClass,          # SizeClass(slot_size, run_pages)
    Allocation, Free, alloc, free,   # 轨迹事件
    Segment, Schedule,              # 结果数据结构
    simulate,                       # 单轨迹 + 固定尺寸表 -> 最优 Schedule
    optimize_size_table,            # 多轨迹 -> 同一尺寸表 OptimizationResult
    OptimizationResult,
    FreeSpaceInventory, InventorySnapshot, inspect_free_space,
    InfeasibleTrace,
)
from slab_alloc.engine import replay_and_verify   # 独立规则回放校验器
```

- `simulate(trace, classes, page_size=4096) -> Schedule`
  - `Schedule.addresses`：`object_id -> 字节地址`；
  - `Schedule.segment_by_alloc`：`object_id -> (segment_id, slot_index)`；
  - `Schedule.segments`：所有被创建过的段（含几何、所属档）；
  - `Schedule.creations / returns`：`(event_index, segment_id)` 的建段/还页时刻；
  - `Schedule.peak_pages / peak_page_index`：峰值尾页号与最高零基页号；
  - `Schedule.cumulative_slot_waste`：每次分配的 `槽宽-对象大小` 之和（同峰择优量）；
  - `Schedule.size_waste_time_integral`：诊断量，每个事件后存活浪费之和（不参与优化）；
  - `Schedule.actions`：人类可读的逐事件日志。
- `optimize_size_table(traces, candidate_classes, page_size=4096, max_classes=4)`
  - `traces` 为 `{名称: 事件列表}`；返回 `OptimizationResult`，含选中尺寸表、最坏峰值、
    总浪费、每条轨迹的 `Schedule`、评估/跳过的表数量与 `format_report()` 文本报告。
- `inspect_free_space(segments, tail_page) -> InventorySnapshot`
  - 字段 `holes`（最大自由区间元组）、`total_free_pages`，方法 `can_fit(n)`、
    `largest_hole()`。
- `replay_and_verify(trace, schedule, classes, page_size)`：独立于搜索过程重新走一遍
  轨迹，断言档资格、对齐、容量、槽不重用、地址稳定、还页时机、空洞内放置、尾页收缩、
  峰值与两类浪费全部一致，违规则抛 `AssertionError`。

## 运行方法

```bash
# 运行全部测试（无需任何第三方依赖，仅标准库）
python3 -m unittest discover -s tests -v

# 运行演示
python3 demo.py
```

要求 Python 3.11+（开发与验证使用 3.11.6）。

## 算法与完备性

`simulate` 是一个**后缀动态规划**。记忆状态只包含结构性量
`(事件序号, 段几何元组, 存活对象->(段,槽), 当前尾页)`，历史峰值/浪费作为边贡献叠加，
因此不同前缀到达的同一物理布局共享子问题。三项安全缩减保证不丢最优解：

1. **几何规范化**：段 id 按起始页重编号，消除创建顺序造成的重复状态；
2. **槽对称剪枝**：同一段内两个空闲且对齐的槽对当前请求完全等价，只枚举最低索引；
3. **支配剪枝**：已有空闲槽可服务时，新建段不会更优；多个档都有空槽时，只有最小槽宽
   可能最优（页成本相同而浪费严格不增），更小档的新段仍会保留（可能同峰少浪费）。

还页采用“排空即还”：保留空段不会降低历史峰值，也不会比还页后留下的空洞提供更多放置
可能，因此立即还页支配延迟还页。

`tests/brute_force.py` 是一份**不带任何剪枝/规范化**的朴素穷举参考实现；
`tests/test_bruteforce.py` 用固定随机种子生成 150 组小轨迹，逐一断言生产规划器的
`(峰值, 浪费)` 与暴力最优解完全一致，并且每份方案都通过独立回放校验。

## 验证范围

合成数据覆盖（页大小在测试中取 64 字节以便手算，默认生产几何为 4096 字节）：

- 正常场景：顺序分配、释放后原槽重用、地址存活期稳定、多档段隔离；
- 边界：空轨迹、12 次分配上限、第 13 次拒绝、页内末槽不满的尾部浪费、对齐超过页大小
  判不可行、对象超过所有槽宽判不可行、重复槽宽/非法对齐/重复分配/悬空释放的入参校验；
- 交错：分配释放穿插、整段排空还页与尾页收缩后低页复用、历史峰值在收缩后仍保留、
  多档各自空洞复用、对齐导致隔槽选用与对齐槽释放后重用；
- 碎片化：同总自由页不同可放置性的静态对照 + 端到端轨迹；
- 优化器：同一表服务全部轨迹、最坏峰值取各轨迹最大、同峰浪费择优、超过四档拒绝、
  不可行表跳过/报错、报告含地址与还页时刻；
- 性能：40 组随机 12 分配/4 档轨迹（4096 字节页）单轨迹规划最坏约 0.07 秒；
  优化器对 4 候选档（15 个非空子集）毫秒级完成。

## 已知边界

- 规模前提是题面给定的“不超过四档、每轨迹至多 12 次分配”；搜索复杂度随同时存活段数
  与空洞数组合增长，超出该前提不做性能承诺。
- 尺寸表候选由调用方给定；优化器在候选集合内穷举，不自行发明新的槽宽或 run 长度。
- 页大小须为 2 的幂；对齐量须为 2 的幂且不超过页大小，否则按不可行/非法入参处理。
