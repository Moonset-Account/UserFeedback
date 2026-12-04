# 小规模发布计划器

为“先给少数副本装过渡版本、再逐步换正式版”的滚动发布生成**最短安全计划**。
纯 Python 3.11 标准库实现，无第三方依赖。

## 解决的问题

输入：

1. 每个副本的**有方向版本切换边**（升级边与回退边都必须显式声明，计划器
   不会自行假定某条边可逆）；
2. **有方向的版本通信矩阵**：`can_talk(a, b)` 表示版本 `a` 的副本能否向
   版本 `b` 的副本发起通信；
3. 客户端完成一次读写所需的**可互通副本组**条件（最小组规模、必含副本）。

约束：

- 一次切换 = 副本**离线** → 沿一条有向边换版本 → 上线；
- 切换前的稳定状态、**离线期间**的在线副本、切换后的稳定状态都必须存在
  满足读写条件的可互通副本组；
- 每个稳定步骤都必须能在 `max_rollback_steps` 步内沿声明过的有向边
  **退回应急版本组合**，回退路径同样经过离线切换且逐边满足离线 quorum。

输出：到目标版本组合的最短安全计划，以及每一步（含离线期间）可用的
可互通副本组和该步骤的最短回退路径。

### 为什么“单次新旧版本检查”不够

可互通组要求组内**每一对副本的两个通信方向都放行**。三个版本两两部分
兼容时（例如 `old→new` 允许但 `new→old` 拒绝），只检查 `old→new` 会
错误地把 old/new 副本判为可同组。实现使用带支点的 Bron–Kerbosch 枚举
极大双向连通团，候选组中所有有序版本对都被逐对检查，见
`release_planner/planner.py` 的 `communicable_groups`。

## 目录结构

```
release_planner/
  __init__.py     公开 API 导出
  model.py        数据模型、输入校验、异常类型、结果 dataclass
  planner.py      连通团枚举、安全边枚举、BFS 规划与回退距离计算
  io.py           字典/JSON 友好的输入构造与结果序列化
tests/
  helpers.py                       合成数据构造与独立计划复核器
  test_quorum.py                   可互通组与读写条件单元测试
  test_planner.py                  最短计划、交错升级、三版本陷阱、必含副本
  test_rollback.py                 回退预算、有向回退边、应急组合、离线 quorum
  test_validation_and_io.py        输入校验与 JSON 往返
  test_randomized_properties.py    120 组随机用例 + 独立朴素 BFS 交叉验证
```

## 公开 API

| 名称 | 说明 |
| --- | --- |
| `ReleaseProblem(replicas, matrix, requirement, target_versions, emergency_versions, max_rollback_steps)` | 完整问题输入（frozen dataclass） |
| `ReplicaSpec(name, initial_version, upgrade_edges)` | 单个副本；`upgrade_edges` 是 `(源版本, 目标版本)` 元组序列 |
| `CompatibilityMatrix(can_talk)` | 有方向通信矩阵，键为 `(版本a, 版本b)`，必须覆盖所有有序版本对 |
| `ReadWriteRequirement(min_group_size=1, required_replicas=frozenset())` | 读写条件 |
| `plan_release(problem) -> PlanResult` | 求最短安全计划；无解抛 `NoSafePlanError` |
| `communicable_groups(state, matrix, requirement, offline=())` | 枚举极大双向连通团（副本下标元组的元组，字典序） |
| `has_quorum(state, matrix, requirement, offline=())` | 当前局面是否满足读写条件 |
| `problem_from_dict(data)` / `result_to_dict(result)` | 纯字典（JSON 友好）构造与序列化 |
| `InvalidProblemError` | 问题结构不合法（缺矩阵条目、未知版本、重复名称等） |
| `NoSafePlanError` | 结构合法但不存在满足全部约束的安全计划 |

`PlanResult` 含 `plan: tuple[PlanStep, ...]`；第 0 步是初始状态
（`switch=None`），其后每步记录切换的副本与版本、离线副本、稳定状态下的
`available_groups`、`rollback_distance` 与完整 `rollback` 回退步骤
（每步同样带离线期间的 `available_groups`）。`to_dict()` 可直接
`json.dumps`。

## 算法

1. 在每个副本声明版本的笛卡尔积上枚举全部稳定状态，用 Bron–Kerbosch
   求极大双向连通团，筛出自身满足读写条件的合法状态；
2. 枚举安全切换边：源/目标状态合法，且被切换副本离线期间仍有合格组；
3. 在**反转图**上从应急组合 BFS，精确得到每个状态沿声明有向边的最短
   回退距离；
4. 在正向安全图上 BFS，只进入“回退距离 ≤ 预算”的状态，首达目标即
   最短安全计划（邻接表按副本下标与版本名排序，输出确定）；
5. 为路径上每个状态附加其最短回退路径并复核离线 quorum。

规模为小规模发布（副本与版本数均为个位数量级），笛卡尔积状态空间可直接
枚举。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

隔离模式（忽略环境变量与用户站点包，处理不可信数据时推荐）：

```bash
python3 -I -m unittest discover -s tests -t . -v
```

## 最小示例

```python
from release_planner import (
    CompatibilityMatrix, ReadWriteRequirement, ReleaseProblem,
    ReplicaSpec, plan_release,
)

matrix = CompatibilityMatrix({
    ("old", "old"): True, ("old", "new"): True,
    ("new", "old"): True, ("new", "new"): True,
})
replicas = [
    ReplicaSpec(f"r{i}", "old", (("old", "new"), ("new", "old")))
    for i in range(3)
]
problem = ReleaseProblem(
    replicas=tuple(replicas),
    matrix=matrix,
    requirement=ReadWriteRequirement(min_group_size=2),
    target_versions=("new", "new", "new"),
    emergency_versions=("old", "old", "old"),
    max_rollback_steps=3,
)
result = plan_release(problem)
print(result.length)                       # 3 次切换
print(result.plan[1].available_groups)     # 稳定状态可用组
print(result.plan[1].rollback_distance)    # 该状态最短回退步数
```

## 验证范围（基于实际执行）

全部 48 个测试通过（`python3 -m unittest discover -s tests -v`），覆盖：

- **正常场景**：全互通矩阵下的滚动升级、直达边优先于两跳链的最短性、
  零步计划、结果 JSON 往返与确定性输出；
- **边界**：quorum 等于副本总数时离线切换必然无解、单副本组、空在线集、
  同版本通信被矩阵拒绝、回退预算 0、应急组合不同于初始组合、目标即
  初始；
- **交错情况**：两类副本（直达 / 必经过渡版本）交错推进，BFS 自动发现
  利用过渡版本双向互通的交错最短路径；
- **三版本两两部分兼容**：`old→new` 单向放行时 old/new 不得同组的正例
  （4 步混合安全模式）、仅过渡链的 6 步路径、以及无可行计划的负例；
- **回退**：预算超限拒绝、未声明回退边拒绝、应急组合任意化、回退路径
  每步离线 quorum、最短回退距离的精确性（直达边 vs 两跳链）；
- **输入校验**：矩阵有序对完整性、非布尔值、重复副本名、未知版本、
  组合长度、必含副本下标越界、负预算等；
- **随机化交叉验证**：固定种子生成 120 组随机问题（36 组可达、84 组
  不可达），用独立编写的朴素 BFS 重新求解，逐例比对可达性与最短长度，
  并通过独立复核器重放每一步切换与回退的边合法性、离线 quorum 和
  可用组内容。

## 安全说明

本项目只实现题面规定的防御性规划判断（通信方向、quorum、回退安全），
不包含任何利用、入侵、攻击或规避载荷；不读取凭据、不访问网络、不安装
依赖，测试数据全部为本地合成。
