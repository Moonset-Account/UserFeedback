# 模数调度器（Modulo Scheduler）

把循环体映射到周期性发射的功能单元：在给定的有限发射窗口内为每个操作选择起始拍，
使各迭代按同一个启动间隔（II, Initiation Interval）重复时，既满足数据就绪依赖，
又不会在同一拍挤占功能单元。占用段允许跨周期尾；求解器在给定 II 区间内找出
**最小可行 II** 与具体排程，不存在可行排程时给出明确的不可行结论。

## 调度模型

设操作 `i` 的起始拍为 `s_i`（窗口约束 `0 <= s_i < window`），启动间隔为 `II`。

**1. 数据依赖**

依赖边 `src -> dst`，跨越 `distance` 次迭代、要求就绪延迟 `latency`：

```
s_dst - s_src + distance * II >= latency
```

- `distance = 0`：同一次迭代内的依赖；
- `distance >= 1`：循环携带（loop-carried）依赖，`distance = 1` 即循环首尾反馈。
- 边的 `latency` 缺省取 `src` 操作自身的延迟，也可显式覆盖。

**2. 功能单元占用**

`Reservation(unit, offset, capacity)` 表示操作在起始拍之后 `offset` 拍占用 `unit`，
该单元每拍最多接受 `capacity` 个占用（默认 1）。操作 `i` 的第 `k` 次迭代在绝对拍
`s_i + k*II + offset` 发起占用。等价的模数约束为：任意模数槽
`(unit, (s_i + offset) mod II)` 上的占用数不超过该单元容量。`offset` 允许
`>= II`，即占用段可以跨周期尾，由此产生隔代碰撞。

**3. 下界**

- 递归下界 `RecMII = max_环 ceil(环上延迟和 / 环上距离和)`；距离全为 0 的环
  （含自环）在任何 II 下都不可行，直接判定为硬不可行。
- 资源下界 `ResMII = max_单元 ceil(每迭代对该单元的占用条数 / 单元容量)`。
- 搜索从 `max(min_ii, RecMII, ResMII)` 开始逐档递增。注意下界只保证必要条件，
  不保证可行；窗口约束与两类约束的联合冲突可能迫使实际 II 更大。

## 公开 API

所有类型与函数均可从 `modulo_scheduler` 顶层导入。

| 名称 | 说明 |
| --- | --- |
| `Reservation(unit, offset, capacity=1)` | 一次功能单元占用；`offset` 非负，`capacity` 为正整数 |
| `Operation(name, latency, reservations=())` | 循环体操作；`latency` 为正整数，作为出边默认延迟 |
| `Dependence(src, dst, distance=0, latency=None)` | 依赖边；`distance` 为跨越的迭代数，`latency=None` 时取源操作延迟 |
| `Problem(operations, dependences, window, min_ii, max_ii)` | 问题实例；操作数 1–8 个，名字唯一，同单元容量声明必须一致 |
| `solve(problem) -> ScheduleResult` | 搜索最小可行 II；`feasible=False` 时 `reason` 给出不可行结论 |
| `solve_fixed_ii(problem, ii)` | 仅判断某个 II 是否可行，返回起始拍字典或 `None`（位于 `modulo_scheduler.scheduler`） |
| `verify_schedule(problem, ii, start_times) -> list[str]` | 独立完整复核，返回违规描述列表，空列表表示通过 |
| `lower_bounds(problem) -> dict` | 返回 `recurrence_mii`、`resource_mii`、`lower_bound_ii`、`hard_infeasible` |
| `build_playback(problem, ii, start_times, iterations=None) -> PlaybackReport` | 展开多迭代绝对时间线并独立核对依赖与逐拍资源碰撞 |

`ScheduleResult` 字段：`feasible, ii, start_times, lower_bound_ii,
recurrence_mii, resource_mii, reason`。

`PlaybackReport` 字段：`ii, start_times, iterations, steps,
resource_timeline, violations, valid`。其中 `steps` 是按绝对拍排序的占用事件，
`resource_timeline[unit][time]` 给出该拍的全部占用者。`iterations=None` 时
按最大占用偏移与最大依赖距离自动选取回放代数（至少 4 代），保证隔代碰撞与
首尾反馈落在观察范围内。

## 实现方法

- 环枚举：以每个节点为根的 DFS，只经过下标不小于根的节点，规范枚举所有简单环
  与自环，无重复。
- 固定 II 求解：约束传播 + MRV 回溯。
  - 依赖差约束 `s_dst - s_src >= delta`（`delta = latency - distance*II`）
    在候选域上传播到不动点；
  - 资源前向检查剔除会自撞或与已分配操作碰撞的候选值，未分配变量之间的冲突
    交给回溯枚举（操作数 ≤ 8、窗口有限，实测毫秒级）；
  - 每个返回解再经 `verify_schedule` 完整复核做防御性确认。
- 多迭代回放不复用求解器的模数结论，而是在绝对时间轴上逐拍重算占用与逐代重算
  依赖，因此能独立抓出隔代碰撞、跨周期尾占用与循环首尾反馈违规。

## 运行方法

要求 Python 3.11+，仅使用标准库，无需安装依赖、无需联网。

```bash
# 运行全部单元测试
python3 -m unittest discover -s tests -v

# 端到端演示（最小 II 搜索 + 5 代回放时间线）
python3 demo.py

# 最大规模压力与边界实测
python3 stress_check.py
```

## 验证范围

测试位于 `tests/`，共 33 个用例，全部基于实际执行与断言：

- `test_scheduler.py`：循环首尾反馈、同迭代依赖、自环（distance=1/2）、显式边
  延迟覆盖、资源下界驱动的最小 II、容量 2 共享、跨周期尾占用、隔代模数碰撞、
  窗口过紧不可行、8 操作窗口边界。
- `test_playback.py`：多代展开、首尾反馈逐代核对、依赖违规/越窗/隔代碰撞的
  违规检出、大偏移自动回放代数、非法参数拒绝。
- `test_bounds_and_validation.py`：多环 RecMII、零距离环硬不可行、下界超过
  上限与区间内无解两类不可行结论、输入校验（操作数、重名、悬空边、容量矛盾、
  非法取值），以及 **200 组随机实例与窗口内穷举的对拍**——逐 II 比较回溯求解与
  穷举的可行性结论，并验证返回的最小 II 确实是区间内最小可行值。
- `stress_check.py`：8 操作 + 大窗口 + 跨周期尾偏移的可行/不可行/大搜索空间
  三个场景，实测耗时均在约 1 ms 量级。

## 不可行结论的区分

| 情形 | `ScheduleResult` 表现 |
| --- | --- |
| 存在距离全为 0 的环 | `feasible=False`，原因说明零距离环数据依赖无法满足 |
| 下界已超过 `max_ii` | `feasible=False`，`lower_bound_ii` 给出所需下界 |
| 区间内各 II 回溯均失败（如窗口过紧） | `feasible=False`，原因说明区间内不存在可行排程 |
| 成功 | `feasible=True`，`ii` 为区间内最小可行值，附完整下界分解 |
