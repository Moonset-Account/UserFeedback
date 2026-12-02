# memory_reclaim — 内存紧张时的容器组回收方案选择器

节点内存紧张时，编排器从**可中止容器组**中选出一组能实际腾出足够物理页、
且业务损失最小的终止方案。纯 Python 3.11 标准库实现，无第三方依赖。

## 题面规则与实现对应

| 题面规则 | 实现位置 / 行为 |
| --- | --- |
| 容器组树，叶子上驻留进程与页映射 | `memory_reclaim/model.py`：`Node` / `Process` / `PageMapping` |
| 可中止节点带业务损失，整组终止覆盖所有子孙 | 选中节点的子树叶掩码取或，得到全部被杀叶子 |
| 父级可声明至少保留多少个活跃叶 | `Node.min_active_leaves`；枚举时逐约束过滤非法子集 |
| 已锁页本次回收始终驻留 | 任一进程对某页有 `locked=True` 映射，该页永不进入可释放集合 |
| 一页的全部持有者都被终止才算释放 | 页按“持有叶掩码”分组，`holder_mask & ~killed == 0` 才释放 |
| 两个进程映射同页不能计两次 | 以页号聚合持有者集合，物理页天然只计一次 |
| 至多 18 个可选节点 | 超过 18 抛 `InvalidTreeError`；枚举空间 ≤ 2¹⁸ = 262144 |
| 满足目标且业务损失最小 | 全子集枚举，损失升序 |
| 同损失优先多留活跃叶 | 比较键第二段为活跃叶数降序 |
| 仍并列按节点号定序 | 选中节点号升序序列的字典序（位掩码首差分位判定） |
| 返回实际释放的物理页与各级剩余叶数 | `PlanResult.freed_page_ids`、`remaining_leaves_by_node`、`remaining_leaves_by_level` |
| 映射带并发世代号，执行前共享页转给别的组要重算 | `ReclaimPlanner.confirm()`，见下 |

## 公开 API

### 数据模型（`memory_reclaim.model`）

- `PageMapping(page_id, generation=0, locked=False)`：单条页映射，世代号非负整数。
- `Process(pid, mappings)`：叶子上的进程。
- `Node(node_id, *, children=(), processes=(), abort_cost=None, min_active_leaves=0)`
  - 无 `children` 即为叶子；只有叶子允许驻留进程。
  - `abort_cost=None` 表示不可中止；否则为非负业务损失。
  - `min_active_leaves` 声明回收后子树内至少保留的活跃叶数。
- `build_tree(spec)`：从嵌套字典规格构建并校验整棵树。

### 规划器（`memory_reclaim.planner`）

- `ReclaimPlanner(root, *, external_holders=None)`
  - `external_holders`：已转给别的组、由树外实体持有的页（`{page_id: 描述}`），
    这些页本次回收不可能释放。
- `ReclaimPlanner.from_spec(tree_spec, *, external_holders=None)`：规格构造便捷方法。
- `plan(target_pages) -> PlanResult`：枚举全部可选组合，返回最优方案；
  无可行组合时抛 `InfeasibleTargetError`（带 `max_freeable` 字段）。
- `evaluate(selected_node_ids, target_pages=0) -> PlanResult`：评估外部指定的组合，
  违反保留约束时抛 `ReclaimError`。
- `confirm(latest_tree_spec, *, target_pages, observed_generation,
  latest_external_holders=None) -> ConfirmResult`：执行前确认。
  - 观察世代早于快照世代 → `ConfirmedGenerationError`（拒绝使用过期数据）。
  - 世代未推进、页集合与树外持有者均未变、原方案仍满足约束 →
    `ConfirmOutcome.CONFIRMED`。
  - 否则用最新快照重算：成功为 `RECALCULATED`，重算后仍不可达为
    `INFEASIBLE_AFTER_RECALCULATION`（结果带 `max_freeable_after_recalc`）。
  - 两次快照的树结构（节点/叶子/可选集合/损失）必须一致，否则 `InvalidTreeError`。

### 结果对象

`PlanResult` 字段：

- `selected_node_ids`：选中的可中止节点号（升序元组）
- `business_loss`：业务损失之和
- `freed_page_ids` / `freed_count`：**实际**释放的物理页（锁页、树外持有页已排除）
- `active_leaf_count` / `total_leaves`：回收后活跃叶 / 总叶数
- `remaining_leaves_by_node`：每个节点子树内剩余活跃叶数
- `remaining_leaves_by_level`：按树深度（根为 0）汇总的剩余活跃叶数
- `snapshot_generation`：快照中所有映射世代号的最大值
- `meets_target`：`freed_count >= target_pages`

### 异常（`memory_reclaim.errors`）

`ReclaimError`（基类）、`InvalidTreeError`、`InfeasibleTargetError`、
`ConfirmedGenerationError`。

## 规格示例

```python
spec = {
    "node_id": 1,
    "min_active_leaves": 1,
    "children": [
        {
            "node_id": 2, "abort_cost": 10,
            "children": [
                {"node_id": 3, "abort_cost": 3, "processes": [
                    {"pid": "p3", "mappings": [
                        {"page_id": "A", "generation": 1},
                        {"page_id": "S", "generation": 1},
                    ]}]},
                {"node_id": 4, "abort_cost": 4, "processes": [
                    {"pid": "p4", "mappings": [
                        {"page_id": "B", "generation": 1, "locked": True}
                    ]}]},
            ],
        },
        {"node_id": 5, "children": [
            {"node_id": 6, "abort_cost": 6, "processes": [
                {"pid": "p6", "mappings": [
                    {"page_id": "C", "generation": 1},
                    {"page_id": "S", "generation": 1},
                ]}]}]},
    ],
}
planner = ReclaimPlanner.from_spec(spec)
plan = planner.plan(2)
# 选中 (3, 6)，释放 ['A', 'C', 'S']：锁页 B 驻留；共享页 S 须两个持有者都终止。
```

## 运行方法

```bash
# 单元测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 独立朴素实现随机对拍 + 18 节点性能测量
python3 verification/cross_check.py

# 端到端冒烟演示（隔离模式，不加载工作目录外模块）
python3 -I verification/smoke_demo.py
```

## 验证范围与实测证据

全部验证使用本地合成数据，不联网、不安装依赖。

### 单元测试（31 个，全部通过）

`tests/test_planner.py`（22 个）：

- 正常场景：单叶达标、多叶选最便宜组合、组节点整组终止、组节点更便宜时胜出
- 共享页：多持有者全部终止才释放；同叶多进程映射同页只计一次
- 锁页：全部持有者被杀也不释放，并体现在 `max_freeable` 上
- 树外持有者（页转给别的组）：该页不可释放
- 活跃叶约束：子树约束、根约束、可中止节点违反自身约束被跳过、目标为 0 的空方案
- 并列定序：同损失多留活跃叶 → 同损失同叶数按节点号 → 多节点组合字典序
- 规模：18 个可选节点全枚举正确；第 19 个可选节点被拒绝
- `evaluate()` 显式评估、约束违规与未知节点拒绝
- 非法输入：负世代号、非叶子驻留进程、保留约束超叶数、负目标、重复节点号

`tests/test_concurrency.py`（9 个）：

- 快照世代取映射世代最大值
- 状态未变直接确认（`CONFIRMED`）
- 共享页转给别的组后原方案不再达标 → 重算且不可行
- 重算后找到新可行方案（`RECALCULATED`，新组合覆盖新持有者）
- 世代推进但页未变仍走重算路径（“重算后才能确认”）
- 观察世代早于快照 → `ConfirmedGenerationError`
- 世代推进中树内新增持有者（含未被原方案覆盖的叶子）的交错情况
- 未规划先确认报错；快照间树结构变化被拒绝

### 独立交叉验证（`verification/cross_check.py`）

- 400 组随机合成树（2~3 层、3~8 叶、随机共享页/锁页/树外页/保留约束/损失），
  与一份**不共享任何内部代码**的朴素枚举参考实现（`itertools` + 集合运算）
  对拍选中节点、释放页集合、损失、活跃叶，实测 **0 组不一致**；
  不可行场景同时核对 `max_freeable` 一致。
- 18 可选节点全枚举（262144 个子集）实测约 **0.42s**；
  不可行目标强制扫完全部子集约 **0.40s**。

## 设计要点

- 叶子、可选节点、页持有者均用位掩码表示；杀叶掩码与累计损失用
  低比特递推（`subset` 由去掉最低位的子集转移），避免重复求或与求和。
- 物理页按持有叶掩码分组：同组页在任意选择下释放状态完全一致，
  枚举内层只需按组做一次位运算。
- 并列定序不用构造元组比较：两个选中集合的首个差分置位位上，包含该位的
  方案节点号序列字典序更小，O(1) 完成。
- 安全边界：本模块只实现题面规定的防御性判断（结构校验、世代乱序拒绝、
  锁页/树外页保护、保留约束），不包含任何利用或攻击载荷。
