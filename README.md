# policy_merge：双档案单位保密偏序的策略合并库

两家档案单位共用阅览服务，各自用**有限偏序**表达保密级别之间的可流向关系
（`a <= b` 表示信息可由级别 `a` 流向级别 `b`）。本库在给定的互认标签对、
禁止互认区分对、可引入中间等级与允许新增关系下，构造一个满足全部约束的
**共同体系（格，lattice）**，并按题目要求的字典序最优费用输出映射与
可逐对复算的合并表；无解时给出可随约束移除而核验的极小冲突组。

仅依赖 Python 3.11 标准库，无第三方依赖，不访问网络。

## 问题形式化

设两侧偏序为 `P_L = (L_L, ≤_L)`、`P_R = (L_R, ≤_R)`。共同体系是一个有限格
`Q = (E, ≤_Q)` 与映射 `f: L_L ∪ L_R → E`，满足：

1. **原有可流向保持**：`a ≤_i b ⇒ f(a) ≤_Q f(b)`；
2. **同侧不新增流向**：若 `a`、`b` 在原偏序中互不可达，则 `f(a)` 与 `f(b)`
   在共同体系中仍不可比（双向都不可达）；
3. **互认等同**：`recognize` 中挑选的标签对取等价闭包后映射到同一元素，
   等同只允许跨侧发生（同侧两个标签永不合并）；
4. **区分保持**：`distinguish` 中的标签对必须落在不同元素；
5. **lub/glb 保持**：每侧原本就存在的最小共同上界（lub）与最大共同下界
   （glb）在共同体系中保持不变；
6. **格要求**：共同体系中任意两个元素都有唯一的 lub 与 glb；
7. **允许关系约束**：闭包中任何不属于两侧原始流向的新增非自反有序对，
   都必须能由 `allowed_relations`（及其传递组合）产生；
8. **规模上限**：共同体系元素数 ≤ `max_levels`（题目上限 8）。

### 优化目标（字典序最小）

1. 引入的中间等级数 `k` 最少；
2. 在 `k` 相同时，传递闭包中的**新增非自反有序对**数量最少
   （按闭包有序对计数，而非仅按直接边计数）。

费用对 `(k, extra)` 与标签命名无关：重命名只改变元素显示名，不改变
最优费用与闭包有序对数量。

## 公开 API

### 输入构造

```python
from policy_merge import PosetSpec, MergeSpec, L, R, M

left  = PosetSpec("甲馆", ("公开", "内部", "机密"),
                  (("公开", "内部"), ("内部", "机密")))
right = PosetSpec("乙馆", ("open", "secret"), (("open", "secret"),))

spec = MergeSpec(
    left=left,
    right=right,
    recognize=((L("公开"), R("open")),),          # 可互认（跨侧）标签对
    distinguish=((L("机密"), R("secret")),),      # 禁止互认的区分对
    intermediates=(),                             # 可引入中间等级名
    allowed_relations=(                           # 允许新增的关系
        (L("内部"), R("secret")),
        (R("secret"), L("内部")),
    ),
    max_levels=8,
)
```

引用（`Ref`）是 `(侧别, 名称)` 三元组，由构造器生成：

* `L(name)`：左侧原有标签；
* `R(name)`：右侧原有标签；
* `M(name)`：可引入的中间等级（名称须先在 `intermediates` 声明）。

`recognize` 与 `distinguish` 只接受跨侧 `(L, R)` 引用；同一对标签不得同时
出现在两者中。`allowed_relations` 的端点只能引用左右原有标签或已声明的
中间等级。输入非法时 `MergeSpec.validate()` / `solve()` 抛出 `ValueError`。

### 求解

```python
from policy_merge import solve

result = solve(spec)                 # 可选 node_budget=... 限制搜索节点
```

### 有解结果 `MergeResult`（`feasible=True`）

| 字段 | 含义 |
| --- | --- |
| `elements` | 共同体系元素 ID（`E1..En`，按拓扑序命名） |
| `element_refs` | 每个元素包含的原始/中间标签引用 |
| `mapping` | 每个原有标签 `Ref → 元素 ID` 的映射 |
| `closure_pairs` | 传递闭包中全部非自反有序对 |
| `new_closure_pairs` | 其中不属于两侧原始流向的新增有序对 |
| `table` | 逐对 `MergeTableRow`：关系、lub、glb，可独立复算 |
| `cost` | `(new_level_count, new_relation_count)` 最优费用 |
| `new_level_count` / `new_relation_count` / `total_closure_pairs` | 费用分量 |

`MergeTableRow.relation` 取值为 `a=b` / `a<b` / `b<a` / `incomparable`；
`lub`、`glb` 为元素 ID（单元素格中即自身）。

### 无解结果 `ConflictCore`（`feasible=False`）

`result.conflict` 给出极小不可满足核：

* `constraint_ids`：极小冲突组，启用全部约束时无解；
* `descriptions`：每条约束的人类可读描述；
* `removal_witnesses`：对核中每条约束 `c`，记录“移除 `c` 后即有解”的
  复算证据（禁用集合、费用、元素结构）；
* `full_set_ids`：输入展开后的全部约束 ID。

约束类别：

| 前缀 | 含义 |
| --- | --- |
| `ord:<侧>:...` | 单侧原有可流向关系保持 |
| `joinmeet:<侧>:...` | 单侧原有 lub/glb 保持 |
| `flowsep:<侧>:...` | 同侧互不可达标签间禁止新增流向 |
| `distinguish:...` | 禁止互认区分对 |
| `allow:all` | 新增可达关系只能由 allowed_relations 产生（结构约束） |
| `lattice:all` | 共同体系必须是格（结构约束） |
| `size:max<=N` | 级数上限（结构约束） |

结构约束是题目硬性前提，MUS 收缩时始终启用；业务约束参与删除式收缩。
纯结构性无解（如仅规模超限）时，相关结构约束进入冲突核并附移除证据。

### 偏序基础工具

`policy_merge.Poset` 提供 `le`、`lub`、`glb`、`is_lattice`、
`all_lub_glb_pairs`、`closure_pairs` 等；`transitive_closure(n, edges)`
返回位集形式的传递闭包，输入含环时抛出 `ValueError`。

## 搜索方法

1. **识别划分枚举**：把 `recognize` 边的等价闭包选择建模为并查集划分，
   剪去同侧标签同块、违反 `distinguish` 的划分，并做规范化去重；
2. **中间等级枚举**：按引入数量 `k` 从少到多枚举子集；
3. **约束化 DFS**：固定划分后，骨架由两侧原始闭包嵌入得到，再在
   `allowed_relations` 投影出的候选边上取舍，增量维护传递闭包，
   剪去环、同侧新增流向、越出允许集合的可达对；
4. **叶节点核验**：格判定 + 两侧原有 lub/glb 保持；
5. **最优选择**：字典序 `(k, extra)`，同费用按规范键确定性打破平局；
6. **MUS**：删除式收缩 + 整体无解/逐条可满足双重复核。

`node_budget`（默认 200 万）限制单次 DFS 节点数，耗尽时抛出
`SearchLimitError`，表示该次调用未能证毕，不代表问题无解。

## 运行方法

```bash
# 运行全部测试（在工作区根目录）
python3 -m unittest discover -s tests -v

# 端到端演示（合成数据）
python3 demo.py
```

## 验证范围

`tests/` 下 32 个测试，全部基于本地合成数据，覆盖：

* **偏序基础**（`test_poset.py`）：传递闭包、环检测、lub/glb、格判定、
  冗余覆盖边剔除、输入校验；
* **正常与边界场景**（`test_merge_basic.py`）：链合并最优费用与全部不变量、
  中间等级必要性、`max_levels` 边界（5/6/8 级）、恰好 8 级上限、
  输入校验、搜索预算保护；
* **最优性与命名不变性**（`test_optimality.py`）：4 个夹具与**独立暴力
  枚举器**逐一比对最优费用、双射重命名后费用/闭包数不变、交错识别枚举、
  同侧传递合并拦截、第二目标（最少新增闭包对）；
* **极小冲突核**（`test_conflict.py`）：flow-separation、allow、size、
  distinguish 四类冲突，核整体无解与逐条移除有解均独立复算，
  并附可读描述。

`tests/_helpers.py` 中的 `verify_result` 不调用求解器搜索逻辑，只从结果
闭包有序对重新计算关系/lub/glb 并核验全部题目不变量；
`brute_force_optimum` 通过枚举识别子集 × 中间等级子集 × 允许边子集独立
求最优费用，作为求解器正确性的交叉验证基准。

## 安全说明

本库只实现题面规定的**防御性一致性判断**（可流向保持、禁止新增流向、
区分保持、格约束），不包含任何利用、入侵、攻击或规避载荷，也不发起
任何网络访问或读取外部凭据。
