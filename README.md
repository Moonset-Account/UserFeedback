# verification_strategy — 客服核身核验挑战策略生成库

面向题面的离线 Python 3.11 实现：在若干种**已获准使用**的核验挑战中，为一组候选身份生成**可逐步执行的自适应核验策略**；先保证所有允许的回执情况都能完成核身，再在可行策略中选择**最小最坏总成本**。若不存在这样的策略，则返回一条**无法在余下轮数内区分的复查分支**（挑战 + 回执序列 + 终点候选集），核验员可沿该分支人工复查。

本库只处理本地合成/调用方提供的数据，不连接任何真实账户、设备或外部系统，也不包含任何攻击、利用或绕过逻辑。

## 1. 题面语义与建模约定

| 题面要素 | 本库模型 |
| --- | --- |
| 候选身份 | `candidate_id`（任意可哈希值，测试用字符串/整数） |
| 每项挑战上候选可能给出的有限回答集合 | `candidates[cid][qid]`：单个回答，或有限回答集合（`set/frozenset/list/tuple`）；字符串按**一个回答**处理，不会拆成字符 |
| 每项成本 | `challenges[qid] = 非负数字成本`，或 `Challenge(id, cost)`；整数成本在结果中保持整数 |
| 本次最多轮数 | `max_rounds`：一次会话最多发起的挑战数（收到 `UNAVAILABLE` 回执也计一轮） |
| 每项最多使用一次 | 状态中的已用挑战位掩码；任何路径上同一挑战不重复 |
| 唯一候选才可确认 | 决策树叶节点 `confirm=<唯一候选>`；根节点只有一个候选时立即确认、成本为 0 |
| 挑战临时不可用，回执不能排除任何人 | 专用回执 `UNAVAILABLE`：候选集**不变**，但消耗一轮、该挑战标记已用 |
| 所有允许情况都要完成 | DP 对每个回答分支与不可用分支都要求可行 |
| 最小最坏总成本 | `min_q max_回执 (该挑战成本 + 子策略最优最坏成本)` 的极小极大递推 |
| 返回策略或不可区分分支 | 可行 → `Strategy` 决策树；不可行 → `BranchWitness` 复查分支 |

关于"一次会话还可能有一项挑战临时不可用"，默认建模为**每会话最多 1 次** `UNAVAILABLE` 回执（`unavailable_limit=1`），且它可能发生在策略选中的任意挑战上。该参数可配置：

- `unavailable_limit=1`（默认）：至多一次不可用回执，符合题面"一项"；
- `unavailable_limit=0`：不建模不可用回执（纯回答树）；
- `unavailable_limit=None`：每次发起都可能收到不可用回执（悲观模式；由于每项挑战最多一次，内部按挑战数封顶）。

成本约定：挑战一旦发起即计入该挑战成本，包括收到 `UNAVAILABLE` 的路径（`charge_unavailable=True` 默认）；若业务上不可用尝试不计费，可设 `charge_unavailable=False`。

> 说明：在默认"至多一次不可用、且可能落在任意一步"的语义下，若某歧义节点只剩 1 轮且不可用额度尚未使用，则该节点必然不可行——最后一轮若收到不可用回执将无法区分。这正是题面要求覆盖的边界与交错情况，测试中有专门断言（`tests/test_unavailable_interleaving.py`、`tests/test_boundaries_errors.py`）。

## 2. 目录结构

```
workspace/
├── verification_strategy/        # 库包（仅依赖 Python 标准库）
│   ├── __init__.py               # 公开 API 汇总导出
│   ├── model.py                  # 数据模型：Problem/Strategy/DecisionNode/Witness/Step/异常
│   ├── solver.py                 # 输入校验、掩码编译、记忆化极小极大 DP、树与复查分支重建
│   ├── executor.py               # VerificationSession 逐步执行器与 execute()
│   ├── validate.py                # validate_strategy() 对交付树做穷举独立复核
│   ├── serialize.py              # Strategy <-> dict/JSON 往返（保留回执类型）
│   ├── demo.py                   # 两个合成场景的可运行演示
│   └── __main__.py               # python3 -m verification_strategy
├── tests/
│   ├── _helpers.py              # 测试工具 + 独立 frozenset 参考求解器 + 原始数据回放
│   ├── test_core.py              # 正常场景、成本最优、自适应分组、确定性、可行性优先判定
│   ├── test_unavailable_interleaving.py  # UNAVAILABLE 语义、预算模式、N-U-N 交错路径、端到端模拟
│   ├── test_boundaries_errors.py # 轮数边界、恰好/差一轮、一次性约束、多回答、输入校验
│   ├── test_executor_serialization.py    # 会话执行、异常回执、JSON 往返
│   └── test_reference_crosscheck.py      # 800 组种子随机实例与独立参考解交叉验证
└── README.md
```

## 3. 运行方法

环境：Python 3.11.6（开发与实测版本），**无第三方依赖、无需联网、无需安装**。

在工作区根目录执行题面指定命令：

```bash
python3 -m unittest discover -s tests -v
```

运行合成演示（可行的容错策略 + 不可行复查分支，打印完整策略树与全部回执路径成本）：

```bash
python3 -m verification_strategy
```

仅运行某个测试模块：

```bash
python3 -m unittest tests.test_core -v
```

## 4. 公开 API

### 4.1 生成策略（主入口）

```python
from verification_strategy import VerificationProblem, solve, Strategy, BranchWitness

problem = VerificationProblem(
    candidates={
        "alice": {"q_device": {"dev-alice"}, "q_pin": {"pin-alice"}},
        "bob":   {"q_device": {"dev-bob"},   "q_pin": {"pin-bob"}},
    },
    challenges={"q_device": 1, "q_pin": 2},   # qid -> 成本；也可传 Challenge(id, cost)
    max_rounds=2,
    unavailable_limit=1,     # 0 关闭 / 1 默认至多一次 / None 每次都可能不可用
    charge_unavailable=True,  # 不可用回执路径是否仍计该挑战成本
    name="demo",
)

outcome = solve(problem)            # -> Strategy | BranchWitness
if isinstance(outcome, Strategy):
    print(outcome.describe())       # 可读的逐步策略树
    print(outcome.worst_case_cost)  # 最小最坏总成本
    print(outcome.worst_case_rounds)
else:
    print(outcome.describe())       # 复查分支：steps / candidates / rounds_remaining / reason
```

其他入口：

- `generate_strategy(candidates, challenges, max_rounds, **kwargs)`：从普通映射直接构造并求解的便捷函数。
- `build_strategy(problem) -> Strategy`：不可行时抛 `InfeasibleVerification`（其 `.witness` 为 `BranchWitness`）。
- `solve_verification`：`solve` 的别名。

### 4.2 策略树与逐步执行

```python
from verification_strategy import VerificationSession, execute, UNAVAILABLE

# 交互式逐步执行（回执由调用方/合成数据源提供，库本身不发起任何外部调用）
session = VerificationSession(strategy)
while not session.finished:
    qid = session.current_challenge()          # 下一步该问的挑战
    receipt = obtain_receipt(qid)              # 业务侧取得回答或 UNAVAILABLE
    session.respond(receipt)                   # 沿分支前进；非法回执抛 UnknownReceiptError
print(session.confirmed_identity)              # 唯一候选 id

# 或给定完整回执序列一次性回放
result = execute(strategy, ["dev-alice"])      # ExecutionOutcome(ok, confirmed_identity, history, ...)
result = execute(strategy, [UNAVAILABLE, "pin-alice"])
```

`DecisionNode` 主要属性：`challenge`（内部节点待问挑战；叶节点为 `None`）、`confirm`（叶节点确认的候选）、`candidates`（到达该节点仍一致的候选 id，按输入顺序）、`outcomes`（`回执 -> 子节点` 映射；不可用分支的键为单例 `UNAVAILABLE`，字符串 `"@verification/unavailable"` 也可作为别名）。

`Strategy` 还提供：

- `iter_transcripts()`：枚举所有允许的根→叶路径，得到 `Transcript(steps, confirmation, cost, rounds)`；
- `path_cost(steps)`：按挑战成本计算路径总成本（遵守 `charge_unavailable`）；
- `describe()`：缩进的人类可读策略计划。

### 4.3 不可行复查分支

```python
witness.steps             # tuple[Step(challenge, receipt), ...]，按执行顺序
witness.candidates        # 终点仍无法区分的候选 id（≥2）
witness.rounds_remaining  # 终点剩余轮数
witness.challenges_used   # 路径上已用挑战
witness.reason            # 人类可读原因（轮数耗尽 / 挑战用尽 / 无覆盖策略）
witness.describe()        # 可直接交给核验员的复查说明
```

### 4.4 复核与序列化

```python
from verification_strategy import validate_strategy, strategy_to_json, strategy_from_json

report = validate_strategy(problem, strategy)
report.assert_ok()        # 穷举检查分支完整性、唯一确认、一次性、轮数、成本/轮数与上报值一致
print(report.transcript_count, report.max_cost, report.max_rounds, report.errors)

text = strategy_to_json(strategy)          # 类型化回执编码，可落盘作为复查产物
restored = strategy_from_json(text)        # 往返后可继续用 VerificationSession 执行
```

异常类型：`VerificationError`（基类）、`ProblemValidationError`（输入非法）、`UnknownReceiptError`（策略节点不接受该回执）、`SessionAlreadyFinishedError`（确认后继续应答）、`InfeasibleVerification`（`build_strategy` 专用）。

## 5. 算法与复杂度

- **状态**：`(候选位掩码 C, 已用挑战位掩码 U, 剩余轮数 r, 已发生不可用次数 u)`。候选数 `n`、挑战数 `m`，答案分支在编译期预计算为 `(回执, 候选掩码)` 组。
- **递推**：
  1. `popcount(C)==1` → 确认叶，额外成本 0；
  2. `r==0` 或 `U==全挑战` 且仍多候选 → 不可行，并记录一条确定性失败路径；
  3. 对每个未用挑战 `q`：枚举所有在当前候选集上可达的回答回执子状态，以及（若额度允许）`UNAVAILABLE` 子状态（`C` 不变、`u+1`）；全部子状态可行则 `q` 可行，其最坏成本为各分支 `(本步成本 + 子状态最优最坏成本)` 的最大值；
  4. 在可行挑战中取 `(最坏成本, 最坏轮数, 挑战输入序号)` 字典序最小者——成本即题面目标，后两者仅用于确定性并列破除与报告。
- 转移每步都置位一个挑战并递减一轮，状态图为 DAG，记忆化结果同时用于重建策略树；不可行时沿首次失败分支拼接出完整 `BranchWitness`。
- 复杂度上界约为 `O(2^n · 2^m · R · b · m · A)`（`b` 为不可用额度，`A` 为单挑战最大回答数），实际可达状态由回答分组剪枝显著缩小；测试规模（`n,m ≤ 6`、800 组随机实例）下整套 39 个测试运行约 0.17–0.23 秒。

## 6. 验证范围与实测证据

所有验证均使用**本地合成数据**与普通功能测试，离线运行，不接触真实账户/设备/网络。

执行 `python3 -m unittest discover -s tests -v` 的实测结果：

```
Ran 39 tests in 0.170s
OK
[crosscheck] 800 random instances: 126 feasible, 674 infeasible,
all matched the independent reference and passed validation.
```

覆盖的场景类别：

1. **正常场景**：单候选零轮立即确认；单挑战双候选；多挑战中选择更便宜的完全拆分挑战；三候选自适应分组的极小极大成本（手工核算最优最坏成本 = 5）；零成本挑战；`Challenge` 对象与 `generate_strategy` 入口；结果确定性（两次求解 JSON 一致）。
2. **不可用回执**：`UNAVAILABLE` 分支候选集不变、消耗轮次与挑战、默认每会话至多一次（其子树不再含不可用分支）；`unavailable_limit=0` 时树中无该分支；悲观 `None` 模式下全不可用路径导致不可行并给出全 `UNAVAILABLE` 复查链；构造并断言最优树中存在 `正常回答 → UNAVAILABLE → 正常回答`（`N-U-N`）交错路径且逐步执行确认正确候选；用合成"来电者应答器"对每个候选模拟首次挑战不可用后的恢复。
3. **边界**：`max_rounds=0` 多候选返回空路径见证；链式区分实例在 `R=1` 不可行（见证路径 `q1->g1` 终点为 `{c1,c2}`、剩余 0 轮）而 `R=2` 可行；所有候选回答完全相同 → 不可行且复查路径用尽两个挑战；每条路径挑战不重复且不超过轮数；候选多回答集合（含 list 形式、跨分支共享候选的重叠分支）；整数回答/浮点成本。
4. **输入与执行**：空候选/空挑战/负轮数/非法或负成本/缺失回答集/空回答集/不可哈希回答/`Challenge.id` 不匹配均抛 `ProblemValidationError`；`build_strategy` 抛 `InfeasibleVerification` 并携带见证；未知回执、确认后再应答抛对应异常；不完整回执序列返回 `complete=False`；JSON/dict 往返（含 `UNAVAILABLE` 与整数成本类型）后策略仍可执行且通过复核；`describe()` 可读。
5. **独立交叉验证**：`tests/_helpers.py` 用 `frozenset` 状态另行实现了一个简单参考极小极大求解器，与位掩码 DP 在 800 组种子随机实例（`n,m ∈ [1,6]`、回答域 1–3、随机非空回答子集、成本 0–5、`R ∈ [0,m+1]`、不可用额度 `{0,1,2,None}`）上的**可行性与最优最坏成本完全一致**；每个可行交付树还经过 `validate_strategy` 穷举复核，并逐条回放全部 transcript，断言终点候选恰为确认身份、成本/轮数一致、挑战不重复、轮数不超限；每个不可行结果的见证路径都用原始回答数据独立回放，终点候选集与上报一致。

此外，开发过程中还以临时脚本对 1500 组更大随机实例做过同样的双实现交叉验证（零分歧），脚本已删除；仓库内可复现的是上述 800 组种子测试（种子固定为 `20261206`）。

## 7. 设计边界与后续可扩展点

- 回答值需可哈希；建议使用字符串/整数。保留回执码 `"@verification/unavailable"` 不应用作真实回答。
- 当前目标为**最坏总成本最小**（题面明确要求）；轮数仅作为硬约束与并列破除项，不参与成本目标。
- 若未来需要把"某一指定挑战预先已知不可用"作为输入，可在 `VerificationProblem` 上扩展字段并在编译期把该挑战的首步回执固定为 `UNAVAILABLE`；现有树/执行器/见证机制无需改动。
