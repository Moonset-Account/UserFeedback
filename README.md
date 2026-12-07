# 装订过程复核模块

根据逐页可见的孔组、破损遮挡与已知页序先后，复核“先打齐一叠纸、再统一打孔”
的装订过程，求可行的最终页序与工序记录，列出在全部解释中必然同批打过孔的页对，
并在存在歧义时给出同一页对的两份带页序工序重放。

纯 Python 3.11 标准库实现，无第三方依赖，全部测试仅使用本地合成数据。

## 领域模型

- **工序（Operation）**：一次统一打孔，含独有孔标 `mark`、当时叠放连续页段的
  规模 `stack_size`（或显式页集合 `pages`，二选一且全实例统一）、允许的新页
  插入端 `side`（`left` / `right` / `either`）。
- **入批**：一叠纸先打齐；之后加入的纸只能整批出现在当时叠放范围的左端或右端。
  因此各工序的打孔页段在最终页序中是逐层向外扩张的**嵌套连续区间**。
- **未叠放页**：始终不进入任何打孔页段的页，只能位于最终页序的最外端
  （最左前缀和/或最右后缀）。
- **观测（observations）**：逐页逐孔标给出
  - `present`：完整页且可见该孔标 → 打孔时该页必须在段内；
  - `absent`：完整页且未见该孔标 → 打孔时该页必须在段外；
  - `unknown`：破损遮挡，该孔标不作约束。
- **页序先后（precedence）**：(a, b) 表示最终页序中 a 必须在 b 之前。
- 问题规模至多 12 页。

### 两种“同批”口径

- `necessary_same_entry_batch`：在**全部**可行解释中，两页都在同一次插入中
  进入叠放段（同一入批工序）。
- `necessary_co_punched`：在**全部**可行解释中，两页至少在某一道工序里同时
  位于打孔页段（先进入的页等待后进入的页，后续工序一起被打孔）。
- `ambiguous_pairs`：仅在部分解释中同批/同段的页对；每个这样的页对都附
  两份对照重放（同段 vs 不同段），供鉴定员核对。

## 公开 API

```python
from binding_review import (
    Case, Operation, InsertSide, MarkStatus, solve,
)

case = Case(
    pages=("p1", "p2", "p3", "p4"),
    operations=(
        Operation(mark="M1", side=InsertSide.RIGHT, stack_size=2),
        Operation(mark="M2", side=InsertSide.RIGHT, stack_size=4),
    ),
    observations={
        "p1": {"M1": MarkStatus.PRESENT, "M2": MarkStatus.PRESENT},
        # ...
    },
    precedence=(("p1", "p2"),),
)
result = solve(case)

result.feasible                       # 是否存在可行解释
result.interpretations                # 全部可行解释（受枚举上限约束）
result.necessary_same_entry_batch     # 必然同入批页对
result.necessary_co_punched           # 必然共同打孔页对
result.ambiguous_pairs                # 歧义页对
result.pair_replays                   # 歧义页对 -> (正向重放, 对照重放)
result.entry_exhaustive               # 入批分配是否枚举穷尽
result.order_exhaustive               # 页序解释是否枚举穷尽
```

每个 `Interpretation` 含：

- `final_order`：最终页序；
- `entry_step`：每页的入批工序序号（未叠放页为 `None`）；
- `entry_side`：每页入批时的实际端（初始批/未叠放页为 `None`）；
- `segments`：各工序打孔页段的页集合；
- `replay`：`Replay`，含逐工序 `StepReplay`（端、新批、当时段、累计左/右链），
  `replay.render_text()` 输出可直接核对的文本。

显式页集合模式把 `stack_size=` 换成 `pages=frozenset({...})`，要求各工序页集合
逐层嵌套。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

无网络、无第三方依赖、不接触真实账户或外部系统。

## 求解流程

1. **入批分配枚举**：确定每页在哪一道工序首次进入打孔页段（或永不进入）。
   - 受孔标观测（present/absent）、段规模单调嵌套约束剪枝；
   - 显式页集合模式下分配由工序页集合唯一确定，只做一致性校验。
2. **最终页序枚举**：对每个入批分配，枚举未叠放页的外端分布、各批次的
   左/右端选择与批内拓扑序（满足 precedence），并重建逐工序重放。
3. **关系汇总**：在全部可行解释上取交集得“必然”页对，取并集减交集得歧义页对，
   为每个歧义页对选取一份同段解释与一份不同段解释组成对照重放。

解释以“最终页序 + 工序记录”联合去重：不同入批分配即使产生同一最终页序，
也作为不同解释保留，避免必然性分析遗漏工序级歧义。

## 枚举上限与诚实标记

`solve(case, entry_limit=100000, order_limit=100000)` 在入批分配数或页序数
触顶时停止，并通过 `entry_exhaustive` / `order_exhaustive` 如实标记；
非穷尽时，“必然”结论仅对已枚举的解释集合负责。

## 验证范围（tests/test_binding_review.py，41 个测试）

正常场景

- 确定性右端扩张、嵌套连续区间与逐工序重放记录；
- 左端约束、precedence 唯一化页序；
- 显式页集合模式（含非嵌套拒绝、观测矛盾拒绝、混合模式拒绝）；
- 左右两端交替扩张的交错场景与累计左/右链。

边界

- 单页单工序、单页不可行；
- 12 页上限：4 页叠放 + 8 页未叠放的强约束穷尽实例、12 页确定性唯一解、
  6 页规模逐页增长的入批穷尽/页序触顶；
- 规模持平工序（空批次，`side_used=None`）；
- 未叠放页的外端位置。

歧义与重放

- 4 页全未知、规模 2→3：12 个入批分配、96 个解释、6 对全部歧义且各有
  两份对照重放；
- 跨批次 precedence 强制插入端、与允许端冲突时判不可行；
- 端到端重放文本与累计链重建校验。

反例与输入校验

- 规模超页数、规模非单调、present/absent 观测矛盾、precedence 环、
  重复页/重复孔标、非法状态字符串、非法 `stack_size`、未知页/孔标引用。

## 安全说明

本模块只实现题面规定的防御性复核判断（观测一致性、嵌套区间、端规则、
先后约束与必然性/歧义分析），不包含、也不会生成或执行任何利用、入侵、
攻击或规避载荷；全部输入为本地合成数据。
