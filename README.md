# call_eval — 值班呼叫方案的离线精确评估库

用 Python 3.11（仅标准库）实现题面要求的离线评估：给定小组成员、每人可担任的角色、
每轮联系人、“无回执才触发”的备用路径、以及影响多个呼叫且概率独立、贯穿整次事件的
共享故障开关，**精确计算在第 0…10 分钟每个分钟刻度之前/之时，已经凑齐两名不同人员
（分别覆盖所要求的两个角色：一位主责、一位独立复核）的累计概率**。所有概率都用
`fractions.Fraction` 精确表示，不做蒙特卡洛近似作为结论（蒙特卡洛仅用于交叉验证）。

本仓库全部输入均为本地合成数据；不联网、不访问真实账户/设备、不安装任何依赖、
不生成或运行任何攻击/利用代码。

---

## 1. 运行方法

环境：Python 3.11.6（`python3 --version` 实测为 3.11.6），无需第三方依赖。

```bash
# 题面指定的测试命令（在仓库根目录执行）
python3 -m unittest discover -s tests -v
```

实测结果（完整逐用例日志见 `validation/unittest-output.txt`，含全部 54 条
`... ok` 记录；运行耗时随机器负载略有变化）：

```
Ran 54 tests ...

OK
```

54 个测试全部通过，覆盖 6 个测试文件：

| 文件 | 覆盖内容 |
|---|---|
| `tests/test_01_model.py` | 有理数解析、离散延迟分布校验、成员/角色、开关与选择器、轮次/备用路径、输入校验 |
| `tests/test_02_hand_computed.py` | 零延迟/固定延迟基线、角色槽匹配、同一人双角色不算两人、重复拨号、分钟 10 边界、开关有理数精确乘积、开关跨轮次持久、整轮选择器、p=0/1 |
| `tests/test_03_ordering.py` | **回执与升级同分钟先处理回执**的确定性与概率黄金值、触发前后边界、双升级同分钟交错、升级链、开关与升级交互 |
| `tests/test_04_demo_golden.py` | 内置两套方案演示的逐分钟手写黄金曲线，DP 与枚举两引擎完全一致 |
| `tests/test_05_io_cli.py` | JSON 规格读写、十进制 token 精确化、中文键别名、CLI `demo/eval/compare` |
| `tests/test_06_differential.py` | 60 个随机小场景上 DP 与全枚举逐值相等；20 000 次播种蒙特卡洛与精确曲线吻合 |

额外的合成验证脚本（17 项手写断言 + 100 000 次蒙特卡洛交叉验证）：

```bash
python3 scripts/validate_synthetic.py
```

实测输出见 `validation/validate-synthetic-output.txt`：`17/17 checks passed`，
蒙特卡洛各分钟最大绝对偏差 `0.00208`（100 000 样本）。

内置双方案演示（也可 `python3 examples/demo.py`）：

```bash
python3 -m call_eval demo
```

完整实测表格见 `validation/demo-output.txt`（节选见下文第 6 节）。

评估自己的 JSON 规格：

```bash
python3 -m call_eval eval spec.json                 # 评估规格中的全部方案
python3 -m call_eval eval spec.json --plan 方案甲    # 只评估一个方案
python3 -m call_eval eval spec.json --plan 方案甲 --json
python3 -m call_eval compare spec.json --a 方案甲-并行早升级 --b 方案乙-串行错峰
```

---

## 2. 语义模型（题面到可计算语义的约定）

题面是自然语言，以下约定在代码与测试中固定，是本库的可执行规格：

1. **时间是整数分钟**，从呼叫方案开始的 `0` 分钟起算；默认窗口 `horizon=10`
   （“十分钟内”）。结果 `cumulative[t] = P(成功时刻 ≤ t)`，即第 `t` 分钟整分钟
   处理完之后的累计概率；`t` 取 `0…horizon`。需要字面意义的“第 t 分钟之前”时用
   `result.probability_before(t) == cumulative[t-1]`。
2. **共享故障开关**是二元开关：开关 `s` 以给定有理数概率 `fault_probability`
   （如 `"1/3"`、`Fraction(2,5)`）在事件开始时独立抽取一次，状态贯穿整个事件；
   当开关处于故障态时，所有被其 `affects` 选择器命中的呼叫都无法接通。选择器
   `[round_name, contact_id]` 表示“某轮对某人的呼叫”；`[round_name, null]` 表示
   整轮；`["*", "person"]` 表示所有轮次中对该人的呼叫（便于把共享线路接到多个
   方案/多轮呼叫上）。
3. **每人一次延迟抽取**：每位被呼叫者有一个离散延迟分布（非负整数分钟 → 有理概率，
   概率和必须恰为 1）。该人在本次事件中只抽一次，不同人独立。延迟锚定在
   **第一次成功接通其呼叫的分钟** `r`：其回执（回应）时刻为 `r + d`。之后对同一
   人的重复呼叫不重新计时、不重新抽样，也不产生第二份保障。
4. **分钟内处理顺序**（对应题面“回执与升级同分钟时先处理回执”）：
   1. 记录所有在本分钟到期的回执；
   2. 评估所有 `at == t` 的备用/升级轮：仅当被守候的人在第 1 步后仍无回执时才
      触发其备用呼叫（同分钟到达的回执足以压制升级）；
   3. 放置本分钟的普通轮呼叫与已触发备用轮呼叫，按开关状态判定接通，并为首次
      接通者懒抽取延迟；
   4. 记录这些新呼叫中延迟为 0 的回执；随后检查是否已凑齐。
5. **凑齐判定**：两个**不同的人**都已收到回执（`basis="receipt"`，默认），并且
   存在把 `required_roles`（默认 `("primary", "reviewer")`，演示中用中文
   `("主责", "独立复核")`）一一分配给这两个不同人员的匹配（回溯二分匹配，支持一人
   兼多角色时的跨槽分配）。同一人即使持有全部角色、被重复拨打多次，也不能填满两个
   槽位。另提供 `basis="delivery"` 口径：首次成功接通呼叫即视为就位（延迟只影响
   升级时机），用于对照解读。
6. **精确计算**：随机空间 = 开关向量（`2^S`）× 各被呼叫者延迟取值的笛卡尔积，
   每个联合结果权重为相应有理数概率之积。库内提供两个独立的精确实现并互相校验：
   - `evaluate(..., method="enumerate")`：逐联合结果跑确定性分钟内核
     `simulate_world`，最透明的参考实现；
   - `evaluate(..., method="dp")`（默认）：枚举开关向量后，对延迟随机做按分钟的
     聚合状态 DP（状态为每人 `未接通/待回执(时刻)/已回执`，同状态权重合并，
     成功状态立即归档剪枝）。
   两者返回的 `cumulative` 与 `pmf` 在全部测试与 60 个随机场景上逐值相等；
   所有权重之和恰为 `1`（`Fraction`）。

---

## 3. 公开 API

包名 `call_eval`，导入方式 `import call_eval as ce`。

### 3.1 一行式评估与两方案比较

```python
from fractions import Fraction
import call_eval as ce

members = {
    "A": ["主责"],
    "B": ["独立复核"],
    "C": ["主责"],
    "D": ["独立复核"],
}
delays = {
    "A": {"1": "1/2", "3": "1/2"},
    "B": {"0": "1/3", "2": "2/3"},
    "C": {"0": "1"},
    "D": {"1": "1/2", "3": "1/2"},
}
switches = [
    {"id": "S_A", "fault_probability": "1/5", "affects": [["*", "A"]]},
    {"id": "S_C", "fault_probability": "1/4", "affects": [["*", "C"]]},
    {"id": "S_B", "fault_probability": "1/4", "affects": [["*", "B"]]},
    {"id": "S_D", "fault_probability": "1/3", "affects": [["*", "D"]]},
]
plan_a = {
    "name": "方案甲",
    "rounds": [
        {"name": "r1", "at": 0, "contacts": ["A", "B"]},
        {"name": "bA", "at": 2, "contacts": ["C"],
         "backup": {"watch": ["A"]}},
        {"name": "bB", "at": 2, "contacts": ["D"],
         "backup": {"watch": ["B"]}},
    ],
}
plan_b = {
    "name": "方案乙",
    "rounds": [
        {"name": "r1", "at": 0, "contacts": ["A"]},
        {"name": "bA", "at": 1, "contacts": ["C"],
         "backup": {"watch": ["A"]}},
        {"name": "r2", "at": 3, "contacts": ["B"]},
        {"name": "bB", "at": 5, "contacts": ["D"],
         "backup": {"watch": ["B"]}},
    ],
}

result = ce.evaluate_plan(
    plan_a, members, delays, switches,
    horizon=10,
    required_roles=["主责", "独立复核"],
    method="dp",          # 或 "enumerate"
)
result.cumulative[2]      # Fraction(51, 80)
result.cumulative[10]     # Fraction(209, 240)
result.pmf                # 各成功分钟的精确质量 + {"none": ...}
result.no_success_probability  # Fraction(31, 240)
result.table()            # 可直接打印的精确分数/小数/百分比表
result.to_dict()          # JSON 安全（Fraction 转为 "209/240" 字符串）
result.float_curve()      # [(minute, float), ...]，分钟 1..horizon
result.probability_before(2)  # P(成功时刻 < 2) == cumulative[1]

comparison = ce.compare_plans(
    plan_a, plan_b,
    members=members, delays=delays, switches=switches,
    horizon=10, required_roles=["主责", "独立复核"],
    name_a="方案甲", name_b="方案乙",
)
comparison.delta[2]            # cumulative_A[2] - cumulative_B[2] == 51/80
comparison.winner_at_horizon() # "tie"（本演示两方案第 10 分钟均为 209/240）
comparison.table()
```

`evaluate_plan` / `compare_plans` 的 `plan` 参数接受：方案 dict、
`ce.Plan` 对象、或 `list[ce.Round]`；`members` 接受 `{id: [角色...]}` 或
`{id: ce.Member}`；`delays` 接受 `{id: {分钟: 概率}}`（概率可用 `"1/3"`、
`Fraction`、int；分钟键也允许 `"0"` 这样的字符串）或 `ce.DelayDistribution`；
`switches` 接受 dict 或 `ce.Switch`。还可用 `default_delay` 给未单列延迟的
被呼叫者提供统一分布。

### 3.2 显式领域对象与确定性内核

```python
member = ce.Member.create("A", ["主责"])
dist = ce.DelayDistribution({1: "1/2", 3: "1/2"})
dist2 = ce.DelayDistribution.from_weights({1: 1, 2: 2})  # 整数相对权重
switch = ce.Switch.create("S1", "1/3", affects=[("r1", "A"), ("r2", None)])
round_ = ce.Round.create("r1", at=0, contacts=["A", "B"])
backup = ce.Round.create("b1", at=3, contacts=["C"],
                         backup=ce.BackupTrigger.create(watch=["A"]))
plan = ce.Plan.create("p", [round_, backup])
scenario = ce.build_scenario(plan, {"A": member, ...}, {"A": dist, ...}, [switch],
                             horizon=10, required_roles=("主责", "独立复核"))

# 固定开关状态与每人延迟抽取，跑一次确定性事件（用于排查/测试边界）
success_minute = ce.simulate_world(
    scenario,
    tripped={"S1": False},          # 缺失的开关 id 视为正常
    delay_draws={"A": 1, "B": 0, "C": 0},
)  # 返回首个凑齐分钟 int，或 None（窗口内未凑齐）

result = ce.evaluate(scenario, method="dp")   # 或 ce.evaluate_exhaustive(scenario)
```

### 3.3 JSON 规格与 CLI

`ce.load_spec("spec.json")` → `ce.Spec`（含 `.members/.delays/.switches/.plans`
与 `.scenario(plan_name=None)`）；`ce.spec_from_dict(data)` 直接从 dict 构造。
JSON 中概率推荐写有理数字符串（`"1/3"`、`"0.25"`）；裸小数 token 会按其文本
经 `Fraction` 精确解析，不经过二进制 float。

规格顶层键：`horizon`（默认 10）、`required_roles`（默认 `["primary","reviewer"]`，
中文场景请显式写 `["主责","独立复核"]`）、`members`（对象或列表）、
`delays`（按人）、`default_delay`、`switches`、`plans`（多方案）或顶层
`rounds`（单方案）。轮次键：`name/id`、`at/minute`（缺省按列表序号）、
`contacts/联系人`、`backup: {watch: [...], after_round: "r1"}`；
也可用顶层 `backup_paths`。加载器同时接受少量中文键别名（`时间窗/目标角色/
默认延迟/故障概率/联系人/分钟` 等），见 `call_eval/io.py`。

内置合成演示可直接用代码获取：`ce.demo_spec()`、`ce.demo_comparison()`、
`ce.demo_text()`；其规格即 `ce.DEMO_SPEC`，也是 `tests/test_04_demo_golden.py`
的黄金数据来源。

### 3.4 结果对象

- `EvaluationResult.cumulative: dict[int, Fraction]`：分钟 0…horizon 的累计概率；
- `EvaluationResult.pmf: dict[int | "none", Fraction]`：恰在某分钟凑齐的质量，
  `"none"` 为窗口内未凑齐；
- `EvaluationResult.no_success_probability`、`.success_probability`（= `cumulative[horizon]`）、
  `.total_weight`（应为 1）、`.outcome_count`、`.method`；
- `.curve(first_minute=1)`、`.float_curve()`、`.table()`、`.to_dict()`；
- `Comparison` 额外提供 `.delta`（A−B 逐分钟 `Fraction`）、`.winner_at_horizon()`、
  `.table()`、`.to_dict()`。

---

## 4. 目录结构

```
workspace/
├── README.md                  # 本文件
├── solution.py                # 顶层便捷门面：re-export 全部公开 API，可直接 python3 solution.py
├── pyproject.toml             # 元数据；无第三方依赖
├── call_eval/                # 评估库（仅标准库）
│   ├── __init__.py           # 公开 API 导出
│   ├── model.py              # 概率/延迟/成员/开关/轮次/备用路径/场景模型与校验
│   ├── engine.py              # 确定性分钟内核 + 全枚举引擎 + 聚合 DP + 比较
│   ├── io.py                 # dict/JSON 规格加载与结果序列化
│   ├── scenarios.py           # 内置合成双方案演示（含手写黄金值）
│   ├── cli.py                # python3 -m call_eval {demo,eval,compare}
│   └── __main__.py
├── tests/                     # 54 个 unittest（python3 -m unittest discover -s tests -v）
├── examples/demo.py           # 演示脚本
├── scripts/validate_synthetic.py  # 17 项断言 + 100k 样本 MC 交叉验证
└── validation/                 # 实测日志（unittest / demo / 验证脚本输出）
```

---

## 5. 验证范围与实测证据

所有验证均为**本地、离线、合成数据**，不涉及真实人员、账户或外部系统。

- **正常场景**：零延迟两人第 0 分钟凑齐（`C(0)=1`）；固定延迟按
  `max(首次接通+各自延迟)` 得到凑齐分钟；角色槽按标签匹配、与联系人顺序无关；
  内置双方案演示的完整逐分钟精确曲线（DP 与全枚举一致，并与手写推导一致）。
- **题面边界**：延迟恰好等于 10 在窗口内计入、延迟 11 不计；第 10 分钟的呼叫
  零延迟计入；自定义 `horizon=1`；开关概率 `0/1` 的剪枝；概率求和不为 1、
  负延迟、未知成员/轮次/延迟缺失等输入报错。
- **交错与顺序**：
  - 延迟恰好在升级分钟到期时，回执先处理 → 同分钟升级被抑制（概率黄金用例：
    `A` 延迟 `{2:1/2,3:1/2}`、第 2 分钟守候升级呼叫复核人 `B`，实测
    `C(2)=0、C(3)=1/2、P(失败)=1/2`）；
  - 回执早一分钟抑制升级、晚一分钟则触发；
  - 同一分钟两个升级、一个回执到期一个未到期的混合交错；
  - 备用路径链式触发（b1 守候 A→C，b2 守候 C→E）；
  - 共享开关在主路径与备用路径上的故障/健康组合精确聚合
    （实测 `C(0)=1/2、C(2)=3/4、C(10)=3/4、pmf[2]=1/4、none=1/4`）。
- **共享开关持续性与独立性**：同一开关同时保护第 0 分钟与第 2 分钟对 A 的呼叫，
  一次抽取贯穿事件：故障则两次呼叫皆失败，健康则首次接通锚定延迟；实测
  `C(1)=C(10)=1/2`（而非“每次呼叫独立”的 `3/4` 或 `8/9`）。两个独立开关
  概率 `1/3`、`1/2` 时成功概率精确为 `(2/3)(1/2)=1/3`。
- **独立性与精确性交叉验证**：60 个带种子随机生成的小场景上，DP 与全枚举的
  `cumulative/pmf` 逐值相等，权重总和恒为 `1`，曲线单调且在 `[0,1]`；
  20 000 次（测试内）与 100 000 次（脚本）播种蒙特卡洛用独立抽样循环调用
  `simulate_world`，与精确曲线最大偏差分别在断言容差 `0.025` 与实测 `0.00208` 内。
- **工程验证**：规定命令 `python3 -m unittest discover -s tests -v` 实测
  `Ran 54 tests ... OK`；CLI 三个子命令与 JSON 往返均有测试。

日志原件：`validation/unittest-output.txt`、
`validation/validate-synthetic-output.txt`、`validation/demo-output.txt`。

### 内置演示的实测曲线（`python3 -m call_eval demo` 节选）

| 分钟 t | 方案甲 C_A(t) | 方案乙 C_B(t) | A−B |
|---:|---:|---:|---:|
| 1 | `1/10` | `0` | `1/10` |
| 2 | `51/80` | `0` | `51/80` |
| 3 | `19/24` | `19/80` | `133/240` |
| 5 | `209/240` | `57/80` | `19/120` |
| 6 | `209/240` | `19/24` | `19/240` |
| 8–10 | `209/240` | `209/240` | `0` |

两方案在第 10 分钟的最终把握相同（`209/240 ≈ 0.8708`，失败质量 `31/240`，
来自主责候选 A/C 的两个共享开关同时故障），但方案甲在所有早期分钟上都更快
（第 2 分钟即 `63.75%`，方案乙为 `0`；第 3 分钟 `79.17%` 对 `23.75%`）。
这正是主管比较两套方案时可直接使用的逐分钟把握曲线。

---

## 6. 复杂度与适用规模

- 全枚举：`O(2^S · ∏|D_p| · M·H)`，其中 `S` 为被方案引用的开关数、
  `|D_p|` 为每人延迟支持集大小、`M` 为呼叫/轮次规模、`H=horizon`。
  适合题面量级（数名成员、少量开关、延迟支持 2–4、十分钟窗口）。
- 默认 DP：开关仍枚举 `2^S`，延迟部分按状态聚合，最坏状态数不超过延迟向量数，
  但相同状态合并、成功即剪枝，通常显著更快；两引擎结果互为精确校验。
- 若输入规模很大（如数十人、延迟支持很多），建议优先使用 DP 并减小延迟支持集；
  本库不引入任何第三方依赖，也不做近似概率结论。

## 7. 合规说明

本仓库只实现题面规定的防御性/评估性概率模型与离线计算，所有验证数据均为本地
合成数据；不包含、也不生成任何攻击、入侵、利用或规避载荷，不发起任何网络访问，
不读取凭据，不安装依赖。
