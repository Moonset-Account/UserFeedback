# dr_diag — 离线灾备诊断决策模块

灾备例行演练中，启动异常可能由多种互相掩盖的共享组件状态引起。本模块
在**离线**条件下，给定候选故障组合、只读检查在每种组合下的结果、检查
耗时、可并行关系与前置解锁条件，构建一棵使**最坏区分耗时最短**的检查
决策树，并输出每条分支的可重放检查序列、剩余候选与共存歧义标记。

纯 Python 3.11 标准库实现，无第三方依赖，不访问任何真实目标。

## 1. 问题模型

- **故障组合（scenario）**：候选的共享组件故障假设，用字符串 id 表示。
- **检查（`Check`）**：只读检查，含
  - `check_id`：唯一 id；
  - `duration`：非负耗时；同一批并行检查按批内**最大耗时**计费；
  - `requires`：前置检查 id 集合，必须全部完成（由上一步解锁）后才可执行；
  - `parallel_with`：可并行检查 id，构造时自动对称化；同批检查必须两两相容。
- **三值结果（`Result`）**：
  - `OK = "ok"`：正常；
  - `BAD = "bad"`：异常；
  - `UNKNOWN = "unknown"`：依赖服务异常时检查只能返回未知。
    **未知是独立观测，绝不能当成正常结果**：分区时 `unknown` 只与
    `unknown` 同组，不会并入 `ok`。

### 决策准则（minimax）

状态为 `(剩余候选集合, 已完成检查集合)`。每一步枚举所有“已解锁、未执行、
对当前候选有区分力”的检查构成的并行相容团作为候选批次；对每个批次按
结果向量把候选分区，递归求解子状态，取

```
批次成本 = 批内最大耗时 + max(各结果分区子状态的最坏耗时)
```

选择该值最小的批次；并列时取批次 id 元组字典序最小者，保证结果确定、
可重放。状态按 `(候选集合, 已完成集合)` 记忆化。

当剩余多个候选但已无任何检查能区分时，叶子标记为
`status="ambiguous"`，并在 `ambiguous_candidates` 中给出共存歧义组合。

## 2. 公开 API

```python
from dr_diag import (
    Result, Check, Problem, make_problem,   # 数据模型与校验
    plan, DecisionNode,                      # minimax 决策树
    replay, narrow_candidates, list_branches, ReplayError,  # 重放
    build_cheapest_trap, build_interleaved_services,         # 合成示例
)
```

### 构造问题

```python
problem = make_problem(
    scenarios=["healthy", "net_flap", "disk_slow", "dep_down"],
    checks=[Check("quick_log", duration=1), Check("deep_svc", duration=4)],
    results={
        "healthy":  {"quick_log": "ok",  "deep_svc": "ok"},
        "net_flap": {"quick_log": "ok",  "deep_svc": "bad"},
        "disk_slow":{"quick_log": "ok",  "deep_svc": "bad"},
        "dep_down": {"quick_log": "bad", "deep_svc": "unknown"},
    },
)
```

`results` 的值可传 `Result` 枚举或 `"ok" / "bad" / "unknown"` 字符串。
构造时校验：非空候选与检查、id 唯一、耗时非负、前置/并行引用存在、
禁止自依赖、前置依赖无环、结果表覆盖全部 `(组合, 检查)`。

### 规划与检查决策树

```python
root = plan(problem)
root.status                 # "decision" | "identified" | "ambiguous"
root.step.batch             # 本批次检查 id 元组
root.step.duration          # 批内最大耗时
root.step.is_parallel       # 是否并行批次
root.children               # 结果向量(BranchKey) -> 子 DecisionNode
root.worst_remaining_cost   # 该状态起的最优最坏耗时
root.to_dict()              # 可 json.dumps 的普通字典
```

### 重放、候选缩小与分支枚举

```python
# 按已观测结果重放（默认要求走到叶子；allow_partial=True 可停在内部节点）
leaf = replay(root, {"deep_svc": "unknown"})

# 不依赖决策树的纯数据候选缩小：未知按字面值匹配，不会被当成正常
narrow_candidates(problem, {"deep_svc": "unknown"})  # -> ("dep_down",)

# 枚举所有根到叶分支：可重放观测、叶子状态、剩余候选、累计耗时
for branch in list_branches(root):
    branch.observations        # Tuple[Observation, ...]
    branch.status              # identified / ambiguous
    branch.remaining_candidates
    branch.cumulative_cost
    branch.to_dict()
```

## 3. 运行方法

```bash
# 运行全部单元测试（题目指定方式）
python3 -m unittest discover -s tests -v

# 查看三个内置合成问题的决策树与分支
python3 -m dr_diag.demo
```

## 4. 内置合成示例与关键现象

### 4.1 最便宜检查反增最坏耗时（`build_cheapest_trap`）

| 组合 | quick_log(耗时1) | deep_svc(耗时4) |
|---|---|---|
| healthy | ok | ok |
| net_flap | ok | bad |
| disk_slow | ok | bad |
| dep_down | bad | **unknown** |

- 贪心先做最便宜的 `quick_log`：`bad` 立即识别 `dep_down`，但 `ok` 分支
  仍须做 `deep_svc`，最坏路径 **1 + 4 = 5**；
- 直接做 `deep_svc` 一次分出 ok / bad / unknown 三组，最坏仅 **4**。
- 规划器实测选择 `deep_svc` 开局（`worst_remaining_cost=4`），验证
  “单独最便宜的检查让最坏耗时反而增加”。
- `net_flap` 与 `disk_slow` 在所有检查上签名相同，bad 分支叶子标记
  共存歧义；`dep_down` 的 `unknown` 独立成支并被唯一识别。

### 4.2 并行 / 前置解锁 / 未知交错（`build_interleaved_services`）

- 根批次为并行相容团 `(net_probe, port_scan)`，按 `max(4, 3)=4` 计费；
  独立暴力参考实现确认三个单检查开局的最坏耗时都严格更差。
- `deep_trace` 带 `requires={"net_probe"}`，只在 `net_probe` 完成后的
  `(bad, ok)` 分区出现，用于区分 `net_bad` / `net_bad_twin`。
- `(ok, ok)` 分区后执行昂贵的 `cache_ping(6)`：`unknown` 识别
  `cache_bad`，`ok` 落入 `healthy / quiet_twin / quiet_twin2` 共存歧义。
- 整棵树的观测覆盖 ok / bad / unknown 三值，未知始终独立分区。

### 4.3 解锁后仍共存歧义（`build_locked_ambiguity`）

`net_probe=bad` 解锁 `deep_trace`，但 `net_bad` 与 `net_bad_twin` 在
解锁后的检查上仍返回相同的 `unknown`，最终叶子标记 `ambiguous`，
最坏耗时 9（3 + 6）。

## 5. 验证范围（基于实际执行与断言）

测试位于 `tests/`，共 **60 个用例**，`python3 -m unittest discover -s tests -v`
全绿（亦在 `python3 -I` 隔离模式下复跑通过）：

- `test_model_validation.py`（16）：三值枚举转换、空/重复 id、负耗时、
  缺失/多余结果、自依赖、依赖环、并行引用不存在、并行关系对称化等；
- `test_planner_minimax.py`：三个内置示例的最优批次、最坏耗时、未知独立
  分支、歧义叶子、前置解锁顺序、并行不相容检查从不同批；并用一份**独立
  编写的暴力 minimax 参考实现**（枚举全部子集与相容批次）交叉对齐；
- `test_replay_branches.py`：全分支枚举、分支候选互不相交且覆盖全部组合、
  全量/部分重放、缺观测与不可能向量抛 `ReplayError`、未知不匹配正常、
  JSON 序列化往返；
- `test_invariants_determinism.py`：候选分区恒等划分父集、路径无重复检查、
  并行批次满足声明关系、`worst = 批次耗时 + max(子最坏)` 递归恒等式、
  重复规划结果完全一致、与场景输入顺序无关；
- `test_randomized_property.py`：40 组随机合成问题（随机耗时、随机 DAG
  前置、随机并行边、随机三值结果）逐一与暴力参考实现对齐最坏耗时，
  并校验分支覆盖与歧义叶子性质。

### 已知边界与复杂度

- 规划器对状态 `(候选集合, 已完成集合)` 记忆化；每步枚举可用检查的全部
  并行相容团，最坏为检查数的指数级，适合演练规模（数个到十几个检查、
  个位数到十余候选）的离线一次性计算，不面向大规模在线场景。
- 零耗时检查允许；此时最优最坏耗时可能为 0。
- 歧义判定基于“当前状态下是否还有有区分力的可达检查”，因此未解锁检查
  不会被误当作可用于当前路径的区分手段。
- 模块只实现题面规定的防御性诊断判断：仅消费给定的只读检查结果做分区
  与决策，不生成、不执行任何利用或攻击载荷，也不发起任何网络访问。
