# 离线 MTU 路径归因库（mtu_attribution）

只走**已登记路径**的一组探测记录的离线归因。输入每条路径的**逐段封装开销**、
每条边的 **MTU 候选闭区间**，以及三类观测（明确送达、明确尺寸拒绝、超时），
输出：

1. 在所有仍可行的链路参数分配下，每条边**仍可能取到的 MTU 上下界**；
2. 对每条明确尺寸拒绝记录，**能被证据唯一归因的故障段**（无法唯一确定时给出
   全部候选故障边）；
3. 观测互相冲突时，一组**可独立复算的矛盾记录**。

纯标准库实现，无第三方依赖，要求 Python 3.11+。

## 领域语义

### 逐段有效尺寸

探测报文进入第 `i` 段前的线上（封装后）尺寸为：

```
effective_0 = original_size
effective_i = effective_{i-1} + overheads[i]
```

开销为正表示封装加头，为负表示解封装消除开销；允许净开销为零，也允许不同段的
正负开销**互相抵消**。边能承载报文当且仅当 `effective_i <= MTU(edge_i)`
（相等算可承载）。

### 三类观测到约束的归约

| 观测 | 含义 | 归约出的约束 |
| --- | --- | --- |
| 送达 `delivered` | 所选候选路径每一段都装得下 | 路径每条边得下界 `MTU >= 该段有效尺寸` |
| 尺寸拒绝 `rejected` | 所选候选路径至少一段装不下 | 析取式：某条边满足 `MTU <= 有效尺寸 - 1` |
| 超时 `timeout` | 原因未知 | 不产生任何约束，也不选择路径 |

* 一条记录的多条**候选路径之间是「或」**：给出实际走过的边时只放一个路径 id，
  只能确定候选路径时放多个。
* 所有候选路径、所有记录**共享同一份链路参数**：可行解是同一个全局 MTU 赋值，
  只是每条路径不确定的记录在「具体走了哪条路 / 哪一段违约」上可以分歧。
* 求解采用带回溯的场景枚举，配合区间上下界的单调约束传播；规模随路径不确定的
  记录数指数增长，面向离线小批量记录，并提供节点上限保护。

## 公开 API

```python
from mtu_attribution import (
    Edge,            # 边：edge_id, mtu_min, mtu_max（闭区间，正整数）
    Path,            # 已登记路径：path_id, edge_ids 序列, overheads 序列（等长）
    ProbeRecord,     # 探测：record_id, observation, original_size, candidate_path_ids
    Observation,     # DELIVERED / REJECTED / TIMEOUT（也接受对应字符串）
    AttributionInput,# 总输入：edges, paths, records（构造时做完整引用与基数校验）
    analyze,         # analyze(inp, node_cap=200_000) -> AttributionResult
    effective_wire_sizes,  # 复算一条路径逐段有效尺寸
    InvalidInput,    # 输入不满足领域约定
    SearchLimitExceeded,   # 回溯节点超过 node_cap
    CODE_BOUND_CONFLICT,            # "bound_conflict"
    CODE_NO_REJECTION_LITERAL,      # "no_rejection_literal"
)
```

### 结果对象

* `AttributionResult.consistent`：是否存在可行的全局 MTU 赋值。
* 可行时：
  * `edge_bounds: tuple[EdgeBounds, ...]`，每个含 `edge_id / mtu_min / mtu_max /
    constrained / lower_sources / upper_sources`；上下界是跨全部可行场景的
    「最小可达下界」与「最大可达上界」，即该边**仍可能**取到的完整区间。
  * `faults: tuple[FaultAttribution, ...]`，每条拒绝记录给出
    `possible_fault_edges` 与 `unique_edge_id`（候选唯一时非空）。
  * `feasible_scenarios`：枚举到的可行（路径选择 × 违约段选择）场景数。
* 冲突时：`edge_bounds / faults` 为空，`contradictions` 非空。每条
  `Contradiction` 带 `code / message / record_ids / path_ids / edge_id /
  lower_bound / upper_bound / evidence`，证据里的逐段有效尺寸可用输入的开销
  独立复算。
  * `bound_conflict`：某条边上送达下界与拒绝上界（或边的候选域）直接互斥，
    带数值化的 `lower_bound > upper_bound`。
  * `no_rejection_literal`：一条拒绝记录在某条候选路径上的全部违约字面量都已
    死亡（摘要记录，逐段证据齐全）。
* 所有结果对象提供 `to_dict()`，可直接 `json.dumps` 归档。

## 最小示例

```python
from mtu_attribution import Edge, Path, ProbeRecord, Observation, AttributionInput, analyze

edges = [Edge("a", 1000, 2000), Edge("b", 1000, 2000)]
# a 段隧道加头 +100，b 段解封装 -100，净开销为零但逐段约束不同。
path = Path("tunnel", ["a", "b"], [100, -100])
records = [
    ProbeRecord("d1", Observation.DELIVERED, 1500, ["tunnel"]),  # a>=1600, b>=1500
    ProbeRecord("x1", Observation.REJECTED, 1500, ["tunnel"]),   # 某段 MTU < 有效尺寸
]
result = analyze(AttributionInput(edges, [path], records))
```

## 运行方法

```bash
# 单元测试（标准库 unittest，隔离模式）
python3 -I -m unittest discover -s tests -v

# 朴素全枚举参考实现的随机交叉验证（500 组合成数据）
python3 -I crosscheck.py

# 端到端演示：正常/唯一归因/反向路径/封装抵消四类场景的完整 JSON 输出
python3 -I demo.py
```

## 验证范围

`tests/` 下 56 个用例覆盖：

* **模型与校验**：边/路径/记录的非法 id、非正整数、布尔冒充 int、区间倒置、
  边数与开销数不等、重复 id、悬空引用、空集合、frozen 不可变。
* **正常归约**：送达逐跳下界、多条送达取最大需求、恰等于候选上界可行；
  超时完全不约束且与送达/拒绝交错；拒绝的析取语义与可行场景计数。
* **逐段封装**：负开销解封装缩小有效尺寸、净开销为零仍逐段约束、
  边界相等算送达不算拒绝。
* **候选路径与共享参数**：路径不确定时只约束共享边、共享边耦合多条记录、
  一条候选被堵死时被迫走另一条、全部候选被堵死产生矛盾、
  拒绝记录跨候选路径汇总故障边。
* **唯一归因**：通过非对称开销与被钉死的候选域，让某跳的违约字面量死亡，
  故障段唯一落到另一条边，并核对夹逼出的数值区间。
* **题面点名矛盾**：
  * *反向路径不同*：去程/回程是不同已登记路径，逐边产出带方向路径 id 的
    数值矛盾与析取全灭摘要；
  * *两处封装互相抵消*：净开销为零时只看净值会误判，逐段有效尺寸在封装段
    驱动矛盾、在解封装段跳过违约。
* **可复算性**：每条矛盾证据的有效尺寸都能用输入开销重新算出，数值界与证据
  推导一致；结果可 JSON 序列化往返。
* **工程边界**：节点上限触发 `SearchLimitExceeded`、非法 `node_cap` 拒绝、
  证据溯源到具体记录与路径。

`crosscheck.py` 用独立的朴素全枚举（枚举每条边候选域内每个整数赋值）作为参考
实现，在 500 组随机合成数据（最多 4 条边、域宽不超过 6、逐段开销含正负值）上
逐边比对 MTU 可达区间、逐拒绝记录比对候选故障边集合与唯一性，并核对矛盾证据的
可复算性。实测 190 组存在可行赋值、310 组互相冲突，两类结论与参考实现完全一致。

## 已知边界

* 回溯枚举随「路径不确定的记录数 × 候选路径数 × 路径长度」指数增长，超出
  `node_cap` 会主动抛出而非静默截断；本库定位为离线小批量归因。
* 域内只做整数 MTU 与整数开销的单调区间推理，不建模时延、丢包率等非尺寸因素；
  超时一律视为未知，不参与归因。
