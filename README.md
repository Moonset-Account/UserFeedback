# ringplanner —— 环形槽位受限执行器的最小轮换计划生成模块

面向题面场景：受托计算节点拿到一份按 **N 个环形槽位**打包的整数向量（密文），
只有有限几个**已授权轮换钥**；委托方要求在指定槽位读出若干**分组总和**。
本模块为该受限执行器生成可执行计划：

- 允许的原子操作只有三种：**整向量循环移动**（仅能引用规格中给出的授权轮换钥）、
  **按 0/1 掩码保留槽**、**逐槽整数相加**；
- 输入是有限的**候选产生式列表**；每一步只能引用根向量或已命名的中间项，
  依赖无环；同一目标名可以有多个可选实现；
- 用**整数符号系数**精确核对：每个公开输出在指定槽位等于约定线性和
  （以 N 个输入槽变量为基的整数系数向量），且该结果向量的**其余槽必须符号为零**；
- 在**至多 12 个候选产生式**范围内穷举所有合法配置，求**轮换次数最少**的计划；
  同一中间项在计划中只产出一次，被多个后续步骤共享时其轮换代价**只计一次**；
- 输出带有序执行序列，可用本地**合成明文**逐步复算，形成第二条证据链。

实现仅使用 Python 标准库，在 **Python 3.11.6**（`/usr/local/bin/python3`）下实测通过；
不安装任何依赖、不访问网络、不读取凭据、不执行输入中的任何代码（规格仅为 JSON 数据）。

---

## 1. 快速开始

在本工作区根目录（含 `ringplanner/` 与 `tests/`）执行：

```bash
# 题面要求的验证命令：51 个测试全部通过
python3 -m unittest discover -s tests -v

# 内置两个手工场景 + 20 个随机可解规格的合成明文端到端演示
python3 examples/synthetic_demo.py

# CLI：内置场景演示
python3 -m ringplanner.cli demo

# CLI：对示例规格生成最优计划 JSON（打印到 stdout，或 --out 写文件）
python3 -m ringplanner.cli plan examples/spec_group_sum.json
python3 -m ringplanner.cli plan examples/spec_group_sum.json --out plan.json
```

代码内最小用法：

```python
from ringplanner import spec_from_dict, plan, replay_plan, synthetic_plaintext

spec = spec_from_dict({
    "n_slots": 4,
    "input": "ct",
    "rotation_keys": [{"name": "P1", "shift": 1}],
    "productions": [
        {"id": "m0", "target": "k0", "op": "mask", "refs": ["ct"],
         "mask": [1, 0, 0, 0]},
        {"id": "r0", "target": "p0", "op": "rotate", "refs": ["k0"], "key": "P1"},
    ],
    "outputs": [
        {"target": "p0", "slot": 1, "coefficients": [1, 0, 0, 0]},
    ],
})

result = plan(spec)                 # 精确穷举，保证全局最优
assert result.ok
best = result.best
print(best.cost_rotations)          # 1
print(best.ordered_ids)              # ('m0', 'r0')

replay = replay_plan(best, synthetic_plaintext(4, kind="group", seed=1))
assert replay.ok                     # 合成明文复算满足全部契约
print(replay.env["p0"][1])          # 10（group 明文 [10,20,30,40] 经 m0 保留 x0 后 P1 移到槽1）
```

也可以直接加载 JSON 规格：`from ringplanner import load_spec; spec = load_spec("examples/spec_group_sum.json")`。

---

## 2. 输入规格格式（公开数据契约）

顶层 JSON 对象字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `name` | str | 规格名（可选，默认 `"spec"`） |
| `n_slots` | int ≥ 1 | 环形槽位数 N |
| `input` / `input_name` | str | 根密文向量的命名，默认 `"ct"`；产生式目标不得与之同名 |
| `rotation_keys` | list | 已授权轮换钥；每项 `{"name": str, "shift": int}`，`shift` 为有符号槽位移，模 N 生效 |
| `productions` | list | 候选产生式（≤ 12 条，否则 `plan` 抛 `CandidateLimitExceeded`） |
| `outputs` | list | 公开输出契约，至少 1 条 |

产生式字段（按 `op` 区分）：

- 公共：`id`（全局唯一）、`target`（产出的命名中间项）、`op` ∈ `rotate|mask|add`、
  `refs`（引用的命名项列表；必须是根名或某条产生式的 `target`）、可选 `note`。
- `rotate`：`refs` 恰好 1 项；必须给 `key`（已授权钥名）；可选 `shift` 仅作一致性校验，
  必须与该钥的有效位移相同。**不允许使用未在 `rotation_keys` 中登记的位移。**
- `mask`：`refs` 恰好 1 项；`mask` 是长度 N、取值仅 0/1 的列表。
- `add`：`refs` 为 ≥1 个命名向量，逐槽整数相加（通常 ≥2）。

同一 `target` 出现多条产生式即表示**同一中间项的不同可选实现**，规划时至多选择其一。

输出契约：`{"target": <命名结果向量>, "slot": <0..N-1>, "coefficients": [c_0..c_{N-1}]}`，
其中 `coefficients[j]` 是输入槽变量 `x_j` 的整数系数，约定线性和为
`Σ_j coefficients[j] * x_j`。同一 `target` 下 `slot` 不得重复；
**该 target 未被任何输出声明的槽位，符号上必须为零**。多个输出可共享同一 `target`
（即一个最终结果向量上的多个指定读槽），也可使用不同 `target`（每个公开输出一个
独立结果向量，各自只允许指定槽非零）。

完整示例见 [`examples/spec_group_sum.json`](examples/spec_group_sum.json)
（N=8，两组相邻槽求和到槽 4/5，11 个候选，最优 4 次轮换）。

### 轮换方向约定

对长度 N 的向量 `v`，位移 `k` 的循环移动定义为：

```
rotate(v, k)[i] = v[(i - k) mod N]
```

即下标 `j` 槽的值移动到 `(j + k) mod N` 槽；`k=-1` 表示反向移动一格。
符号层（系数置换）与具体复算层使用同一约定，并有测试逐槽比对。

---

## 3. 公开 API

包 `ringplanner` 顶层导出：

### 规格与校验（`ringplanner.model`）

- `spec_from_dict(data: Mapping) -> Spec`：解析并严格校验规格；非法输入抛
  `PlanSpecError`（`CandidateLimitExceeded` 是其子类）。
- `load_spec(path) -> Spec`：读取 UTF-8 JSON 文件。
- `spec_to_dict(spec) -> dict`：序列化回纯数据。
- `Spec`：不可变 dataclass，字段 `n_slots / input_name / rotation_keys /
  productions / outputs / name`，以及 `key_by_name`、`target_names`。
- `RotationKey(name, shift)`、`Production(pid, target, kind, refs, key, mask,
  stated_shift, note)`（`Production.rotation_count` 对 rotate 为 1，其余为 0）、
  `OutputCheck(target, slot, coefficients)`。

### 符号核对（`ringplanner.symbolic`）

- `SymVec.identity(n)` / `SymVec.zeros(n)`：符号向量；`SymVec` 每个槽是一个
  长度 N 的整数系数元组；方法 `rotated(k)`、`masked(bits)`、`add_many([...])`、
  `slot_is_zero(s)`。
- `run_symbolic(spec, steps) -> dict[str, SymVec]`：按拓扑有序序列执行，返回命名环境
  （始终含根输入名）。
- `check_symbolic_contract(spec, env) -> ContractReport`：返回 `ok`、
  `check_results`（每条输出的实际/约定系数）与 `problems`（等式不符或非公开槽非零）。

### 明文复算（`ringplanner.executor`）

- `execute_steps(spec, steps, env) -> dict[str, list[int]]`：具体整数执行。
- `verify_plaintext(spec, steps, plaintext) -> ConcreteReport`：执行并核对输出数值、
  约定线性和（用明文计算）与其余槽为零。
- `replay_plan(plan, plaintext) -> ReplayResult`：对 `Plan` 复算，
  `ReplayResult.ok`、`.env`、`.report`。
- `rotate_vector / mask_vector / add_vectors / concrete_env`：底层纯函数。

### 规划器（`ringplanner.planner`）

- `plan(spec, *, max_candidate_items=12) -> PlanResult`：核心入口。
  - `PlanResult.ok`、`.best: Plan | None`（别名 `.plan`）、`.feasible: tuple[Plan, ...]`
    （按代价排序的全部合法计划）；
  - 诊断计数：`configs_evaluated / configs_feasible / configs_missing_dependency /
    configs_cyclic / configs_symbolic_failed / configs_missing_output_target`；
  - 失败时 `reason` 给出分类计数。
- `Plan`：`.steps`（拓扑有序的 `Production` 元组）、`.ordered_ids`（执行顺序 id）、
  `.selected_ids`（候选表顺序的被选 id）、`.config`（每个目标的实现选择）、
  `.cost_rotations`、`.sequence_dicts()`（可序列化执行序列，每步含 `order/id/target/
  op/refs` 与操作参数、`rotation_uses`）、`.to_dict()`（含规格、选择、序列的完整 JSON）。

### 合成数据与内置场景（`ringplanner.synthetic` / `ringplanner.scenarios`）

- `synthetic_plaintext(n, *, kind="random"|"group"|"edge", seed=None) -> list[int]`：
  本地合成明文；`edge` 含 0、±1、2^30、2^31-1 等边界整数。
- `random_circuit_spec(seed, *, n_slots=None, max_productions=12,
  inject_alternatives=True) -> Spec`：生成一条符号层已知可解的随机电路规格，
  自动反推契约并注入同目标替代实现与死分支诱饵（依赖保持无环）。
- `group_sum_spec()` / `sharing_spec()` 与 `GROUP_PLAINTEXT` / `SHARING_PLAINTEXT`：
  两个手工场景。

### CLI（`ringplanner.cli`）

- `python3 -m ringplanner.cli demo`：运行两个内置场景并复算。
- `python3 -m ringplanner.cli plan SPEC.json [--out FILE] [--max-candidates 12]`：
  输出最优计划 JSON；规格错误退出码 2，无合法计划退出码 1，成功 0。

---

## 4. 算法与最优性

1. **分组与配置枚举**：按 `target` 把候选分组；每组选择“不选”或其某一条实现。
   若候选总数 M ≤ 12，配置数 `∏_g(1+k_g) ≤ 2^M ≤ 4096`（因 `1+k ≤ 2^k`），
   穷举在毫秒级完成，得到的是**全局最优**而非启发式结果。
2. **配置合法性流水线**：
   - 公开输出要求的结果目标必须有被选实现（根输入除外）；
   - 依赖闭合：每个 `refs` 必须解析到根名或某个被选目标；
   - Kahn 拓扑排序（就绪节点按候选编号用堆取最小，保证确定性）；自环/环配置计入
     `configs_cyclic` 并丢弃；
   - 整数符号执行 + 契约核对（输出系数等式、所有未声明槽为零）。
3. **代价**：`cost_rotations = Σ 被选 rotate 产生式.rotation_count`（每个 rotate 步
   应用一个授权钥，计 1；mask/add 计 0）。每个目标在一个配置中只选一个实现、
   拓扑执行一次，因此被多个下游步骤共享的中间项（及其轮换）天然只计一次。
4. **选择规则**：所有合法计划按 `(轮换次数, 步骤数, 执行 id 序列)` 升序排序，
   取首个；轮换数是题面唯一优化目标，后两项仅用于确定性与精简 tie-break。
5. **正确性双保险**：符号核对保证计划对**任意**整数输入成立；合成明文复算验证
   执行序列与约定数值一致。另有一个写在测试里的**独立子集穷举搜索**
   （不同枚举路径 + 独立 DFS 拓扑）对拍规划器的最优代价。

---

## 5. 验证范围与实测证据

运行环境：macOS（Darwin 27）、`python3` = **Python 3.11.6**（`/usr/local/bin/python3`）、
纯标准库。最近一次完整执行（原始日志见 `test_run.log`）：

```
$ python3 -m unittest discover -s tests -v
...
Ran 51 tests in 1.368s
OK
```

5 个测试文件、51 个测试方法全部通过（日志中 51 行 `... ok`，无 failure/error/skip）：

- `tests/test_symbolic_executor.py`（7）：旋转方向约定（正移使值流向更高槽、
  模环恒等、负移）、符号置换与具体置换逐槽一致、掩码置零、系数相加、
  符号执行与契约、明文核对接受/拒绝、明文长度校验、底层具体算子。
- `tests/test_planner_scenarios.py`（12）：
  - **正常场景 group-sum-n8**：11 候选、2048 配置、唯一合法链、最优轮换 **4**；
    符号系数精确为槽 4 `(1,1,0,...)`、槽 5 `(0,0,1,1,...)`，其余 6 槽为零；
    命名明文 `[10..80]` 复算得 `result[4]=30、result[5]=70`；
    并在 random/group/edge 三类合成明文上全部通过；计划 JSON 可序列化、序列有序。
  - **交错/共享/可选实现场景 shared-alternatives-n4**：1152 配置、6 个合法计划；
    最优轮换 **2**，执行序恰为
    `m_a,m_b,m_c,r_ra_direct,r_rb,add_oa,add_ob`；
    共享轮换 `ra` 被 `add_oa`、`add_ob` 两处引用但只由 `r_ra_direct` 产出一次，
    代价按 2 计（而非按引用计 3）；昂贵双轮换替代 `r_ra_via`、错误实现
    `add_ob_bad`（得 b+c）、死分支 `decoy_dead` 均被排除；明文 `[100,200,300,400]`
    复算 `out_a[2]=300、out_b[2]=400`，其余槽为零。
- `tests/test_boundaries_validation.py`（26）：
  - **边界 N=1 单槽环**：全槽即唯一读槽时无候选空计划代价 0；零和契约下
    两个零代价掩码替代胜过代价 1 的恒等轮换（shift=0 的 rotate 仍计一次轮换），
    确定性 tie-break 选候选序最前者；
  - **候选上限**：恰好 12 条可枚举（4096 配置），13 条抛 `CandidateLimitExceeded`，
    自定义上限生效；
  - **防御性校验**：N≤0、未知轮换钥、shift 与钥不一致、掩码长度/非 0-1、
    引用未定义名、输出槽越界、系数长度不符、同目标同槽重复契约、pid 重复、
    目标名遮蔽根输入、空 outputs、非法 op、JSON 损坏/文件缺失均抛 `PlanSpecError`；
  - **环与顺序**：构造 a↔b 依赖环时规划器不挂起、返回 `ok=False` 且
    `configs_cyclic≥1`；候选列表整体逆序不改变最优代价与所选实现集合，乱序序列
    复算通过；
  - **示例文件与 CLI**：`examples/spec_group_sum.json` 规划代价 4 且复算通过；
    子进程运行 `python3 -m ringplanner.cli demo` 退出码 0 且输出两个最优代价标记；
    `cli plan --out` 写出的 JSON 含 `cost_rotations=4` 与 11 步序列；
    坏规格 CLI 退出码 2 并打印“规格错误”。
- `tests/test_random_properties.py`（3）：40 个随机种子（N=2..8、12 候选、
  含替代/诱饵）每个都规划成功、符号契约独立复算通过、3 份合成明文（含 edge 大整数）
  复算通过；另有 N∈{2,3,5,8} × 6 种子与 feasible 排序首项即最小代价的断言。
- `tests/test_optimality_crosscheck.py`（3）：测试内独立的“产生式子集枚举 +
  自写 DFS 拓扑”搜索与 `plan` 对拍——两个手工场景（4/2）与 18 个随机小规格
  （≤9 候选）最优代价完全一致；全槽恒等契约空计划代价 0；根向量单槽稀疏契约
  在无候选时两种搜索均判定不可行。

端到端演示 `python3 examples/synthetic_demo.py`（原始输出 `demo_run.log`）：
两个内置场景断言通过，并连续验证 20 个随机种子，全部“复算通过”，末行
`全部演示断言通过。`。

> 说明：以上证据均来自本机实际执行；本任务未联网、未使用任何外部真实目标或凭据，
> 也未安装依赖。随机测试使用固定/种子化 `random.Random`，结果可复现。

---

## 6. 目录结构

```
workspace/
├── README.md                     # 本文件
├── test_run.log                   # 题面测试命令的完整 verbose 实测日志
├── demo_run.log                   # examples/synthetic_demo.py 的实测输出
├── ringplanner/                   # 计划生成模块（纯标准库）
│   ├── __init__.py                # 公开 API 导出
│   ├── model.py                   # Spec/Production/... 数据模型 + JSON 校验
│   ├── symbolic.py                # 整数符号向量、符号执行、契约核对
│   ├── executor.py               # 具体明文执行与复算
│   ├── planner.py                # ≤12 候选穷举最优规划 + Plan/PlanResult
│   ├── planner_types.py           # 跨模块类型协议
│   ├── synthetic.py               # 合成明文与随机可解规格生成器
│   ├── scenarios.py              # 两个手工场景
│   └── cli.py                     # `python3 -m ringplanner.cli`
├── examples/
│   ├── spec_group_sum.json       # 示例规格（8 槽分组求和）
│   └── synthetic_demo.py          # 本地合成数据端到端演示脚本
└── tests/
    ├── test_symbolic_executor.py
    ├── test_planner_scenarios.py
    ├── test_boundaries_validation.py
    ├── test_random_properties.py
    └── test_optimality_crosscheck.py
```

## 7. 设计约定与边界说明

- **代价口径**：轮换次数 = 计划中被执行的 `rotate` 产生式条数；每条 rotate 恰好
  应用一个授权钥一次。shift 模 N 为 0 的钥在形式上是恒等置换，但作为一次轮换
  步骤仍计 1 次（优化器在有零代价替代时会自动避开它，见 N=1 零和测试）。
- **系数基**：符号变量固定为规格的 N 个根输入槽 `x_0..x_{N-1}`；任何整数线性和
  （含负系数、大系数）都可精确表示，核对使用 Python 任意精度整数。
- **“其余槽为零”的作用域**：按输出的 `target` 分组，对每个被检查的结果向量，
  除该 target 声明的读槽外全部要求符号零；因此一个计划可以同时产出多个各自只有
  指定槽非零的公开结果向量。
- **无代码执行**：规格与计划都是 JSON 风格纯数据；模块不 `eval/exec` 任何输入，
  CLI 不发起网络请求；校验失败以明确的 `PlanSpecError`/退出码呈现。
- 若未来候选数超过 12，`plan` 默认拒绝（`max_candidate_items` 可显式放宽，但此时
  不再享有题面范围内的穷举保证）。
