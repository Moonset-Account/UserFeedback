# 有状态服务换版发布规划器

小规模、离散时间（按“拍”）的容器换版排程工具。输入旧/新版可运行节点、
每节点槽位、每个数据卷的只读预热耗时与转写入耗时，以及最低可服务副本数，
求把全部副本迁到新版所需的**最少拍数**，并给出每拍的节点占用、卷挂载与
可服务清单；无解时指出最早一拍上第一个无法满足的容量或可服务性约束。

仅使用本地合成数据，离线运行，不访问任何真实账户、设备或外部系统。

## 目录结构

```
rollout_planner/
  __init__.py      # 公开 API 导出
  planner.py       # 状态机、分支限界 DFS 规划器、重放与独立校验
tests/
  factories.py     # 合成场景构造与断言辅助
  test_rollout.py  # 31 个 unittest 用例（含独立 BFS 最优性参照）
```

## 模型与状态机

每个卷/副本在换版过程中经历五个状态：

| 状态 | 含义 | 挂载 | 占槽 | 可服务 |
|------|------|------|------|--------|
| `legacy` | 旧副本在旧节点读写服务 | 旧节点 `rw` | 是 | 是 |
| `warm` | 新副本在某节点只读预热 | 新节点 `ro` + 旧节点 `rw` 并存 | 是（新槽） | 是（旧副本仍在） |
| `wait` | 预热完成，等待旧副本退出 | 同上，`ro` 保留 | 是（槽不释放） | 是 |
| `switch` | 旧副本退出，新副本独占转写入 | 新节点 `switching` | 是 | 否 |
| `serve` | 新版副本读写服务 | 新节点 `rw` | 是 | 是 |

约束：

- **RW 独占**：同一卷任一时刻至多一个 `rw` 挂载。旧 `rw` 在切换拍释放，
  新 `rw` 在同拍接管；预热的只读 `ro` 可与旧 `rw` 并存。
- **槽位**：每节点占用数不超过 `slots`。预热槽在 `warm` 与整个 `wait`
  等待期间持续占用，不提前释放。
- **可服务性**：每拍动作落地后，可服务副本数不得低于 `min_servable`。
- **先预热后切换**：必须完成只读预热才能转写入；`preheat=0` 的卷允许
  同拍启动并即时切换（先在目标节点借槽、旧副本退出后还槽）。
- **零耗时**：`preheat=0` 启动当拍即 `wait`；`switch=0` 切换当拍即
  `serve`，不产生跨拍的不可服务窗口。

拍的口径：每拍入口先对在途的 `warm`/`switch` 倒计时一拍，再决策并落地
本拍动作；新启动的阶段从下一拍开始倒计时。动作拍从 1 起编号，tick 0
为发布前初始状态。

## 公开 API

### `plan_rollout(nodes, volumes, min_servable) -> dict`

节点定义：

```python
{"id": str, "slots": int, "runs_old": bool, "runs_new": bool}
```

卷定义：

```python
{"id": str, "old_node": str | None, "preheat": int, "switch": int}
```

可行时返回：

```python
{
  "feasible": True,
  "makespan": int,          # 最少拍数
  "timeline": [每拍快照],    # tick/node_slots/mounts/servable[/action]
  "actions": [每拍动作],     # {"starts": {卷: 节点}, "cuts": [卷...]}
  "min_servable": int,
}
```

无解时返回：

```python
{
  "feasible": False,
  "makespan": None,
  "timeline": [],
  "actions": [],
  "min_servable": int,
  "diagnosis": {
    "tick": int,            # 最早失败的动作拍（静态预检为 0）
    "kind": "slots" | "min_servable",
    "node_id": str | None,
    "detail": str,
    "action": dict | None,
  },
}
```

### 其它公开函数

- `simulate(nodes, volumes, plan_actions)`：按给定逐拍动作独立重放，
  返回时间线；对非法顺序（未预热即切换、槽位超配等）抛 `ValueError`。
- `validate_plan(nodes, volumes, min_servable, timeline)`：对时间线做
  独立不变量校验（RW 独占、槽位上限、可服务数、终态全 `serve`），
  返回违例说明列表，空列表表示通过。
- 常量：`MountMode`（`rw`/`ro`/`switching`）、`VolumeState`
  （`legacy`/`warm`/`wait`/`switch`/`serve`）。

## 求解方法

分支限界 DFS + 记忆化：

- 每拍枚举 `wait` 卷的切换子集与 `legacy` 卷的预热启动（含节点选择、
  `preheat=0` 的同拍即时切换），逐卷递归并即时做槽位与可服务性剪枝。
- 记忆化记录每个状态的最早到达拍；同一状态更晚到达不可能更优。
- 单卷理想关键路径作为下界，配合当前最优解做分支限界。
- 适用于小规模输入（测试覆盖 1–3 副本、1–3 节点）。

## 运行方法

```bash
python3 -I -m unittest discover -s tests -v
```

要求 Python 3.11.6，仅用标准库，无第三方依赖、无需联网。

## 验证范围

31 个用例，全部基于本地合成输入，覆盖：

- **正常滚动迁移**：最小拍数、终态全部新版 `rw`、结果确定性。
- **状态机语义**：预热期旧 `rw` 仍可服务且 `ro` 并存；`switch` 期不可
  服务；RW 独占；每拍槽位不超限。
- **预热槽全程占用**：`warm`+`wait` 期间不释放，副本被节点槽位钉占、
  切换串行。
- **边界**：`preheat=0`/`switch=0` 同拍迁移与零不可服务窗口；单节点
  新旧双能力的槽位先借后还；单槽单卷无法预热；单副本切换必破线。
- **交错排程**：多副本不同耗时、多新节点并行预热、最低可服务数约束下
  切换互斥。
- **无解诊断**：新版总槽位不足（静态 `slots`）、维持可用数导致切换
  死锁（动态 `min_servable`，给出最早动作拍）。
- **独立交叉校验**：`simulate` 重放与规划器时间线逐字段一致；
  `validate_plan` 能识别手工注入的槽位溢出与重复 RW；另实现一套互不
  共享代码的 BFS 最优参照，在 4 个固定场景与 25 个随机小实例上断言
  规划器拍数等于真实最优拍数。
- **输入校验**：非法 `min_servable`、未知 `old_node`、重复 id、负耗时。

所有结论均由实际执行与断言支撑；测试全绿（`Ran 31 tests ... OK`）。
