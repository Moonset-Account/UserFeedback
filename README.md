# 采样槽布置与回放模块（sampling-slot placement & replay）

纯 Python 3.11 标准库实现，无第三方依赖。问题：在频繁迁移的线程上统计指定
**物理**数据区域的读写；每核只有少量硬件观察槽，槽只能覆盖**自然对齐的二次幂
虚拟地址区间**且区分读/写类型；每次上下文切换（或映射变更边界）可重编部分槽，
重编次数受预算约束。要求目标访问全覆盖，然后字典序最小化：

1. 无关中断数（命中槽但物理地址不在目标区间的访问；硬件仍产生中断，软件可过滤）；
2. 槽重编次数（受 `reprogram_budget` 约束）。

## 建模约定

| 概念 | 约定 |
| --- | --- |
| 槽匹配 | 比较**虚拟地址**与单一访问类型 `R`/`W`；`SlotConfig(base, size, kind)`，`size` 为二次幂且 `base % size == 0` |
| 目标区间 | `TargetRegion` 按**物理地址**给出；样本经所在 epoch 的映射表翻译后判定是否目标 |
| 别名 | 同一物理字节经不同虚拟别名访问时，需要不同槽配置才能分别覆盖 |
| 中断去重 | 一次访问被多个槽命中，只计 **1** 次中断（见 `evaluate_layout` / `SampleAttribution`） |
| epoch | 调度段边界与映射段边界的并集切出的最大区间，区间内 `(tid, core)` 与映射表均不变 |
| 上下文切换 | 相邻 epoch 的 `(tid, core)` 不同即为切换（含同线程跨核迁移）；仅映射变化不算切换 |
| 重编 | 同一核相邻两个**活动** epoch 间，新布局相对旧布局新增的槽配置数 `|L_new \\ L_prev|`；相同配置持久化，0 次写入 |
| 首次植入 | 每核第一个活动 epoch 的槽写入单独计为 `initial_writes`，**不计入**重编预算 |
| 空闲核 | 无样本运行的 epoch 继承最近一次布局，不产生写入，也不可能触发中断 |
| 显式清槽 | 永不改善任何目标，故求解器不会输出“主动清空”动作 |

求解器为精确算法（非启发式）：

- 候选槽只保留“至少覆盖一个目标样本”的对齐二次幂槽（其他槽只会增加无关中断）；
- 每核按活动 epoch 做动态规划，状态含布局、累计无关中断、累计重编；
- 两层无损剪枝：epoch 内子集支配（中断不增的严格超集剔除）+ 跨布局 Pareto 剪枝；
- 各核独立求出 Pareto 前沿后做全局组合，套用重编预算并按字典序取确定性最优；
- 超过安全上限（防止枚举爆炸）或无可行全覆盖布局时抛 `InfeasibleError`。

## 公开 API

```python
from sampling import (
    # 输入模型
    Mapping, ScheduleSegment, TargetRegion, AccessSample, SlotConfig,
    READ, WRITE, AccessKind,
    # 求解与结果
    solve, SolveResult, CorePlan, Epoch, SampleAttribution,
    # 低层组件（可单独测试/复用）
    build_epochs, resolve_samples, count_context_switches,
    candidate_slots, enumerate_layouts, evaluate_layout,
    InfeasibleError,
)
```

### `solve(...) -> SolveResult`

```python
solve(
    schedule,            # Sequence[ScheduleSegment]，时间连续不重叠
    mappings,            # Sequence[Mapping]，逐段生效的 VA->PA 映射
    targets,             # Sequence[TargetRegion]，物理目标区间
    samples,             # Sequence[AccessSample]，稀疏访问样本
    slots_per_core,      # 每核观察槽数量（正整数）
    reprogram_budget=None,   # 重编总预算；None 表示不限
    max_slot_log2=14,        # 槽最大尺寸 = 1 << max_slot_log2
)
```

`SolveResult` 字段：`epochs`、`core_plans`（每核逐 epoch 布局 `layouts`、
`initial_writes`、`reprograms`、中断计数）、`attributions`（每个样本的物理地址、
是否目标、命中槽、是否中断）、`irrelevant_interrupt_count`、`reprograms`、
`initial_writes`、`total_slot_writes`、`interrupt_count`、`context_switches`、
`target_sample_count` / `covered_target_sample_count`。

输入校验：调度/映射段必须连续且时间跨度一致；同一映射段内虚拟区间不得重叠；
样本时间必须落在时间线内且 `tid` 与当时调度一致；未映射地址翻译抛 `KeyError`；
非法对齐/非二次幂槽在构造时即抛 `ValueError`。

## 运行方法

```bash
# 全部单元测试（题目指定方式）
python3 -m unittest discover -s tests -v

# 手算短轨迹演示，打印逐核布局与样本归属及最优值
python3 demo_hand_trace.py
```

## 验证范围

全部基于本地合成数据，无联网、无外部依赖。共 25 个测试用例：

- `tests/test_hand_trace.py`（8 个）：**别名映射 + 跨核迁移共存**的 3-epoch 短轨迹，
  含可手工证明的最优值（无关中断 1、重编 2、首次植入 4、总写入 6、中断 8、
  上下文切换 2、7/7 覆盖）；别名同物理字节需不同槽；被迫的粗槽无关中断归属；
  预算 2 可行 / 预算 1 不可行；单槽无法同时覆盖 R/W；放宽到 3 个 size-1 槽后
  无关中断降为 0（证明无关中断来自槽位压力）；仅允许 size-1 且 2 槽时不可行；
  逐核逐 epoch 布局输出。
- `tests/test_slot_rules.py`（6 个）：二次幂与自然对齐校验、类型与区间匹配、
  多槽命中单次访问只产生一次中断（直接回放验证）、软件可过滤的无关中断、
  候选槽只围绕目标样本、`evaluate_layout` 计数。
- `tests/test_epochs_and_reprogram.py`（10 个）：调度/映射双边界切 epoch、
  同线程迁移算切换、段间隙/重叠/跨度不一致/VA 重叠校验、错误 tid 与未映射地址、
  持久化槽 0 重编、别名迁移 1 重编且预算 0 不可行、部分重编保留不动槽、
  空闲核继承布局无写入、空样本轨迹。
- `tests/test_bruteforce_crosscheck.py`（1 个，内含 12 条种子轨迹）：与 DP 完全
  独立的全路径暴力枚举器，在随机合成的交错小轨迹（2 核、3 epoch、别名窗口、
  混合 R/W、目标/非目标样本）上逐项核对四个目标值，并覆盖有/无重编预算及
  双方一致判定不可行的情形。另在仓库外用不同随机种子追加核对 40 条轨迹
  （27 条可行全部一致、13 条不可行判定一致）；手算轨迹本身也经暴力枚举独立
  复核，输出 `(irr=1, reprog=2, init=4, intr=8)`，预算 1/0 均无解。

### 手算最优值的证明要点（短轨迹 epoch 1，核 1，仅 2 槽）

两个目标读 `VA 0x1008`（映射到 PA 0x4008）与 `VA 0x1808`（PA 0x6008）分处
0x1800 映射边界两侧。任何同时包含二者的自然对齐二次幂块至少是基址 0x1000 的
0x1000 字节块，它必然覆盖非目标读 `VA 0x1908`（PA 0x6108），因此至少 1 次
无关中断；写目标 `VA 0x1020` 类型为 W，必须占用第二个槽。核 0 在 epoch 2 的
映射把目标页别名移到 VA 0x2000，旧的两个槽配置无一可复用，故恰好 2 次重编。

## 限制

- 精确枚举的规模受 `layout_cap` / `option_cap` / `combine_cap` 保护，面向题目
  要求的短轨迹与少量槽；超大轨迹会明确抛 `InfeasibleError` 而不是静默给出近似解。
- 时间为离散整数、半开区间；样本按时间戳唯一归入一个 epoch（同时刻样本按
  `(time, tid)` 稳定排序，归属规则不依赖排序）。
