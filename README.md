# 净室发布准入库（Clean-room Release Admission Gate）

在小素数有限域 F_p 上，判断一批拟追加的线性测量式发布给允许合并记录的协作方后，
是否会让其唯一确定本不应得知的受保护列组合；若会越界，给出满足各协作方最低可用
测量数前提下、隔离成本最小的拟发布式子集。

仅使用 Python 3.11 标准库，无任何第三方依赖。

## 判定原理

把业务列与掩码未知量统一建模为 F_p 上的变量向量 `x`：

1. **视图**：每个协作方能看到公开线性约束与发给自己的测量式，合并组的视图是组内
   所有协作方可见方程的并集，构成线性方程组 `A x = b`。
2. **掩码批次**：掩码变量内部命名为 `mask::<batch_id>::<mask_tag>`。同一批次同一标签
   在所有历史发布与本轮发布中代表**同一个未知量**；重开批次（新 `batch_id`）即产生
   全新的未知量，与旧掩码线性无关。
3. **唯一确定性**：受保护组合表达为若干线性形式 `v_j`（列组合即单位形式的有序列表）。
   组合的联合取值被唯一确定，当且仅当**每个** `v_j` 都落在视图矩阵 `A` 的行空间中
   （有限域高斯消元判秩）。
4. **无法推知时的 witness**：若某个形式不在行空间，则零空间中存在方向 `z` 使该形式
   取值改变。准入库返回两套合成赋值 `x0` 与 `x0 + z`：二者满足视图内全部方程、
   受保护结果却不同。
5. **隔离**：撤回拟追加测量式（`release_tag="proposed"`）的一个子集，历史已发布式
   （`"seen"`）不可撤回。分支定界枚举撤回子集，在满足每个协作方 `min_usable` 最低
   可用测量数的前提下，使所有合并组不再泄露，目标是撤回成本最小；成本相同时取输入
   索引最小的集合。拟发式数量按题目为小规模，最坏复杂度 `O(2^k)` 次高斯消元。
6. **历史泄露**：若追加前视图已确定受保护组合、但本轮未新增泄露，准入库放行并在
   `reason` 中标注 `admitted_with_prior_leak`（历史事实无法靠撤回本轮式子挽回）。
7. **矛盾视图**：出现 `0 = 非零` 约束时返回 `feasible=False` 与 `inconsistent_views`，
   不产生隔离方案。

## 公开 API

### 输入模型（`cleanroom_gate.models`）

| 类型 | 说明 |
| --- | --- |
| `LinEqn(terms: dict[str, int], value: int = 0)` | 线性等式 `Σ coeff·name = value (mod p)`，系数可为负整数，内部归约 |
| `Measurement(eqn, receivers, batch_id, mask_tag, cost=1, release_tag="proposed")` | 一条测量式；`release_tag` 取 `"seen"` / `"proposed"` |
| `ProtectedCombo.of_columns(name, columns)` | 保护若干列的有序联合取值 |
| `ProtectedCombo.of_forms(name, forms)` | 保护若干线性形式（`dict[列名, 系数]`）的联合取值 |
| `MergeGroup(name, members, min_usable=None)` | 允许合并记录的协作方组；`min_usable` 为各成员隔离后最低可见测量数 |
| `GateInput(prime, columns, public_constraints, measurements, protected_combos, merge_groups)` | 完整输入 |
| `mask_var(batch_id, mask_tag)` / `is_mask_var(name)` | 掩码变量名工具 |

公开约束的 `terms` 只允许引用业务列；测量式可引用业务列与同批次掩码变量。

### 入口与结果（`cleanroom_gate`）

```python
from cleanroom_gate import (
    ReleaseGate, GateInput, LinEqn, Measurement, MergeGroup, ProtectedCombo,
)

gate = ReleaseGate(gate_input)
result = gate.evaluate()
```

`GateResult` 关键字段：

- `admitted: bool`：是否放行本轮发布；
- `reason: str`：`admitted` / `admitted_with_prior_leak` / `isolated` /
  `isolation_infeasible` / `inconsistent_view` 五类结论；
- `group_reports: tuple[GroupReport, ...]`：每个合并组追加前/后的 `ComboVerdict`，
  未确定时 `verdict.witness` 给出两套合成赋值（`Witness.assignment_a/b`、
  `protected_value_a/b`、`view_equation_ids`）；
- `isolated` / `kept` / `isolation_cost`：被隔离与保留的拟发式及其总成本；
- `mitigated_reports`：按隔离方案重算的缓解后视图报告；
- `feasible` / `inconsistent_views`：矛盾视图标记。

非法输入（非素数、未知列、掩码批次不符、空接收方、成员跨组、配额越界等）在
构造 `ReleaseGate` 时抛出 `ValueError`。

## 运行方法

```bash
# 工作区根目录
python3 -m unittest discover -s tests -v
```

包导入需要工作区根目录在 `sys.path` 上（从根目录运行 unittest 自动满足）。

## 验证范围

全部为本地合成数据，无联网、无外部依赖、无真实目标数据。

| 测试模块 | 覆盖内容 |
| --- | --- |
| `tests/test_linalg.py` | F_p 四则与模逆、素数判定；RREF/秩（含主元归一、模相关行、输入不被修改）；矛盾方程组检测；仿射解集与零空间基（唯一解、欠定、F2、空视图全零空间）；行空间判定及与零空间正交对偶的独立交叉验证 |
| `tests/test_gate.py` | 同批共享掩码促成跨方合并泄露；重开批次产生独立未知量；同掩码多次发布仍是一个未知量；掩码/批次不符校验；公开约束单独或与测量式联合确定列；witness 满足全部视图方程且覆盖全部变量；F2 穷举对照；多形式组合的确定/安全语义；接收方作用域与多合并组独立报告；一条式多接收方不重复计秩；隔离的最小成本、同成本索引 tie-break、配额可行/不可行、历史式不隔离、联合撤回；矛盾视图（零式、式间冲突、约束冲突）；F2 与负/大系数归约；全部输入校验分支 |
| `tests/test_end_to_end.py` | F7 多协作方、双批次掩码、公开约束、配额约束下的完整一轮准入；隔离前后 witness 的独立方程校验 |
| `tests/test_fuzz.py` | 固定随机种子的 100 组随机小规模场景（F2/F3，变量 ≤ 4，拟发式 ≤ 5），用**独立实现的穷举预言机**（枚举 F_p^n 全部赋值与 2^k 个撤回子集）交叉验证：追加前/后确定性、一致性、witness 合法性、隔离最优集合与成本、缓解后视图确实安全 |

`tests/_helpers.py` 提供与实现解耦的视图重建、方程满足性校验、受保护组合取值与
小规模穷举预言机，供各测试复用。

### 实测证据

当前工作区实测（Python 3.11.6）：

```
Ran 60 tests in 0.029s
OK
```

模糊测试的预言机与实现共享同一套域运算定义，但赋值枚举、视图重建、撤回子集枚举
均为独立代码路径；线性代数层另有基于零空间正交对偶的独立判定互验。

## 边界与已知限制

- 隔离搜索为精确的指数级枚举，设计前提是拟追加测量式数量为小规模（题目约定）；
  变量数本身不进入指数项，只影响每次高斯消元的多项式开销。
- 受保护组合只支持业务列上的线性形式；掩码变量不允许出现在公开约束与保护目标中。
- 一个协作方只能属于一个合并组（成员跨组在输入校验中拒绝）。
