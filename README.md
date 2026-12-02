# batchsp — 按超步推进的图批处理 SSSP 引擎

在带**有符号整数边权**的有向图上，以 BSP/Pregel 风格按超步计算单源最短代价，
并把每个顶点分类为：

| 分类 | 常量 | 附带证据 |
| --- | --- | --- |
| 有限代价 | `batchsp.FINITE` | 整数最短距离 + 一条真实最短路（顶点序列与边序列） |
| 不可达 | `batchsp.UNREACHABLE` | 无 |
| 可降到任意负值 | `batchsp.UNBOUNDED` | 一个源可达的具体负环，以及 `源 -> 环 -> 该点` 的完整见证 |

仅依赖 Python 3.11 标准库，无第三方依赖。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

## 公开 API

```python
from batchsp import (
    # 图与分片
    Graph, Edge, PartitionMap,
    # 消息与到达次序
    Message, ArrivalPolicy, DefaultArrivalPolicy, ScriptedArrivalPolicy,
    # 引擎与屏障快照
    Engine, BarrierSnapshot,
    # 结算
    solve, classify, Solution, VertexResult, NegativeCycleWitness,
    FINITE, UNREACHABLE, UNBOUNDED,
)
```

### 1. 图与分片

* `Edge(edge_id, src, dst, weight)`：边权必须是 `int`（含负数、零），
  平行边用不同 `edge_id` 区分；图不可变。
* `Graph(vertices, edges)`：校验顶点/边 id 唯一、端点存在、权重为整数。
* `PartitionMap(mapping)` 或 `PartitionMap.balanced(vertices, k)`：
  顶点 id -> 分片 id。

### 2. 超步引擎

```python
engine = Engine(graph, partitions, source, arrival_policy=None)
engine.step()                 # 执行一个超步（屏障处提交）
snap = engine.run()           # 跑到空闲停机或 n+1 轮上限，返回屏障快照
snap = engine.snapshot()      # 任意屏障时刻捕获可迁移快照
```

屏障语义（硬性约束）：

* 超步 `s` 内只能读超步 `s-1` 屏障快照中的距离；本轮全部更新与发出的消息
  先暂存，屏障时刻一次性提交；
* **同一分片内部也遵守该边界**——先计算的顶点无法把本轮新距离传给后计算的顶点；
* 超步 `0` 为源点自举轮（源距离置 0 并发出第一轮消息），超步 `1..n` 为 n 轮
  整图松弛；第 `n` 轮仍能改进距离的顶点必然可从某个负环到达；
* 无消息可处理时引擎自然停机。

### 3. 消息到达次序与重复投递

* `DefaultArrivalPolicy`：按 `(发送方, 经由边, 候选值)` 确定排序，不去重；
* `ScriptedArrivalPolicy(key=..., duplicates=...)`：自定义排序键，
  `duplicates(recipient, superstep, value) -> 额外份数` 可制造同轮重复送达；
* 传输层保留重复消息，顶点以“取最小候选值”幂等消化，重复投递不改变结果；
* 每轮实际投递序列记录在引擎轨迹 `history[s]["delivered"]` 与策略的
  `delivered` 列表中，可供断言。

### 4. 重新分片（超步间迁移）

消息按**接收顶点 id** 寻址，与分片归属无关，因此可以在任意两个超步之间
换一份分片映射并从屏障快照继续：

```python
engine.step()
migrated = engine.reshard(new_partition_map)     # 原引擎状态不变
migrated.step()
# 或显式快照/恢复：
snap = engine.snapshot()
restored = Engine.from_snapshot(graph, snap, partitions=another_map)
```

最终三分类与有限代价与全程不迁移时完全一致（测试中逐超步迁移 + 随机重复
投递对拍覆盖）。

### 5. 结算结果

```python
sol: Solution = solve(graph, partitions, source, arrival_policy=None)
r: VertexResult = sol.result_of(v)
r.kind              # FINITE / UNREACHABLE / UNBOUNDED
r.distance          # FINITE 时为 int
r.path_vertices, r.path_edges      # FINITE 时的一条实际最短路
r.witness           # UNBOUNDED 时的 NegativeCycleWitness
sol.finite_distances()             # 仅有限点的距离表
sol.snapshot                       # 最终屏障快照
```

`NegativeCycleWitness` 字段：

* `cycle_vertices` / `cycle_edges` / `cycle_weight`（严格负，边闭合）；
* `source_path_vertices` / `source_path_edges`：源到环首的真实路径；
* `tail_vertices` / `tail_edges`：环首到该无界点的真实路径
  （点在环上时 tail 为仅含自身的空路径）。

把负环重复绕行任意次即可让该点代价降到任意负值；负环**上游**与**隔壁分片**
中不被任何负环前向可达的点仍正常结算为有限点。

## 设计要点

* **分类依据**：BSP 版 Bellman-Ford。第 n 轮改进点（种子）做交叉校验；
  无界点 = 负环顶点集合的前向可达闭包；有限点 = 源可达但不在闭包内，
  其最短路由引擎前驱链重建并做权重复核。
* **负环检测不依赖前驱链**：同步松弛多轮后前驱关系不保证构成最短路径树
  （链上可能出现图中不闭合的“环”），朴素 DFS 三色回边在有向图上也会漏环。
  实现采用迭代式 Tarjan 求 SCC，在每个非平凡 SCC 内做 Johnson 式逐根加权 DFS
  枚举基本环并保留严格负权者；平行边逐段取最便宜边作为见证边。
* **大整数**：全程使用 Python 任意精度整数，`10**40` 量级权重同样正确。
* **确定性**：分片顺序、分片内顶点顺序、出边顺序、默认消息次序全部确定，
  同输入多次运行结果逐字段一致。

## 验证范围

`tests/` 下 48 个 unittest 用例（运行命令见上）：

| 模块 | 覆盖内容 |
| --- | --- |
| `test_basic.py` | 正/负权混合图的距离与最短路、不可达、源点空路径、超步推进与停机、跨策略确定性、平行边、单顶点图 |
| `test_delivery.py` | 自定义到达次序被实际遵守、同轮重复投递幂等、负环下重复投递、消息绝不跨超步、同值候选的前驱边选择 |
| `test_partition_boundary.py` | 同分片内本轮新值不可见（链式传播严格每轮推一条边）、跨片同语义、分片布局不影响答案、快照不可变性、坏映射拒绝 |
| `test_negative_cycle.py` | 三分类、负环见证结构与负权、上游/隔壁点照常结算、第 n 轮种子闭包、负自环、零环/正环仍有限、不可达分量里的负环、“任意负值”随绕行次数严格递减 |
| `test_reshard.py` | 逐超步迁移、手工快照恢复、消息跟随顶点而非分片、重复投递下迁移、快照往返状态相等、未跑够轮数拒绝分类 |
| `test_randomized.py` | 60 组随机图（自定义次序+随机重复）全量对拍独立参考 BF；200 组随机图保证三类均被覆盖；25 组随机迁移对拍 |
| `test_edge_cases.py` | 字符串顶点、零权边、`10**30/10**40` 大整数与大负环、非整数/布尔权重拒绝、重复 id/空图/未知端点拒绝、停机后再 step、支路交错改进 |

`tests/helpers.py` 提供与引擎实现无关的结构校验（路径闭合、权重一致、
见证完整、任意负值）和独立教科书同步 Bellman-Ford 参考实现。

开发期另做过已删除的一次性强度脚本（结果均通过）：300 组随机图上
Tarjan 与递归参考实现对拍、负环集合与指数级暴力枚举对拍、150 组
10 顶点以内随机图端到端三分类对拍。

## 目录结构

```
batchsp/
  __init__.py          # 公开 API 汇总
  graph.py             # Edge / Graph / PartitionMap
  transport.py         # Message / ArrivalPolicy（次序与重复投递）
  engine.py            # Engine / BarrierSnapshot（BSP 超步、快照、重新分片）
  shortest_path.py     # solve / classify，三分类、Tarjan+Johnson 负环、见证
tests/
  helpers.py           # 结构校验与独立参考实现
  test_*.py            # 上述 48 个用例
demo.py                # 题面要点的端到端综合演示（python3 demo.py）
```
