# expr_eval — 有理数区间表达式求值器（最小最坏成本读取规划）

面向科学计算平台的输入算子：输入按层给出**越来越窄的有理数闭区间**，读取下一层有确定成本；
在表达式（加法、取最小值、严格大于阈值，多个节点可共用同一输入）上回答布尔阈值问题。
当前区间足以定真/定假即停；精度穷尽仍跨过阈值则返回**未定**。每个输入的下一次精化有若干
已知可能分支及对应成本，实际分支在读取时才揭晓；对小图用精确 minimax 选择**最小最坏总成本**
的下一次读取，并把已读取层级保存在求值器中供后续阈值查询复用。

- 语言：Python 3.11.6（仅使用标准库：`fractions` / `dataclasses` / `unittest` / `random` 等）
- 无第三方依赖、无网络访问、不安装任何包；所有验证均为本地合成数据与离线功能测试。

## 目录结构

```
workspace/
├── expr_eval/                 # 实现包（公开 API 见 __init__.py）
│   ├── intervals.py           # 精确有理数闭区间 Interval 与 + / min 区间运算
│   ├── verdict.py             # Verdict(定真/定假/未定)、decide()、QueryResult、ReadRecord
│   ├── ast.py                 # Expr AST：InputRef/Const/Add/Min/GreaterThan、区间传播
│   ├── refinement.py          # InputSpec / LayerBranch 精化分支树、路径导航、嵌套校验
│   ├── planner.py             # MinimaxPlanner：备忘录递归的精确最小最坏成本规划
│   ├── revealers.py           # Revealer 协议 + Scripted/Random/Adversarial 三种合成揭晓器
│   └── evaluator.py           # Evaluator：有状态查询循环、跨查询层级复用、成本累计
├── tests/                     # tests/test_*.py（unittest，55 个测试方法）
│   ├── test_intervals.py
│   ├── test_decision_and_ast.py
│   ├── test_planner.py
│   ├── test_evaluator.py
│   └── test_synthetic_validation.py   # 独立 oracle + 全世界枚举 + 跨查询复用性质
├── examples/
│   └── synthetic_demo.py      # 可直接运行的合成验证报告（带断言）
└── README.md
```

## 运行方法

在本工作区根目录（含 `expr_eval/` 的目录）执行：

```bash
# 规定的测试命令
python3 -m unittest discover -s tests -v

# 简洁汇总
python3 -m unittest discover -s tests

# 可选：打印人机可读的合成验证报告（内含断言，失败会以非零码退出）
python3 examples/synthetic_demo.py

# 可选：运行 README 快速上手代码（带断言，输出 QUICKSTART OK）
python3 examples/quickstart.py
```

实测结果（本环境 Python 3.11.6，macOS；耗时随机器略有波动）：

```
$ python3 -m unittest discover -s tests
.......................................................
----------------------------------------------------------------------
Ran 55 tests in 0.154s

OK
```

`python3 -m unittest discover -s tests -v` 同样全部 `ok`（55 个测试方法；其中
`test_every_seed` 内含 48 个种子子测试、`test_sequential_queries_extend_paths...`
内含 20 个种子子测试）。`examples/synthetic_demo.py` 输出 `ALL DEMO CHECKS PASSED`。

## 核心语义

### 1. 精确有理数区间与判定边界

区间端点一律用 `fractions.Fraction`（接受 `int`、`"1/3"` 字符串或 `Fraction`；
显式拒绝 `float`，避免 `0.1` 之类的精度问题影响端点相等判定）。

对表达式传播出的闭区间 `[L, U]` 和严格阈值 `t`：

| 条件 | 结论 | 说明 |
|---|---|---|
| `L > t` | `TRUE`（定真） | 所有可能值都严格大于阈值 |
| `U <= t` | `FALSE`（定假） | 所有可能值都不大于阈值；**`t == U`（阈值恰为闭区间上端）直接定假** |
| 其余（`L <= t < U`，含 `L == t`） | `UNKNOWN`（未定） | 区间仍跨过阈值，需继续精化或在穷尽后返回未定 |

特别地：退化点区间 `[t, t]` 对严格 `> t` 也是定假。

区间运算（对闭区间取到的是精确值域包络）：

- 加法：`[a,b] + [c,d] = [a+c, b+d]`
- 最小值：`min([a,b],[c,d]) = [min(a,c), min(b,d)]`，n 元 `min` 折叠。

多个节点共用同一输入（同一 `input_id` 或同一 `InputRef` 对象）时，一次读取更新该输入的
当前区间，所有出现处立即使用新区间；规划器对输入去重，每个输入在一个状态只对应一个读取动作。

### 2. 精化分支模型

每个输入是一棵有限的分支树：

- `InputSpec(id, initial=(lo, hi), branches=[...])`：`initial` 是免费已知的第 0 层区间；
- `LayerBranch(interval=(lo,hi), cost=c, children=[...])`：读取下一层时**可能揭晓的一个分支**，
  携带该分支区间与对应成本；`children` 是该分支揭晓后、再下一层的条件分支（树深即层数，
  兄弟节点即同一层的若干可能分支）。
- 构造时递归校验平台不变量：每个分支区间必须是父区间的严格更窄闭子区间
  （包含且不相等），否则抛 `ValueError`。

实际揭晓不在库内伪造：`Evaluator.query(..., revealer=...)` 注入揭晓器。内置三种离线实现：

- `ScriptedRevealer({input_id: [分支下标, ...]})`：按输入排队的确定性脚本，用于边界/交错复现；
- `RandomRevealer(seed=...)`：可复现的 seeded 随机揭晓，用于性质检查；
- `AdversarialRevealer(planner, expr, threshold, paths_provider)`：选择使 minimax 最坏总成本
  最大的分支，用于端到端验证“最坏情况确实达到规划值”。
- 也可传任意可调用对象 `revealer(input_id, branches) -> int` 或实现
  `reveal(input_id, branches) -> int` 的对象。接真实平台时由调用方把平台返回的实际分支下标
  接进来即可；本库不发起任何外部调用。

### 3. 最小最坏总成本规划（精确 minimax）

状态 = 每个相关输入已揭示的树路径（空路径表示初始层）。设 `W(s)` 为状态 `s` 下的最优
最小最坏未来成本：

```
W(s) = 0                                                 若查询已判定（定真/定假）
W(s) = 0                                                 若仍未定但所有相关输入均无分支（精度穷尽）
W(s) = min_a  max_j ( cost(a,j) + W(s(a,j)) )            否则
```

其中 `a` 是“读取某个仍有分支的相关输入”的动作，`j` 是该读取的一个可能分支。
`plan()` 返回全部动作按 `(最坏成本, input_id)` 排序的评分与最优动作（平局按输入 id
字典序，保证确定性）。图小、路径只增不减且树有限，记忆化递归精确终止。

执行循环在每个状态都重新调用规划器并采用其推荐动作；揭晓分支后更新路径与成本，重新传播、
判定，直到定真/定假或无读取可用（此时返回 `UNKNOWN`）。`QueryResult.planned_worst_case_cost`
记录本次查询开始时的 minimax 值。

### 4. 跨查询复用

`Evaluator` 持有 `paths_map()` / `snapshot()` / `interval_of(id)` 状态并在多次 `query`
之间持久化已读层级：后续阈值查询（可换阈值、可换共享同一输入的表达式）从保存路径继续，
不会为已读层再次付费；`total_cost` 累计所有查询的新读取成本，`reset()` 可清空。

## 公开 API（快速上手）

完整可运行且带断言的版本见 `examples/quickstart.py`（`python3 examples/quickstart.py`
输出 `QUICKSTART OK`）。下面是等价的核心用法：

```python
from fractions import Fraction
from expr_eval import (
    InputSpec, LayerBranch, Evaluator, MinimaxPlanner,
    ScriptedRevealer, Verdict,
    input_ref, constant, add, min_expr, gt,
)

# 1) 定义一个输入：初始 [0,10]；下一层两个可能分支，成本分别为 1 和 2
x = InputSpec("x", (0, 10), [
    LayerBranch((4, 6), cost=1),   # 揭晓后仍跨过阈值 5 -> 未定（叶子）
    LayerBranch((6, 8), cost=2),   # 完全在 5 之上 -> 定真
])

# 2) 只看规划：当前状态下最小最坏总成本的下一次读取（唯一候选 x，W=max(1,2)=2）
plan = Evaluator([x]).plan_next(input_ref("x"), 5)
plan.action            # "x"
plan.worst_case_cost   # Fraction(2, 1)
[(b.index, b.total_worst_cost) for b in plan.chosen.branches]
# [(0, Fraction(1, 1)), (1, Fraction(2, 1))]

# 3) 执行一次查询，用脚本指定实际揭晓的分支（下标 1 -> [6,8] -> 定真）
ev = Evaluator([x])
result = ev.query(input_ref("x"), 5,
                  revealer=ScriptedRevealer({"x": [1]}))
result.verdict         # Verdict.TRUE；result.boolean is True
result.cost            # Fraction(2, 1)
result.reads           # (ReadRecord(step=1, input_id='x', branch_index=1, ...),)
result.summary()       # 人类可读报告

# 4) 题面边界：阈值恰等于“初始”区间上端 -> 直接定假，零读取、无需 revealer
Evaluator([x]).query(input_ref("x"), 10).verdict          # Verdict.FALSE

# 5) 表达式：加法 + 最小值 + 共享输入（也可用 + 运算符拼接）；查询节点可直接传入
expr = add(input_ref("x"), min_expr(input_ref("x"), constant(0)))
query_node = gt(expr, Fraction("1/2"))                     # ev.query(query_node)

# 6) 多输入交错选择：规划器给出按 (最坏成本, id) 排序的候选动作
#    y 的每个分支都便宜且能把 x+y 压到阈值 10 以下，故 y(W=3) 优于 x(W=53)
xa = InputSpec("x", (0, 6), [LayerBranch((0, 4), cost=1),
                             LayerBranch((5, 6), cost=50)])
ya = InputSpec("y", (0, 6), [LayerBranch((0, 4), cost=1),
                             LayerBranch((1, 4), cost=3)])
expr2 = add(input_ref("x"), input_ref("y"))
[ (a.input_id, str(a.worst_case_cost))
  for a in MinimaxPlanner([xa, ya]).plan(expr2, 10).actions ]
# [('y', '3'), ('x', '53')]；Evaluator 循环中每个状态都会自动执行该最优策略

# 7) 跨查询复用（同一 Evaluator 保存已读层级）：
ev_reuse = Evaluator([x])
ev_reuse.query(input_ref("x"), 5, revealer=ScriptedRevealer({"x": [0]}))
#   第一次读取 x 分支 0 -> 保存区间 [4,6]，结果未定，花费 1
ev_reuse.query(input_ref("x"), 6)
#   新阈值 6 恰等于保存区间 [4,6] 的上端 -> 直接定假，0 次新读取；total_cost 仍为 1
```

主要导出符号（完整列表见 `expr_eval/__init__.py` 的 `__all__`）：

- 区间：`Interval`（`.lo/.hi/.width/.contains`、`Interval.point`、`Interval.coerce`）、
  `add_intervals`、`min_intervals`、`to_fraction`
- AST：`Expr`、`InputRef`、`Const`、`Add`、`Min`、`GreaterThan`、
  构造器 `input_ref / constant / add / min_expr / gt`、`collect_input_ids`、`propagate`
- 精化模型：`InputSpec`、`LayerBranch`、`branches_at`、`interval_at`、`coerce_branch`
- 判定与结果：`Verdict.TRUE/FALSE/UNKNOWN`（`.chinese` 为 定真/定假/未定，`.boolean`
  为 `True/False/None`）、`decide(interval, threshold)`、`ReadRecord`、`QueryResult`
- 规划：`MinimaxPlanner.plan(expr, threshold, paths=None) -> NextReadPlan`
  （`NextReadPlan.action / worst_case_cost / actions / chosen`，
  `ActionScore.input_id/worst_case_cost/branches`，`BranchScore...`）、
  `MinimaxPlanner.best_branch_index(...)`
- 执行与揭晓：`Evaluator(inputs)` 的 `query/evaluate/ask`、`plan_next`、
  `paths_map/snapshot/interval_of/reset/total_cost`；
  `ScriptedRevealer`、`RandomRevealer`、`AdversarialRevealer`、`Revealer` 协议、
  `select_branch`

## 验证范围（全部基于实际执行与断言）

测试与演示只使用合成输入和本地离线功能测试，不接触真实账户/设备/外部系统，不生成或运行
任何攻击、漏洞利用或绕过内容。已实际执行并通过的检查包括：

1. **区间与判定边界**（`tests/test_intervals.py`、`tests/test_decision_and_ast.py`）：
   有理数精确性、拒绝 float、非法区间；加法/min 区间公式；阈值等于上端（整数与分数）
   直接定假、等于下端仍未定、退化点相等定假、严格在上方定真、跨阈值未定；常量表达式
   `1+2 > 3` 等号边界。
2. **AST 与共享**：n 元 `add/min`、`+` 语法糖、DAG 同一 `input_id` 在表达式多处出现时
   一次读取驱动全部出现、未知输入报错。
3. **规划器手算用例**（`tests/test_planner.py`，期望值为手工推导的 `Fraction`）：
   单输入分支总分 `[1,2]`、W=2；双输入“便宜安全 y（W=3）优于昂贵 x（W=53）”；
   同分按 id 字典序（W=4，选 `a`）；两层嵌套自适应（根选 x、W=101；揭示 x0 后改选
   深层 x、W=100；到叶子后回退 y；双叶子跨阈值无动作返回 UNKNOWN）；嵌套不变量校验。
4. **端到端执行**（`tests/test_evaluator.py`）：
   - 上端相等零读取定假且不触发 revealer；`GreaterThan` 节点直接查询；
   - 单输入两个脚本世界分别得到 UNKNOWN(cost 1, [4,6]) 与 TRUE(cost 2, [6,8])；
   - 双输入场景脚本世界与 `AdversarialRevealer` 端到端成本**恰等于**规划 W=3；
   - 嵌套交错脚本的精确读取序列 `x(根,0) → x(子层,1) → y(1)`、最终区间 `[9,11]`、
     UNKNOWN、cost 3；对抗路径 `x0(cost1) → x00(cost100)` 成本 101 等于规划 W 并定假；
   - 跨查询复用：已存 `[4,6]` 上第二次查询零读取；新阈值等于保存区间上端直接定假；
     跨不同表达式共享 x 时只读取 y 且 x 路径保持；`total_cost` 正确累计；`reset`；
   - 表达式内共享输入只产生一个读取动作且两处同时收窄；20 个 seeded 随机揭晓冒烟；
   - 错误路径：未知输入、需要读取但未给 revealer、脚本下标越界、脚本耗尽、
     非法 revealer 类型、空规格、可调用 revealer 适配。
5. **大规模合成交叉验证**（`tests/test_synthetic_validation.py`）：
   固定种子生成合法的 1–3 输入、最多两层分支树、有理数/整数成本与多档阈值的小图
   （测试套件 68 个种子图 + 演示 24 个新种子图，共 92 图；枚举 215 个完整揭晓世界）。
   对每张图：(a) 库规划器与**独立编写的 minimax oracle** 的动作和 W 完全一致；
   (b) 枚举所有根到叶揭晓世界并真实运行 `Evaluator`，断言每个结果与最终区间判定一致、
   成本等于记录之和，且**所有世界中的最大实际成本恰好等于规划 W**（证明自适应策略的
   最坏成本保证）；(c) 对抗揭晓器单次运行成本恰好等于 W；(d) 连续两次阈值查询后路径只
   扩展不回退、成本累加、保存状态处规划与 oracle 一致，且第三次以当前区间上端为阈值时
   零读取定假。

复核方式：上述 `python3 -m unittest discover -s tests -v` 与
`python3 examples/synthetic_demo.py` 均已在本工作区实际运行通过；若环境或代码变动，
请重新执行这两条命令并以其真实输出为准。

## 设计边界与说明

- 区间传播是标准区间算术：对独立区间运算给出精确值域；对共享子表达式的相关情形给出
  **可靠包络**（不会把“可定真/定假”误判为相反结论；可能在强相关时比精确相关值域更宽，
  此时按题面继续精化或返回未定）。题面的判定模型本身即基于逐层区间，故这与题意一致。
- 规划求解的是“按题面规则必须读到判定或精度穷尽”前提下的最小最坏总成本；不提供
  “主动放弃并返回未定”的动作（题面规定穷尽精度才返回未定）。
- 成本与区间均为精确有理数；若希望成本只用整数，传 `int` 即可，求和/比较仍精确。
- 本实现不包含任何网络、凭据或真实目标交互；`Revealer` 是唯一的“实际分支揭晓”接缝，
  便于把平台读取结果以合成或真实（由调用方负责的）方式接入。
