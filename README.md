# noise_table —— 有限公平随机位驱动的离散噪声表：构造与验收库

隐私导出程序需要用**有限位公平随机数**生成一张离散噪声表。本库把需求
形式化为：给定目标有理分布 `p_i = a_i/D`、最大取位深度 `L`、每类绝对
误差上限 `eps_i`，构造一棵由公平随机位驱动的二叉决策树；叶子要么输出
某个类别，要么表示**整次抽样重试（从根重新开始）**。

优化采用字典序目标：

1. 先满足全部逐类误差 `|P_i - p_i| <= eps_i`（闭区间，等号允许）；
2. 再最小化**计入全部重试之后、每产出一个类别所消耗的期望公平位数**。

所有概率与成本在库内均为 `fractions.Fraction` 精确有理数；小深度下用
确定性轮廓 DP 求**可复算的全局最优成本**，并可用独立暴力枚举交叉核对。

---

## 1. 语义与精确公式

树中深度为 `d` 的叶子在单次尝试中被走到的概率是 `2**-d`。把所有叶子
展开到深度 `L` 的网格（共 `2**L` 个槽），深度 `d` 的叶子占
`u = 2**(L-d)` 个槽。记：

- `n_i`：类别 `i` 的叶子所占网格槽位总数；
- `r`：重试叶所占网格槽位总数；
- `N = sum_i n_i = 2**L - r`：被接受的槽位数；
- `K = sum_leaf d_leaf * 2**(L-d_leaf)`。

Kraft 等式保证 `sum_i n_i + r = 2**L`。重试时整次过程独立重启，重试
不改变各类的相对概率，因此最终输出概率为

```
P_i = (n_i / 2**L) / (N / 2**L) = n_i / N            （精确分数）
```

单次尝试的期望取位数为 `C = K / 2**L`，接受概率为 `A = N / 2**L`，
几何重启的期望尝试次数为 `1/A`，故**计入重试的期望取位成本**为

```
B = C / A = K / N                                      （精确分数）
```

库同时报告 `bits_per_attempt = K/2**L`、`acceptance = N/2**L`、
`expected_attempts = 2**L/N`，便于核对不同口径。

### “稀有结果只能靠重试达标”的典型例子

目标 `p = (1/7, 6/7)`，`L = 3`，`eps = 0`。

- 不允许重试时，输出只能是 `n_i/8` 的 dyadic 网格值；最近的 `1/8`
  与 `1/7` 相差 `1/56`，无法零误差命中；
- 允许重试时取 `n = (1, 6)`、`N = 7`、`r = 1`，得到精确分布
  `(1/7, 6/7)`；最优树成本 `B = K/N = 14/7 = 2`。

库会通过 `analyze_retry_requirement` 明确判定
`retry_required_for_feasibility = True`，并返回稀有类的确切概率
`Fraction(1, 7)`，而不是浮点近似。

---

## 2. 环境与运行

- Python 3.11.6（仅使用标准库：`fractions`、`unittest`、`random`、
  `argparse`、`json`、`itertools`、`dataclasses` 等），**无需安装任何
  依赖**，不访问网络。

运行题面要求的测试命令（在本工作区根目录）：

```bash
python3 -m unittest discover -s tests -v
```

运行额外的本地合成战役（10 个场景 + DP/暴力交叉核对 + 重试必要性
分析，含固定种子仿真）：

```bash
python3 tools/synthetic_campaign.py
```

命令行构造并验收：

```bash
python3 -m noise_table --spec-json \
  '{"counts":[1,6],"max_depth":3,"tolerances":"0"}' --exact --simulate
python3 -m noise_table --spec-file spec.json --report
```

规格 JSON 支持 `"targets": ["1/7", "6/7"]`（或十进制字符串、
`[分子, 分母]` 语义请直接用字符串/分数），也支持
`"counts": [1, 6]` 自动归一化；`"tolerances"` 可为单值（广播到各类）
或逐类列表。

---

## 3. 公开 API

包顶层导出（`import noise_table`）：

### 3.1 规格

```python
from fractions import Fraction
from noise_table import Spec, make_spec, to_fraction, InfeasibleSpecError

spec = make_spec(
    counts=[1, 6],                 # 或 targets=["1/7", Fraction(6,7)]
    max_depth=3,
    tolerances="0",                # 标量广播；也可传 ["0", "0.001"]
    allow_retry=True,              # False 时强制无重试（N=2**L）对照
    name="rare-seventh",
)
# Spec(targets=(Fraction(1,7), Fraction(6,7)),
#     tolerances=(Fraction(0), Fraction(0)), max_depth=3, ...)
```

- `to_fraction(x)` 精确解析 `Fraction / int / (a,b) / "1/7" / "0.1" /
  "1e-3"`；传 `float` 时取其二进制精确有理值（需要十进语义请传字符串）。
- `Spec` 校验：目标必须恰好求和为 1、概率与容差非负、`max_depth` 为
  非负整数；无解时构造入口抛 `InfeasibleSpecError`（携带诊断字典）。

### 3.2 构造（主入口）

```python
from noise_table import build_plan, construct   # construct 是别名

plan = build_plan(spec)          # method="auto"
plan = build_plan(..., method="exact")    # 强制小深度精确 DP（最优 + 证书）
plan = build_plan(..., method="greedy")   # 强制确定性启发式打包
```

`build_plan` 也接受关键字便捷形式：
`build_plan(targets=[...], max_depth=4, tolerances=...)` 或
`build_plan(counts=[...], max_depth=...)`，第一个位置参数也可直接传
`Spec`。

`Plan` 关键字段：

| 字段 | 含义 |
| --- | --- |
| `plan.tree` | `Leaf` / `Node` 构成的二叉决策树（可 JSON 序列化） |
| `plan.cost` | `Fraction`，计入重试的期望取位成本 `B = K/N` |
| `plan.cost_float` | 成本浮点值（仅展示用） |
| `plan.probabilities` | `tuple[Fraction]`，重试重启后各类确切概率 `n_i/N` |
| `plan.exact_probability(i)` | 第 `i` 类的确切概率（稀有结果用） |
| `plan.counts` / `plan.retry_units` / `plan.N` / `plan.K` | 整数网格记账 |
| `plan.uses_retry` | 是否含重试叶 |
| `plan.optimal` | 是否由精确 DP 证明全局最优 |
| `plan.method` | `"exact-profile-dp"` 或 `"greedy-dyadic-pack[...]"` |
| `plan.certificate` | 可复算证书：DP 各层状态数、组合次数、可行向量数、递推式、暴力交叉核对结果 |
| `plan.to_dict()` / `plan.to_json()` | 纯 JSON 友好序列化（分数转字符串） |
| `plan.verify(simulate=..., samples=...)` | 返回 `VerificationReport` |

### 3.3 精确最优与重试分析

```python
from noise_table import (
    exact_optimize,          # -> OptimizationResult(feasible, plan, certificate)
    optimal_cost,            # -> Fraction，小深度可复算最优成本
    brute_force_optimal,     # 独立暴力枚举全部 m**(2**L) 标签字（交叉验证）
    analyze_retry_requirement,  # 允许/禁止重试双跑精确 DP
    exact_rare_probability,  # 稀有类在最优计划下的确切 Fraction
)

result = exact_optimize(spec)
assert result.feasible and result.plan.cost == Fraction(2)

analysis = analyze_retry_requirement(spec)
analysis.retry_required_for_feasibility   # True/False
analysis.exact_probability(0)              # Fraction(1, 7)
```

### 3.4 验收与仿真

```python
from noise_table import verify_tree, accept_plan, accept, simulate_tree

report = verify_tree(plan.tree, spec)     # 任意树的结构/误差/成本复核
report.accepted                           # bool
report.issues                             # 全部问题（深度、未知标签、Kraft…）
report.categories[i].actual              # Fraction 实际概率
report.categories[i].absolute_error
report.categories[i].within_tolerance

report = accept_plan(plan, simulate=True, samples=40000, seed=20261208)
report.accepted
report.simulation_checks                  # 频率 z 分数、成本偏差检查

sim = simulate_tree(plan.tree, k=2, samples=100000, seed=12345)
sim.category_counts, sim.total_bits, sim.attempts, sim.retry_attempts
```

也可以用脚本位源做确定性路径核对：

```python
from noise_table.tree import sample_tree

class ScriptedBits:
    def __init__(self, bits): self.bits, self.pos = list(bits), 0
    def __call__(self):
        b = self.bits[self.pos]; self.pos += 1; return b

sample_tree(tree, ScriptedBits([0, 1, 0]))   # 先重试 1 次，再输出类别 0，共 3 位
```

### 3.5 树序列化

```python
from noise_table import Leaf, Node, tree_to_dict, tree_from_dict
d = tree_to_dict(tree)          # {"node": [ {...}, {...} ]} / {"leaf":"retry"}
tree = tree_from_dict(d)        # 可 json.dumps 后跨进程/文件传递
```

---

## 4. 最优性如何保证、如何复算

### 4.1 精确轮廓 DP（小深度全局最优）

对高度 `h`（从当前节点到最深叶至多 `h` 条边）的子树，用计数向量
`c = (c_0, ..., c_k)` 记录各标签在 `2**h` 网格中的槽位数
（标签 `0..k-1` 为类别，标签 `k` 为重试），维护

```
dp[h][c] = (min K, 构造见证)
```

递推：

- 根直接是叶子：某标签独占 `2**h` 槽，`K = 0`；
- 根为内部节点：左右子树高度均为 `h-1`，计数 `c = cA + cB`，
  `K = 2**h + K_A + K_B`（根层每个网格槽多走一条边）。

根层 `h = L` 的每个键就是一种完整网格计数分配；逐向量用精确分数检查
全部误差约束，在可行向量中取 `K/N` 最小者。该枚举覆盖**所有**深度不
超过 `L` 的前缀二叉树（任意树展开到深度 `L` 即对应一个计数向量，且
DP 对每个向量保留最小 `K`），因此得到的就是题目字典序目标下的全局
最优成本。同成本分解按确定性字典序打破平局，保证同一输入两次运行产出
逐字节相同的 JSON。

证书 `plan.certificate` 记录：

- `dp_profile_sizes`：各层状态数（等于组合数
  `C(2**h + k, k)` 的实际键数）；
- `dp_pair_combinations`：内层组合次数（可据此复算工作量）；
- `root_count_vectors_checked` / `feasible_count_vectors`；
- `optimality_recurrence`：递推式文字；
- `brute_force_cross_check`：当 `m**(2**L) <= 200000` 时，库内自动
  运行独立暴力枚举并断言成本一致（不一致会直接抛 `RuntimeError`）。

### 4.2 独立暴力先知

`brute_force_optimal(spec)` 枚举全部 `m**(2**L)` 个深度 `L` 标签字，
把每个字压缩成最大同色 dyadic 块树后独立核算 `K/N` 与约束。它与 DP
实现路径完全不同，是最优成本的可复算第二意见；测试中对 6 组合成
规格逐一断言两者成本相等。

### 4.3 适用范围与自动路由

DP 组合量约为 `sum_h C(2**(h-1)+k, k)^2`。`build_plan(method="auto")`
在估算组合数不超过 `3_000_000` 时走精确 DP（典型：`L <= 4` 对任意
合理类别数；`L = 5, k <= 3` 约 100 万组合、秒级）；否则走确定性
启发式：扫描 `N = 1..2**L` 的整数区间可行性（含 Hamilton 就近取整
向量），对候选计数用两种分裂策略（集中装填 / 比例对半）打包成树，按
精确 `K/N` 选优。启发式输出同样经过完整验收，但 `optimal=False`，
不声明全局最优。需要在更大深度上强制精确求解时可显式
`method="exact"`（请自行权衡枚举时间）。

---

## 5. 验收与验证范围（均为本机实际执行结果）

### 5.1 单元 / 集成测试

命令：`python3 -m unittest discover -s tests -v`

实测结果（Python 3.11.6，macOS，纯标准库；最终复跑 `Ran 59 tests in 24.400s`）：

```
Ran 59 tests in ~25s

OK
```

同一套用例在 `python3 -m pytest tests -q` 下也全部通过
（`59 passed, 20 subtests passed`）；根目录 `conftest.py` 仅用于
保证不同收集器下都能导入 `noise_table` 包，题面规定的 unittest
命令不受影响。

7 个测试文件、59 个用例全部通过（另有 20 个 `subTest` 子场景），覆盖：

- **规格与有理输入**：分数/字符串/元组/浮点转换、计数归一化、标量
  容差广播、长度不一致、目标求和不为 1、负容差/负深度、JSON 往返；
- **精确度量**：最简双叶树、重试叶与类别叶交错的手工树
  （`n=(1,1), r=2, K=6, B=3`）、`(1/7,6/7)` 稀有结构
  （`K=14, N=7, B=2`）；
- **脚本化位流与交错重启**：`[1,0]` 直达类别 0（2 位）、
  `[0,1,0]` 一次重试后输出（3 位）、`[0,0,1,1]` 连续两次重试后
  输出类别 1（4 位）、非法位源拒绝；
- **精确最优**：`(1/2,1/2) L=1 -> 1`；`(1/3,2/3) L=2 -> 2`；
  `(1/7,6/7) L=3 零误差 -> 2` 且无重试不可行；均匀三类 `L=2 -> 8/3`；
  `L=0` 与单类别 `-> 0`；误差闭区间边界 `eps=1/6` 恰好可行、
  再小 `1e-6` 即无解；
- **最优性交叉核对**：6 组合成规格上 DP 与暴力枚举成本逐一相等；
  `allow_retry=False` 对照；
- **单调性与确定性**：增大 `L`、放宽容差不会使最优成本上升；两次
  构造的 JSON 完全相同；
- **验收器**：合法计划通过、深度越界 / 未知标签 / 全重试树被拒、
  篡改声明成本被检出、报告可 JSON 序列化；
- **合成蒙特卡洛**（固定种子 `random.Random`，4 万–6 万样本）：
  稀有案例频率相对精确 `P_i` 的 z 分数 < 6、平均位数与 `B=2` 偏差
  < 3%、重试尝试比例接近 `1/8`；交错树重试率接近 `1/2`、平均成本
  接近 `3`；交替位源下两类各约一半；
- **端到端战役**：6 个手工场景（含边界与逐类容差）全部构造—仿真—
  验收—序列化往返通过；14 个种子随机有理分布（`k=2..5`、
  `L=5..7`、`eps=1/20..1/50`）全部通过带仿真验收；8 个紧误差小
  深度随机场景要么给出通过验收的计划，要么抛出明确的
  `InfeasibleSpecError` 且精确 DP 确认无解——**不存在返回未验收树
  的路径**；
- **CLI**：JSON 构造 + 仿真返回码 0、不可行规格返回码 2、缺参数
  退出码 2。

### 5.2 合成战役脚本实测摘录

`python3 tools/synthetic_campaign.py` 退出码 0，关键输出：

```
dyadic-1/2 L=1 eps=0                      exact-profile-dp  True   1         [1/2, 1/2]              PASS
rational-1/3,2/3 L=2 eps=0 (retry N=3)    exact-profile-dp  True   2         [1/3, 2/3]              PASS
rare-1/7 L=3 eps=0 (retry necessary)       exact-profile-dp  True   2         [1/7, 6/7]              PASS
uniform-3 L=2 eps=0                       exact-profile-dp  True   8/3       [1/3, 1/3, 1/3]         PASS
boundary eps=1/6 inclusive L=1            exact-profile-dp  True   1         [1/2, 1/2]              PASS
decimal counts[3,7] L=4 eps=1/80          exact-profile-dp  True   15/8      [5/16, 11/16]           PASS
mixed per-class tolerances L=4            exact-profile-dp  True   3         [1/6, 1/3, 1/2]         PASS
counts[10,20,30,40] L=10 eps=.02         greedy-dyadic-pack False 1787/512  [61/512, 225/1024,...]  PASS
counts[7,3,5,2,9] L=6 eps=.04             greedy-dyadic-pack False 45/13     [4/13,2/13,5/26,...]    PASS
deterministic single class L=4 eps=0      exact-profile-dp  True   0         [1]                     PASS

L=1 k=2 words=9      DP=1       brute=1       MATCH=True
L=2 k=2 words=81     DP=2       brute=2       MATCH=True
L=3 k=2 words=6561  DP=2       brute=2       MATCH=True
L=2 k=3 words=256    DP=8/3     brute=8/3     MATCH=True
L=3 k=3 words=65536 DP=3/2     brute=3/2     MATCH=True

稀有结果重试必要性分析 (counts=[1,6], L=3, eps=0):
  允许重试: feasible=True cost=2 P_rare=1/7
  禁止重试: feasible=False
  retry_required_for_feasibility=True
战役结果: 全部通过 ✔
```

### 5.3 验证边界与诚实声明

- 精确最优结论只对**精确 DP 实际枚举的深度范围**成立（证书含状态数
  与组合次数可复算）；`auto` 路由到启发式的大深度结果只保证满足
  约束与成本核算正确，不保证全局最优。
- 蒙特卡洛是实现一致性的**统计**核对（6σ 宽松边界 + 固定种子），
  不是概率正确性的证明；概率正确性由精确分数公式与树遍历度量保证。
- 所有验证输入均为本地合成整数计数 / 有理分数 / 固定种子伪随机位；
  未读取任何凭据，未访问网络或真实账户/设备，未安装依赖，未运行或
  生成任何攻击、漏洞利用或绕过载荷。本库只实现题面规定的采样构造与
  防御性验收判断。

---

## 6. 目录结构

```
noise_table/
  __init__.py     # 公开 API 导出
  spec.py         # Spec / make_spec / 有理数解析 / InfeasibleSpecError
  tree.py         # Leaf/Node、精确度量、序列化、贪心打包、合成抽样器
  optimize.py     # 精确轮廓 DP、暴力先知、候选计数搜索、启发式、重试分析
  accept.py       # verify_tree / accept_plan / 报告 / 仿真一致性检查
  cli.py          # python3 -m noise_table 命令行
  __main__.py
tests/
  test_spec.py
  test_tree_metrics.py
  test_exact_optimizer.py
  test_acceptance.py
  test_simulation.py
  test_cli.py
  test_end_to_end.py
tools/
  synthetic_campaign.py   # 可复算合成战役脚本
conftest.py                # 测试收集时的包路径引导（pytest 等）
.gitignore
README.md
```
