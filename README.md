# recovery_drill — 账号恢复纸面预案 · 失联演练规划库

面向“账号恢复纸面预案需要在人员临时失联时照常执行”的演练场景，提供一个**纯 Python 标准库、精确求解、可测试**的规划库：

1. 输入本人确认过的监护人、每位监护人能出示的证明种类、不能同时作证的关系（冲突关系），以及若干组可能同时失联的家庭/机构成员集合；
2. **第一阶段**：选出总维护成本最低的一套待命名单（名单内监护人在名义状态下能无冲突地覆盖全部证明位）；
3. **第二阶段**：对每一种失联情况，从待命名单中剔除失联者，求出不冲突的实际作证人安排，覆盖每类证明要求的独立人数；同一人只能占一个证明位；
4. 逐情景记录“谁填哪个位置”；若某情景无法覆盖全部位置，给出**最大可填位置数**和一组达到该最大值的具体安排。

所有计算均在本地完成：无网络访问、无凭据读取、无第三方依赖、无安装步骤。

---

## 1. 问题形式化

- **监护人 `Guardian`**：`id`、`proof_types`（能出示的证明种类集合）、`maintenance_cost`（列入待命名单的维护成本，非负）、可选 `name`。
- **证明需求 `ProofRequirement`**：`proof_type` + `required_witnesses`（该类证明需要的**独立**证人人数）。每个需求展开为若干**证明位（slot）**，slot id 形如 `<proof_type>#<1-based 序号>`。
- **冲突关系 `conflicts`**：无向监护人对 `(a, b)`。同一安排中 `a`、`b` 不得同时被分配（他们的证言不构成相互独立的证明）。边会去重、对称化并校验端点必须是已确认监护人；自环报错。
- **失联情景 `OutageScenario`**：`id` + `unavailable`（成员 id 集合）。其中与监护人 id 重合者从候选池剔除；不重合的 id 视为“非监护人家庭成员/机构成员”，不影响作证，但会在结果的 `ignored_member_ids` 中如实列出。

约束（每个安排都必须满足）：

1. 证明位 `s` 只能分配给具备该证明种类的监护人；
2. 每位监护人至多占用一个证明位（一人一次只能为一个证明位作证）；
3. 被分配的监护人集合必须是冲突图的独立集；
4. 第一阶段要求全部位置覆盖，并最小化名单维护成本之和；
5. 第二阶段以“填满位置数”为目标：能全覆盖则给出可行安排；不能则返回精确的最大可填数与一组最优安排。

> 两阶段的经济学含义：维护成本按“列入名单的人”支付，成本非负，因此任何可行名单都可以只保留其实际被安排的人而不增加成本。故**最低成本名单 = 最低成本的完整可行安排所使用的监护人集合**，库内据此一次精确求解得到名单与名义安排。

---

## 2. 目录结构

```
workspace/
├── recovery_drill/            # 库包（仅依赖 Python 3.11 标准库）
│   ├── __init__.py            # 公开 API 导出
│   ├── model.py               # Guardian / ProofRequirement / OutageScenario /
│   │                          # Slot / SlotAssignment / DrillRequest（含校验、dict 入口）
│   ├── solver.py              # 位掩码记忆化 DP：max_fill_assignment /
│   │                          # min_cost_full_assignment（精确最优）
│   ├── planner.py             # DrillPlanner / plan_drill / select_min_cost_roster /
│   │                          # solve_outage_scenario + RosterPlan/ScenarioPlan/DrillPlan
│   ├── report.py              # 中文文本报告 format_drill_plan 等
│   ├── synthetic.py           # 本地合成数据集（正常 + 边界 + 交错）
│   ├── testing.py             # 测试辅助：约束校验器 + 穷举暴力 oracle
│   └── errors.py              # DrillInputError / RosterInfeasibleError
├── tests/                     # 61 个 unittest 用例（test_*.py）
│   ├── test_model.py          # 输入规范化与校验、dict 往返
│   ├── test_solver.py         # 求解器边界与确定性
│   ├── test_oracle_random.py  # 固定种子随机实例 vs 穷举 oracle 差分测试 + 端到端
│   └── test_planner.py        # 名单最优值、逐情景精确断言、pool 语义、失败分支
├── examples/demo.py           # 合成数据演示：python3 examples/demo.py [--pool roster|all]
└── verification/              # 实际运行留存的日志证据
    ├── unittest.log           # 61 tests ... OK（完整 -v 输出）
    ├── demo_roster.log        # 默认 roster 池演示输出
    └── demo_all.log           # pool="all" 演示输出
```

---

## 3. 运行方法

环境：Python **3.11.6**（开发与实测版本），无需安装任何依赖。

在工作区根目录执行题面指定命令：

```bash
python3 -m unittest discover -s tests -v
```

实测结果（见 `verification/unittest.log`）：

```
Ran 61 tests in 0.024s
OK
```

运行合成数据演示（打印名单成本、每个情景“谁填哪个位置”、最大可填数与可行性汇总）：

```bash
python3 examples/demo.py                 # 默认：第二阶段只从选中的待命名单中选人
python3 examples/demo.py --pool all      # 对照：第二阶段允许动用全部已确认监护人
```

> 说明：测试与演示只读取本工作区代码与本地合成数据；按任务约束未联网、未读取凭据、未安装依赖。

---

## 4. 公开 API

### 4.1 构造输入

```python
from recovery_drill import (
    DrillRequest, Guardian, ProofRequirement, OutageScenario, plan_drill,
)

request = DrillRequest(
    guardians=[
        Guardian("alice", {"身份证明", "亲属关系证明"}, maintenance_cost=12, name="艾丽丝"),
        Guardian("bob",   {"身份证明"},                 maintenance_cost=6),
        # ...
    ],
    requirements={                       # 也可以传 [ProofRequirement(...), ...]
        "身份证明": 2,                    # 每类证明需要 2 名独立证人 -> 2 个证明位
        "亲属关系证明": 2,
        "居住地址证明": 1,
    },
    conflicts=[("alice", "bob")],         # 不能同时作证的关系（无向）
    outages=[
        OutageScenario("s1", {"bob", "member_x"}, label="鲍勃失联"),
    ],
    name="我的演练",
)

plan = plan_drill(request)                # 默认 pool="roster"
```

也支持纯 JSON 风格字典（便于外部纸面预案数据接入）：

```python
plan = plan_drill({
    "guardians": [
        {"id": "a", "proof_types": ["id", "kin"], "maintenance_cost": 10},
        {"id": "b", "proof_types": ["kin"],       "maintenance_cost": 3},
    ],
    "requirements": {"id": 1, "kin": 1},
    "conflicts": [["a", "b"]],
    "outages": [{"id": "s1", "unavailable": ["b"]}],
})
```

### 4.2 结果对象

- `plan.roster`（`RosterPlan`）
  - `roster_ids: tuple[str, ...]`：最低成本名单成员（按 id 字典序稳定输出）；
  - `total_maintenance_cost`：名单维护成本合计；
  - `assignments: dict[slot_id, guardian_id]`：名义状态下每个证明位由谁填；
  - `slot_assignments: tuple[SlotAssignment, ...]`：带 `Slot(proof_type, index)` 的逐位安排。
- `plan.scenarios: tuple[ScenarioPlan, ...]`，每个情景：
  - `feasible: bool`：是否覆盖全部位置；
  - `max_fillable: int` / `filled_positions: int`：精确最大可填位置数（返回安排即最优安排）；
  - `assignments: dict[slot_id, guardian_id]`：**具体谁填哪个位置**（未填满时只含已填位）；
  - `slot_assignments`：含 `guardian_id=None` 的空位记录，便于逐位展示；
  - `unavailable_guardian_ids`：候选池中因失联被剔除的监护人；
  - `ignored_member_ids`：失联集合中不属于监护人的成员 id。
- 便捷方法/函数：`plan.scenario("s1")`、`DrillPlanner(request).select_roster()`、
  `DrillPlanner(request).solve_scenario(scenario, roster=..., candidate_ids=...)`、
  `select_min_cost_roster(request)`、`solve_outage_scenario(request, "s1", pool="roster"|"all")`、
  `format_drill_plan(plan)`（中文文本报告）。

### 4.3 候选池语义（重要）

- `pool="roster"`（`plan_drill` 默认，符合题面两阶段流程）：第二阶段只从第一阶段选出的待命名单中选人；名单中处于该情景失联集合者剔除。
- `pool="all"`：每个情景从**全部已确认监护人**（剔除失联者）中求最优安排，对应“不局限于已维护名单时，任何名单是否可行”的对照判断。
- `DrillPlanner.solve_scenario(..., candidate_ids=[...])`：显式指定任意候选监护人集合。

若**名义状态**下所有监护人都无法全覆盖（输入本身无解），`select_roster()` / `plan_drill()`
抛出 `RosterInfeasibleError`，异常上携带 `max_fillable` 与 `max_arrangement` 诊断；
而单个失联情景无解时**不抛异常**，按题面要求返回最大可填数与对应安排（`feasible=False`）。
输入引用错误、负成本、重复 id、自冲突等抛出 `DrillInputError`（`ValueError` 子类）。

### 4.4 确定性与最优性

- 两个求解器都是**精确算法**（位掩码 + 记忆化 DP，见下节），不是启发式；
- 成本最优解存在并列时，按“槽位顺序 + 监护人输入下标升序”做确定性决胜，相同输入多次运行结果完全一致（有专门测试）。

---

## 5. 算法说明

核心是带冲突约束的“槽位—监护人”分配：槽位有能力集合，监护人至多一个槽位，被选监护人须构成冲突图独立集。

- `max_fill_assignment(cap_masks, conflict_masks, n)`：状态 `(slot, forbidden_mask)` 的记忆化 DP。
  `forbidden_mask` 累积已用监护人及其冲突邻域；每槽可跳过或分配一个合格监护人；
  转移值为“后续最多可填数”，回溯重建一组最优安排。槽位按可填候选数升序处理以压缩状态。
- `min_cost_full_assignment(...)`：同一状态空间上的最小成本 DP（每槽必须分配），
  成本在分配时计入，回溯时在最优转移中按下标决胜。

复杂度最坏为 `O(m·2^n·n)`（`n` 监护人数、`m` 证明位数，掩码为 Python 大整数）；
该问题本身是 NP-hard 的匹配+独立集组合，库面向**演练规划规模**（通常个位到十几名监护人、数十个证明位）。
实测 8 监护人/5 位的合成套件全量 61 用例约 0.02s；20–25 人量级的随机实例毫秒至秒级；
`tests/test_oracle_random.py` 用 `itertools.product` 穷举 oracle 对 240 个随机小实例逐一比对最优值，
并对 40 个随机端到端请求逐情景比对，确认 DP 与穷举一致。

---

## 6. 验证范围与实测证据

### 6.1 自动化测试（`python3 -m unittest discover -s tests -v`，退出码 0）

- `tests/test_model.py`：字段规范化、负成本/非法计数/空 id 校验、重复监护人/情景 id、
  冲突端点未知/自环/畸形/无向去重、同类证明需求合并、mapping 与 `from_mapping` 字典入口。
- `tests/test_solver.py`：无冲突完美匹配、能力限制、一人一位、冲突三角最多 1 人、
  冲突对单用可行/同用不可行、槽多于人、空槽空人、无合格者、结果确定性；
  最低成本选择、冲突迫使高价方案与确定性决胜、能力不足/冲突导致不可行、零成本、浮点成本。
- `tests/test_oracle_random.py`（固定种子 `20261205`）：
  - 120 个随机掩码实例的 `max_fill` 最优值与穷举 oracle 一致，且重建安排通过独立约束检查；
  - 120 个随机实例的 `min_cost_full` 可行性与最优成本与穷举 oracle 一致；
  - 40 个随机 `DrillRequest` 端到端跑 `plan_drill(pool="roster")`，
    并用 `recovery_drill.testing.validate_arrangement` 校验每个名单/情景安排，
    再把每个情景的 `max_fillable` 与“名单池减失联集合”上的穷举 oracle 比对。
- `tests/test_planner.py`：
  - 简单正常场景：名单 `{b,c,d}`、成本 17、逐位映射精确断言；
  - 等成本冲突名单的确定性决胜（`{a,c}`，成本 15，映射锁定）；
  - 丰富交错夹具（8 名监护人、3 类证明共 5 位、3 对交叉冲突、6 个失联集合）的
    名单最优值（成本 **27**，与手工下界推导一致）与**每个情景的精确映射/最大数**断言；
  - `pool="all"` 对照（`outage_bob` 可由未入名单的 alice/carol/grace 等救回为 5/5，
    而 `outage_carol_dave` 等仍受交叉冲突限制为 4/5）；
  - 含非监护人成员 id 的失联集合（`member_x` 被记录到 `ignored_member_ids`）；
  - 空失联集合复现名义名单；空监护人+零位置的空计划边界；
  - 基线无解时 `RosterInfeasibleError` 携带最大可填诊断；显式 `candidate_ids`；
    未知情景 id `KeyError`、非法 pool `DrillInputError`、结果 JSON 序列化。

### 6.2 固定合成数据集的实测结果（`verification/demo_roster.log`）

名单（第一阶段最优）：`bob, dave, erin, frank, heidi`，总维护成本 **27**；
名义安排：`身份证明#1→bob`、`身份证明#2→erin`、`亲属关系证明#1→dave`、
`亲属关系证明#2→heidi`、`居住地址证明#1→frank`。

默认 `pool="roster"` 各情景（数字为程序实际输出，并被测试断言）：

| 失联情景 | 最大可填 | 可行性 | 返回安排（slot → 监护人） |
|---|---:|---|---|
| `outage_bob`（bob 失联） | 4/5 | 否 | 身份证明#1→erin；亲属#1→dave；亲属#2→heidi；住址#1→frank（身份证明#2 空缺） |
| `outage_carol_dave`（冲突对两端，名单内仅 dave） | 4/5 | 否 | 身份证明#1→bob；身份证明#2→erin；亲属#1→heidi；住址#1→frank（亲属#2 空缺） |
| `outage_erin_heidi`（灵活者+最便宜亲属证） | 3/5 | 否 | 身份证明#1→bob；亲属#1→dave；住址#1→frank |
| `outage_cheap_trio`（bob/dave/frank 同时失联） | 2/5 | 否 | 身份证明#1→erin；亲属#1→heidi |
| `outage_with_non_guardian`（bob + 非监护人 `member_x`） | 4/5 | 否 | 同 `outage_bob`；`ignored_member_ids=["member_x"]` |
| `outage_none`（空集合边界） | 5/5 | 是 | 与名义名单安排完全一致 |

`pool="all"` 对照（`verification/demo_all.log`）：`outage_bob` 与
`outage_with_non_guardian` 可全覆盖（`身份证明#1→alice、#2→erin；亲属#1→carol、#2→grace；住址#1→frank`，
且未同时触犯任何冲突边）；`outage_carol_dave=4/5`、`outage_erin_heidi=4/5`、
`outage_cheap_trio=4/5`、`outage_none=5/5`。

### 6.3 复核方式与诚实声明

- 上述所有数字均来自本工作区实际执行：测试日志在 `verification/unittest.log`
  （命令退出码 0，61 tests OK），演示输出在 `verification/demo_roster.log`、`verification/demo_all.log`。
- 求解器最优性另有独立穷举 oracle 的随机差分证据（见 6.1），不依赖求解器自证。
- 未做的事：未在真实人员数据上验证（全部为手工虚构合成数据）；未做大规模性能基准承诺
  （仅做了 20–25 人量级的手工计时探查；超过 ~30 人且槽位/候选密集的极端实例上指数 DP 会变慢，
  这是该 NP-hard 问题精确求解的固有边界，演练场景的人员规模远小于此）；
  未实现冲突的“群体/超边”语义（当前为成对不能同证关系，符合题面“关系”的通常建模）。

---

## 7. 快速上手示例

```bash
python3 - <<'PY'
from recovery_drill import build_drill_request, plan_drill, format_drill_plan

plan = plan_drill(build_drill_request(), pool="roster")
print(format_drill_plan(plan))
for s in plan.scenarios:
    print(s.scenario_id, s.max_fillable, s.total_positions, s.feasible, dict(s.assignments))
PY
```

库版本：`recovery_drill.__version__ == "1.0.0"`；仅支持 Python 3.11+（开发于 3.11.6）。
