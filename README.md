# privacy_precheck — 算术图隐私计算精度预检器

面向隐私计算（类 CKKS 加法/乘法密文图）的编译前预检工具：输入由**密文叶子、
二元加法、二元乘法和共享子表达式**组成的算术图（节点数 ≤ 10），以及每个密文的
初始层、缩放指数、绝对值上界、误差上界和每层可用的**降层规则 / 缩放规则 / 成本**，
为所有指定输出同时搜索**最低变换成本的合法计算计划**，给出逐点值界/误差界、
变换次数与有序步骤；精度不可达时标出**最先耗尽的约束**，并保证计划满足
“旧层表示一旦释放，其他支路不得再引用”的所有权规则。

纯 Python 标准库实现，要求 Python 3.11（开发与实测版本：Python 3.11.6），
无第三方依赖、无网络访问。

---

## 1. 运行测试

在本仓库根目录（`workspace/`）执行题面要求的命令：

```bash
python3 -m unittest discover -s tests -v
```

最近一次实测结果（本机 Python 3.11.6，macOS）：

```
Ran 49 tests in 9.106s
OK
```

完整逐用例日志见 [`docs/test-run.log`](docs/test-run.log)。

也可以直接运行示例请求：

```bash
python3 -m privacy_precheck.cli examples/shared_fork.json
python3 -m privacy_precheck.cli examples/ten_node_graph.json -o /tmp/result.json
python3 -m privacy_precheck.cli examples/infeasible_precision.json --fail-on-infeasible
```

CLI 退出码：`0` 分析完成（加 `--fail-on-infeasible` 时不可行返回 `1`）；
请求文件无法读取/解析返回 `2`。

---

## 2. 公开 API

```python
from privacy_precheck import (
    precheck, validate_plan,
    PrecheckRequest, PrecheckResult, Plan, Step, Bound,
    FailureReport, ConstraintCheck,
    GraphSpec, NodeSpec, CiphertextSpec, Ruleset, DownRule, ScaleRule,
)

# 方式一：直接传 JSON 兼容 dict
result = precheck({"graph": {...}, "rules": {...}, "tolerance": {...}})

# 方式二：传 dataclass
req = PrecheckRequest.from_dict(data)   # 或手工构造 GraphSpec/Ruleset/...
result = precheck(req)

print(result.summary())
if result.feasible:
    plan = result.plan
    print(plan.cost, plan.transform_count)
    for out, b in plan.output_bounds.items():
        print(out, b.level, b.scale_exp, b.value_bound, b.error_bound)
    assert plan.valid                      # 独立重放校验通过
    assert validate_plan(req, plan) == []  # 可再次独立校验
else:
    print(result.failure.reason, result.failure.first_exhausted)
    for c in result.failure.checks:
        print(c.name, c.ok, c.detail)
```

`precheck()` 永远返回 `PrecheckResult`（结构非法时返回 `invalid_request`
失败报告而不是抛异常）。`PrecheckResult.to_dict()` 输出可直接 JSON 序列化的
完整结果；`Plan.to_dict() / Plan.from_dict()`、`Step / Bound` 同样支持往返。

### 关键对象

| 对象 | 含义 |
| --- | --- |
| `CiphertextSpec` | 输入密文：`id, level, scale_exp, abs_value, error_bound` |
| `DownRule` | 单向降层规则：`id, from_level, to_level(<from), cost, error_factor=1, round_half=None` |
| `ScaleRule` | 缩放规则：`id, at_level, from_exp(可空=任意), to_exp, cost, round_half=0.5, error_factor=1` |
| `Ruleset` | `scale_base=2`、乘法指数累加 `mul_exp_delta` / `mul_exp_map`、乘法层派生 `mul_level_mode`、乘法后舍入 `mul_round_half=0.5` 及全部规则 |
| `NodeSpec` | `kind ∈ {"input","add","mul"}`；input 携带 `ciphertext`；add/mul 恰有两个 `inputs` |
| `PrecheckRequest` | `graph, rules, tolerance(全局数或 {输出: 容差}), min_output_level, max_chain=40, max_steps=800, max_expansions=300000` |
| `Plan` | `cost`（规则成本之和）、`transform_count`（降层+缩放次数）、有序 `steps`、`output_bounds`、`node_bounds`（逐步骤迹线界）、`rules_used`、`validation_errors` |
| `FailureReport` | `reason`、`first_exhausted`、按评估顺序排列的 `ConstraintCheck`、`per_output` 最佳可达界、`best_effort_plan`、`search_truncated` |

`validate_plan(req, plan) -> list[str]` 是**独立重放校验器**：逐条重放计划，
检查实例存活/释放（release 规则）、加法同层同尺度、运算与变换的界重算、
成本与变换计数合计、输出界与容差。返回空列表即合法。

---

## 3. 请求 JSON 模式

```json
{
  "graph": {
    "nodes": [
      {"id": "x", "kind": "input", "level": 3, "scale_exp": 10,
       "abs_value": 2.0, "error_bound": 0.005},
      {"id": "y", "kind": "input", "level": 3, "scale_exp": 10,
       "abs_value": 1.0, "error_bound": 0.005},
      {"id": "branch_a", "kind": "add", "inputs": ["x", "y"]},
      {"id": "branch_b", "kind": "add", "inputs": ["x", "z"]}
    ],
    "outputs": ["branch_a", "branch_b"]
  },
  "rules": {
    "scale_base": 2,
    "mul_exp_delta": 0,
    "mul_round_half": 0.5,
    "mul_level_mode": "min",
    "down": [
      {"id": "d32", "from_level": 3, "to_level": 2, "cost": 4.0}
    ],
    "scale": [
      {"id": "s10_9", "at_level": 3, "from_exp": 10, "to_exp": 9,
       "cost": 1.0, "round_half": 0.5}
    ]
  },
  "tolerance": {"branch_a": 0.05, "branch_b": 0.05},
  "min_output_level": null
}
```

也支持题面“每层规则”的嵌套写法（与扁平 `down`/`scale` 等价，可混用）：

```json
"rules": {"level_rules": {"3": {"down": [{"id": "d32", "to_level": 2, "cost": 4}],
                                "scale": [{"id": "s10_9", "to_exp": 9, "cost": 1}]}}}
```

`tolerance` 可给一个数字（所有输出共用）或 `{输出id: 最大误差}`；省略/null 时
只要求存在合法计划，不做精度门限。

`examples/` 下有 7 个本地合成场景：

| 文件 | 验证点 | 实测结论 |
| --- | --- | --- |
| `basic_add.json` | 已对齐加法、零变换最优 | cost=0, transforms=0, E=0.03 |
| `shared_fork.json` | 共享量分叉到不同层、交错释放 | cost=4, transforms=1，两输出 E=0.01 |
| `fork_branches.json` | 同一节点两条不同首跳变换分支 | cost=5, transforms=2（4+1） |
| `mul_rounding.json` | 指数 8+8=16 累加与新尺度舍入 | E=0.00700962939453 手算一致 |
| `ten_node_graph.json` | 10 节点、共享子表达式、3 输出同时优化 | cost=9, transforms=4，三输出界与手算一致 |
| `infeasible_precision.json` | 容差低于不可避免误差 | `precision_exceeded`，最佳 E=0.03 > 0.001 |
| `infeasible_alignment.json` | 降层链断裂、加法无法对齐 | `alignment_unreachable` / `add_alignment` 先耗尽 |

---

## 4. 语义与数学模型（实现约定）

题面是自然语言规格，本实现把可计算参数固化为以下明确约定（均可通过请求/规则
调整；合成测试全部按这些约定手算断言）：

- 尺度：`S(e) = scale_base ** e`（默认底数 2）；`scale_exp` 即缩放指数。
  所有 `abs_value` 与 `error_bound` 都以**明文实数值单位**表示。
- 区间界传播（最坏情况三角/区间算术）：
  - 加法：`V = V1 + V2`，`E = E1 + E2`；且两输入必须 `(level, scale_exp)` 相同。
  - 乘法：`V = V1·V2`，
    `E = E1·V2 + V1·E2 + E1·E2`（保留 `E1·E2` 交叉项，因此同一表示同时喂给
    两个端口的 `x*x`、`x+x` 也成立）。
  - 乘法输出指数按规则累加：`e_out = e1 + e2 + mul_exp_delta`，若提供
    `mul_exp_map` 则用显式表（先查有序键，再查反序）；输出层默认 `min(l1,l2)`
    （可选 `max/left/right`）。
  - **乘法后舍入按新尺度计入**：`E += mul_round_half / S(e_out)`
    （默认半单位 `0.5`，即最近整数舍入上界）。
  - 缩放规则在目的尺度追加 `round_half / S(to_exp)`；降层规则默认不追加舍入，
    可通过 `round_half` 与 `error_factor` 显式建模模切换噪声。
- 成本：计划成本 = 所有降层/缩放规则应用的 `cost` 之和；加法/乘法计算与
  分叉（fork）不计费。`transform_count` 统计降层+缩放应用次数。
- 复用与来源：表示的复用键为 `(node, level, scale_exp, error_sources)`，
  `error_sources` 是传播到该表示的输入密文 id 集合。同一状态池中相同坐标/来源
  且误差不更差、链龄不更长的已有表示会被支配剪枝并直接复用，不重复收费。
- 释放规则：搜索在**抽象表示池**上做成本最优规划（父表示保留，等价于免费分叉+
  复用）；随后编译器把每条抽象变换边 `P→C` 落成具体有序步骤
  `fork(P)→F` 与 `transform(F)→C`——被释放的是分叉副本 `F`，规范表示 `P`
  始终存活可供所有计算引用。`validate_plan` 对最终具体计划做实例级重放：
  变换会把源实例标记为已释放，之后任何步骤引用它都会报错。测试中另有用手工
  构造的“先释放后使用”非法计划，断言校验器必须拒绝。

### 搜索与诊断算法

- `run_search`：Dijkstra（优先键 `(cost, transform_count, 入队序号)`） over
  规范状态 `(done 节点集, 池中全部表示的属性多重集)`；边为“计算就绪节点
  （枚举操作数表示对，加法过滤同层同尺度）”和“对每个表示应用匹配规则”。
  非负成本保证**第一个弹出的目标状态即全局最低成本**，并列时变换次数更少。
  带每条表示链龄上限 `max_chain`、路径步数上限 `max_steps`、展开上限
  `max_expansions`；相同 `(node,level,exp,sources)` 的支配剪枝消除自环/汇聚
  路径爆炸（回归测试 `test_unconstrained_scale_rule_self_loop_does_not_explode`
  把原先 160s+ 的病态形状压到 0.02s / 297 次展开）。
- 目标：所有输出节点已计算，且每个输出存在一个满足 `error_bound ≤ tolerance`
  （含浮点容差）与 `level ≥ min_output_level` 的存活表示。
- 不可行诊断 `_diagnose` 按固定顺序输出约束检查并取第一个失败项作为
  `first_exhausted`：
  1. `request_validation`（节点数 >10、环、悬空引用、规则方向/成本非法等）；
  2. `add_alignment`（不动点求各节点出生状态 + 规则图可达闭包，判断每个加法
     两操作数是否存在公共 `(level,exp)`）→ 失败原因 `alignment_unreachable`；
  3. `output_level_floor`（`min_output_level` 可达性）→ `level_floor_exhausted`；
  4. `precision`（取搜索中精度剖面最优的 all-done 状态，逐输出给出
     `best_error / tolerance / slack`）→ `precision_exceeded`；
  5. 若触及展开上限则诚实标记 `search_budget_exhausted` / `search_truncated`，
     不声称已证明不可行。

---

## 5. 验证范围（本地合成数据，全部为实际执行断言）

测试位于 `tests/`，共 49 个用例（`tests/fixtures.py` 为合成请求构造器）：

- `test_bounds.py`（8）：加/乘区间公式、`E1·E2` 交叉项、共享操作数 `x*x`
  相关界、新尺度舍入、禁用舍入、尺度助手。
- `test_planner_scenarios.py`（13）：已对齐零成本；容差恰好等于界；
  缩放对齐的精确界；降层对齐与“向上规则被结构校验拒绝”；乘法指数
  求和/`delta`/显式映射/层派生模式；共享节点不同层只付一次降层；
  同一表示被两个输出复用且两个计算步骤消费同一实例；双分支不同变换；
  **10 节点 3 输出**精确最优 cost=9/4 次变换与逐点界、耗时上限；无容差模式。
- `test_release_semantics.py`（5）：手工合法交错计划（旧支路先于释放使用）
  通过校验；手工“释放后使用”“重复变换已释放实例”“加法不同层尺度”均被
  `validate_plan` 拒绝；所有内置场景的计划都通过独立重放。
- `test_diagnosis.py`（9）：精度耗尽（原因/首个约束/最佳界 0.03 vs 0.001/
  best-effort 计划）；全局数字容差；对齐不可达（层桥断裂、尺度规则缺失）；
  输出层下限耗尽；>10 节点、环、悬空引用、缺失输出的结构拒绝。
- `test_optimality_oracle.py`（2，含 12 组根状态矩阵）：测试内另写独立
  Dijkstra 规则图最短路径预言机，对单加法族的 16 组层/指数组合逐一比对
  可行性与精确最优成本（含 scale-then-down 两跳链 cost=5 与不可对齐组合）。
- `test_robustness.py`（3）：`from_exp=None` 自环规则不爆炸且快速诊断；
  零成本规则不死循环；汇聚路径走两跳链 cost=5。
- `test_properties.py`（2）：30 个固定随机种子合成图的不变量
  （结果可 JSON 序列化、可行计划必通过独立校验、成本/计数合计、输出界达标；
  不可行报告原因码合法）；关键场景两次运行计划字典完全一致（确定性）。
- `test_json_cli.py`（7）：7 个示例文件进程内结果与预期一致；计划 JSON
  往返后可重新校验；嵌套 `level_rules` 模式；CLI 子进程的 stdout/退出码
  （含 `--fail-on-infeasible`、`-o` 落盘、缺文件退出 2）。

实测证据：最终一次 `python3 -m unittest discover -s tests -v` 为
**49 tests OK，9.106s**（日志 `docs/test-run.log`）；各示例 CLI 输出见上文
表格与本次会话执行记录。所有数值断言均使用本地合成数据，未访问网络、
未读取任何凭据或外部目标。

---

## 6. 目录结构

```
workspace/
├── privacy_precheck/
│   ├── __init__.py      # 公开 API 导出
│   ├── model.py         # 数据模型、JSON 序列化、请求结构
│   ├── bounds.py       # 区间传播、舍入、请求结构校验
│   ├── planner.py      # Dijkstra 搜索、计划编译、独立校验器、诊断、precheck
│   └── cli.py           # python -m privacy_precheck.cli
├── tests/
│   ├── fixtures.py      # 合成请求/规则构造器
│   ├── test_bounds.py
│   ├── test_planner_scenarios.py
│   ├── test_release_semantics.py
│   ├── test_diagnosis.py
│   ├── test_optimality_oracle.py
│   ├── test_robustness.py
│   ├── test_properties.py
│   └── test_json_cli.py
├── examples/            # 7 个可直接运行的合成请求 JSON
├── docs/test-run.log    # 最近一次完整测试运行日志
└── README.md
```

## 7. 边界与诚实声明

- 浮点界使用 Python `float`，比较带 `1e-12` 量级容差；合成夹具刻意选用
  2 的幂与简单小数，手算值可精确/近精确比对。
- 搜索设有 `max_chain/max_steps/max_expansions` 安全上限；若触顶，结果会以
  `search_budget_exhausted` / `search_truncated=true` 明确告知“未能证明”，
  不会把截断误报为精确不可行。题面范围（≤10 节点、少量规则）下默认上限
  远未触及（10 节点示例约 1 秒级、49 测试全套约 9 秒）。
- 本实现只包含题面规定的防御性预检与规划逻辑，不涉及任何加密实现、
  攻击或利用载荷。
