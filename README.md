# 冷仓自检校验排程器

在一块冷介质上安排多个校验任务的读取顺序。介质的每个物理块只在短可读窗口内
可读，缓存只能放得下几块；排程器在**各任务截止拍之前全部完成校验**的前提下，
求**最低读取成本**，并返回逐拍的读取、淘汰与校验记录。纯本地、离线实现，无任何
第三方依赖，仅使用 Python 3.11 标准库。

## 形式化语义

- 时间是离散的拍，`t = 1..T`，`T` 取所有任务截止拍的最大值。
- 每个物理块有一个可读窗口 `BlockWindow(first_tick, last_tick)`（闭区间）；
  未在 `windows` 中登记的块视为全程可读。
- 每拍至多发起**一次顺序读取**，读取内容必须是物理块号连续的一段闭区间
  `[lo, hi]`，且区间内每个块在该拍都处于可读窗口内。也可以本拍空转（不读）。
- 成本由调用方给出：
  - 每读取一个物理块计 `block_cost`，按区间长度 `hi-lo+1` 计费，**重复读取的块
    重复计费**；
  - 每次非空读取（一次启动）计 `startup_cost`。
- 每拍读取前可以淘汰缓存中的任意块（淘汰不收费）。读取落入的块进入缓存，缓存
  任何时刻不得超过 `cache_capacity`。
- 每拍读取之后进行校验：某未完成任务所需的块**此刻全部在缓存中**时，该任务在
  本拍完成；同一拍内多个任务可以**共享同一块缓存**。
- 被淘汰出缓存的块不再算命中；之后若仍有任务需要它，必须重新读取。
- 任务必须在各自截止拍（含）之前完成，否则该排程不可行。

## 求解方法

任务数至多 10、缓存只放得下几块，因此在拍维度上做分层动态规划：

- 状态为 `(已完成任务位掩码, 当前缓存块集合)`，每层保留到达每个状态的最低成本
  节点，并保存父指针用于回溯逐拍记录。
- 每条转移枚举该拍所有可读连续区间（含空转）与读取前的淘汰子集。
- 同层做支配剪枝：完成任务超集、缓存超集且成本不更高的状态支配另一状态。
- 截止拍结束时仍未完成相应任务的状态直接判死。
- 平局按 `(成本, 读取块次, 启动次数)` 字典序取确定性方案。

该枚举覆盖全部合法动作序列，配合支配剪枝不丢失最优解，因此返回全局最低成本。

## 公开 API（`scheduler.py`）

| 名称 | 说明 |
| --- | --- |
| `Task(name, blocks, deadline)` | 校验任务：名称、所需物理块号集合、截止拍（含） |
| `BlockWindow(first_tick, last_tick)` | 物理块可读窗口，闭区间 |
| `Problem(tasks, windows, cache_capacity, block_cost, startup_cost, num_blocks=None)` | 完整问题输入与单价；`num_blocks` 缺省取最大块号+1 |
| `solve(problem) -> Schedule` | 求最优排程；无解抛 `InfeasibleSchedule` |
| `tasks_from_objects(specs, object_blocks)` | 把“对象→物理区段”映射展开成 `Task` 列表 |
| `TickRecord` | 单拍记录：`tick / evicted / read_interval / blocks_read / startups / verified / cache_after` |
| `Schedule` | 结果：`records` 与汇总 `total_cost / total_blocks_read / total_startups / horizon` |
| `InfeasibleSchedule` | 无可行排程时抛出的异常 |

### 最小示例

```python
from scheduler import Problem, Task, solve

problem = Problem(
    tasks=[Task("A", frozenset({0, 1}), deadline=2),
           Task("B", frozenset({1, 2}), deadline=2)],
    windows={},                 # 空映射 = 所有块全程可读
    cache_capacity=3,
    block_cost=1.0,
    startup_cost=10.0,
    num_blocks=3,
)
schedule = solve(problem)
for r in schedule.records:
    print(r.tick, r.evicted, r.read_interval, r.verified, r.cache_after)
print(schedule.total_cost, schedule.total_blocks_read, schedule.total_startups)
```

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

不需要安装任何依赖；测试全部使用本地合成数据，不接触真实账户、设备或网络，
不包含任何攻击、漏洞利用或绕过内容。

## 验证范围（基于实际执行与断言）

`tests/` 下两个文件共 14 个测试，全部通过（本机实测约 0.06 秒）：

- `test_scheduler.py`
  - 单任务单段连续读、成本与“最晚可拖到截止拍”行为；
  - 两个任务同一拍共享同一块缓存完成校验；
  - 读取过但已淘汰的块不能当命中，窗口约束下强制块被淘汰后重读，且断言重读
    发生在被约束的拍；
  - 可读窗口对读取拍的限制，以及窗口完全错过截止拍时判无解；
  - “桥接连续读省一次启动”与“拆开单读省块费”两种单价下的不同最优结构；
  - 交错任务、窗口与截止拍剪枝，以及提前截止导致的无解；
  - 对象→物理区段映射辅助函数；
  - 单任务需求超过缓存容量即无解；
  - 10 任务满规模实例的成本、启动数与逐任务截止拍；
  - 零启动费时偏好单块读；输入校验（空任务、坏窗口、负单价、重名等）。
  - 该文件内的 `simulate()` 是与求解器**独立**的记录复核器，逐拍重放并断言：
    淘汰块确在缓存、读取区间连续且每块在窗口内、缓存不超容量、校验时所需块
    同时在缓存、截止拍不被错过，并重算成本与汇总字段一致。
- `test_optimality.py`
  - 一个与 DP 实现完全独立的递归暴力枚举器（枚举完整动作树），在 5 个手工
    小实例与 40 个固定随机种子的合成小实例上，逐例核对 `(成本, 块次, 启动数)`
    与 DP 结果完全一致；
  - 暴力器与求解器对无解实例的判定一致。

另外手工压力探测：10 任务、容量 3、9 拍的紧张可行实例在约 0.46 秒内求解，并通过
同一独立模拟器复核。

## 已知边界与限制

- 规模设计面向题面“至多十个任务、缓存只放几块”；区间枚举按缓存容量截断，状态
  空间随缓存容量与块数组合增长，超出该规模未做专门工程优化。
- 可读窗口建模为单个闭区间；需要多段窗口时可由调用方在问题层拆分表达。
- 单价假设非负；负单价没有物理意义并会被输入校验拒绝。
