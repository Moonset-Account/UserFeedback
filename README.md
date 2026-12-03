# line_configurator — 子载波线路配置器

给定一组按频率升序排列的子载波，每个载波在若干**整数比特档位**下有实测功耗表
（档位 `0` 为关闭，功耗为 `0`；档位值即每符号承载的比特数），在

* 总功率预算、
* 各频段功率限额、
* 已屏蔽载波（固定 0 档、不耗功率、不计比特，并把相邻约束链截断）、
* 相邻（未被屏蔽隔开的）载波档位之差上限 `D`

等约束下，最大化每个符号承载的比特总数。

并列裁决严格按题面顺序：

1. 总比特数最大；
2. 方案总功率更小；
3. 按频率升序的档位向量字典序最小。

> 频段边界只做功率限额分组，**不会**截断相邻约束链；只有屏蔽位会截断链。

纯 Python 标准库实现，目标运行环境 Python 3.11.6，无第三方依赖、不联网。

---

## 1. 运行测试（题目要求的验证命令）

在本目录（工作区根）执行：

```bash
python3 -m unittest discover -s tests -v
```

本机（Python 3.11.6, macOS）实测：

```
Ran 62 tests in ~8s

OK
```

62 个用例全部通过，分布：

| 文件 | 用例数 | 覆盖内容 |
|---|---:|---|
| `tests/test_model.py` | 15 | 功耗表校验/替换/分段替换、频段三种成员指定、频率排序、屏蔽与边推导、JSON 往返 |
| `tests/test_solver.py` | 15 | 手算边界用例、两级并列裁决、`D` 约束、屏蔽断链、频段限额/重叠计入、随机化三求解器对拍、24 载波多频段性能冒烟 |
| `tests/test_greedy_counterexample.py` | 14 | 24 载波反例冻结断言、独立预算 DP 见证、表替换后重算、`D=0` 协同跳档陷阱、贪心输出可行性随机不变量 |
| `tests/test_boundaries.py` | 10 | 单载波、仅 0 档表、预算恰好打满、头/尾/中/多处屏蔽、屏蔽与频段交错、跨频段边界约束、乱序输入、浮点表、60 组随机矩阵 |
| `tests/test_api_cli.py` | 8 | `configure_payload` JSON API、CLI `--demo` / stdin / `--input` / `-o` 子进程、错误路径 |

`tests/_support.py` 是共享辅助（独立可行性校验器、随机问题工厂、暴力枚举/双 DP 入口、
无频段整数预算独立见证 DP），不以 `test_` 开头，不会被收集为用例。

另外两个可独立复跑的核验脚本：

```bash
python3 scripts/verify_fixture.py   # 24 载波反例 + 独立稠密预算 DP 见证
python3 scripts/crosscheck.py        # 400 组随机小实例：稀疏 DP / Pareto DP / 暴力枚举 0 分歧
```

实测输出分别为 `ALL WITNESS ASSERTIONS PASSED` 与 `trials=400 mismatches=0`
（`crosscheck.py` 本机约 0.3s）。

---

## 2. 快速开始

### 2.1 代码 API

```python
from line_configurator import (
    PowerTable, Carrier, Band, ConfigProblem,
    solve,                       # = solve_exact，默认 Pareto 精确 DP
    LineConfigurator,
    greedy_run, compare_strategies,
    build_counterexample, demo_summary,
)

# 功耗表：序列下标即整数档位（powers[b] 为档位 b 的实测功率）；
# 也可用 levels=... 显式给档位，或 PowerTable(mapping={0: 0, 1: 2, ...})。
table = PowerTable(powers=[0, 2, 5, 9, 14])

carriers = [
    Carrier(frequency=100.0, table=table),                 # 频率升序即向量顺序
    Carrier(frequency=200.0, table=PowerTable([0, 1, 3, 6])),
    Carrier(frequency=300.0, table=PowerTable([0, 3, 7]), masked=True),  # 屏蔽
]
bands = [
    Band("low",  power_limit=18, f_start=0.0,   f_end=350.0),  # 按频率 [lo, hi)
    Band("high", power_limit=22, start=3, end=6),             # 或按排序后位置 [start, end)
]
problem = ConfigProblem(carriers, total_power=40, max_level_diff=1, bands=bands)

solution = solve(problem)
print(solution.levels)        # (2, 3, 2, 0, 4, 3)  —— 频率升序档位向量
print(solution.bits)          # 14（每符号比特总数）
print(solution.power)        # 33
print(solution.band_powers)   # (18, 15)，与 bands 对齐
```

**替换某段实测表后重算**（不可变问题 + 门面两种方式都支持）：

```python
cfg = LineConfigurator(problem)
cfg.solve()                                   # 精确求解

cfg.replace_table(0, PowerTable([0, 1, 2, 3]))          # 替换某载波整张实测表
cfg.replace_table_segment(1, start_level=2,
                          new_powers=[7, 11, 18])       # 替换某表的一段档位行
cfg.replace_tables({2: PowerTable([0, 4, 9])})         # 批量替换若干载波
result = cfg.solve()                                    # 基于最新表从头重算

# 或函数式：
new_problem = problem.with_table(0, PowerTable([0, 1, 2]))
new_problem = problem.replace_table_segment(0, 2, [7, 11])
```

**与局部贪心基线对比**（即题面要求核验的“逐档增加、局部最省电”启发式）：

```python
report = greedy_run(problem)          # GreedyReport(solution, steps)
cmp = compare_strategies(problem)     # Comparison(exact, greedy, gap_bits, ...)
print(cmp.gap_bits)                   # 精确解比贪心多承载的比特数
```

### 2.2 JSON / 命令行

问题 JSON 的 schema 见 `examples/problem.json`；求解结果 schema 见
`examples/solution.json`：

```bash
# 内置 24 载波反例演示（无需输入文件）
python3 -m line_configurator --demo

# 从 JSON 文件求解，完整报告（含贪心基线与每一步）打印到 stdout
python3 -m line_configurator --input examples/problem.json --greedy

# 从 stdin 读 JSON；-o 只写解记录（levels/bits/power/band_powers）
cat examples/problem.json | python3 -m line_configurator --greedy
python3 -m line_configurator -i examples/problem.json -o examples/solution.json
```

也可以在 Python 中直接走 JSON-in/JSON-out：

```python
from line_configurator import configure_payload
report = configure_payload(payload_dict, with_greedy=True)
report["solution"]   # 精确解
report["greedy"]     # 局部贪心解
report["gap_bits"]
```

---

## 3. 求解算法与正确性

### 3.1 精确求解（默认 `solve_exact` → Pareto 标签 DP）

按频率升序逐个处理载波。DP 桶以“上一个（已处理）载波所选档位”为键——这是检查
相邻档位差所需的全部历史信息。桶内每个标签记录：

`(已载比特数 bits, 已用总功率 power, 各频段已用功率 band_power 元组, 档位前缀 vec)`。

转移：对当前载波的每个可用档位（屏蔽载波只有 `0` 档），若相邻边未被屏蔽截断且
`|level - prev| ≤ D`，并满足总功率与所有频段限额，就生成新标签。

剪枝对题面的层级目标 `(-bits, power, vec)` 是**精确**的：

* 同一桶内，若标签 M 在所有仍可能被未来载波消耗的资源维度上用量不大于 L，且
  `M.bits > L.bits`（或比特相同而 `M.power < L.power`），则任意对 L 可行的后缀对
  M 同样可行，L 不可能成为层级最优解，可安全丢弃；
* `(bits, power, band_power)` 完全相同的标签只保留字典序最小的前缀；
* 纯权衡标签（比特更多但某资源更紧）一律保留；
* 已处理完的频段不会再被未来载波增加功率，因此支配比较中不再携带其维度
  （投影剪枝，结论不变）。

最终在所有终止标签上取 `min((-bits, power, vec))`，即得到题面规定的唯一裁决。

另有两个独立后端用于交叉验证：

* `solve_sparse`：整数功率数据的稀疏资源状态 DP，按完整资源键合并最优前缀，
  适合小规模整数表（测试与 `scripts/verify_fixture.py` 的独立见证）；
* `solve_bruteforce`：笛卡尔积枚举 + 全约束检查，作为小实例预言机。

测试中对约 210 组随机小实例（含浮点表、随机屏蔽/频段/D/预算）断言
Pareto/稀疏/暴力三者档位向量完全一致；`scripts/crosscheck.py` 的 400 组同样
`mismatches=0`。

### 3.2 局部贪心基线 `greedy_run`

从全 0 档开始，每一步枚举所有载波“升到下一档”的单档增量，在满足相邻差、总功率、
频段限额的候选中选择**边际功率最小**者（并列按载波位置、目标档位确定性破局），
直到没有任何单档增量可行为止；不回溯、不做协同跳档。它的每个输出都经
`tests/_support.assert_feasible` 独立校验，且 120 组随机实例上的不变量测试保证
贪心解始终可行。

---

## 4. 题面要求的核验：24 载波小表上贪心为何会错过整线吞吐

`line_configurator/demo.py` 冻结了一个 24 载波的本地合成实测表（无外部数据）：

* **1 个特殊载波（频率最低，位置 0）**，档位 0..10，实测功率
  `[0, 20, 21, 22, …, 29]`：第一档有 `20` 的大“激活”成本，之后每档仅 +1；
* **23 个普通载波**，档位 0..4，功率
  `[0, 2, 7, 19, 49]`（逐档边际功率 `2, 5, 12, 30`，递增）；
* 总功率 `400`，`D=100`（该表上相邻差最大不超过 10，约束不参与，
  从而把失败机制隔离为“实测表的非凸边际成本”；屏蔽/相邻耦合由其他用例覆盖）。

实测结果（`python3 -m line_configurator --demo`，并有冻结断言）：

| 策略 | 总比特 | 总功率 | 档位向量（频率升序） |
|---|---:|---:|---|
| 精确最优 | **73** | 394 | `(10, 2×6, 3×17)`（同级分配按字典序把低档位放在低频侧） |
| 逐档最小边际贪心 | 65 | 389 | `(0, 3×19, 2×4)`，共 65 次增量，特殊载波始终停在 0 档 |

**差距 8 bit/符号。** 机制：贪心每步只看当前最小边际功率——普通载波第三档的
边际 `12` 始终小于特殊载波的激活边际 `20`，于是预算被普通档位逐步吃掉；
在买完两轮（每载波 1、2 档，花费 161）和 19 个第三档（每个 12，花费 228）后
累计功率 389、剩余 11，而下一个普通第三档需要 12、特殊激活需要 20，贪心陷入
局部停止。全局最优则支付 `20` 激活特殊载波，解锁 9 个边际仅 `1` 的廉价尾档
（特殊载波满档仅耗 29、贡献 10 bit），并把剩余预算按普通阶梯分配，得到 73 bit。

该结论由三条独立证据固定在测试中：

1. 默认 Pareto DP 与 `solve_sparse`、以及 `scripts/verify_fixture.py` 中**独立编写的
   一维整数预算 DP**（忽略相邻约束；本例 D=100 对所有分配均宽松）都给出
   `max_bits=73, min_power=394` 与同一向量；
2. `tests/test_greedy_counterexample.py` 冻结 73/394 与 65/389 及两个向量，
   并断言贪心从未激活特殊载波；
3. 替换实测表后重算的对照实验：
   * 把特殊载波表换成凸的线性表 `p(b)=b`（廉价首档）→ 精确与贪心都得到 75 bit、
     差距归 0（吞吐维度），证明配置器对“替换某段实测表后重算”的响应正确，
     且字典序裁决仍由精确解保持；
   * 把特殊载波第 2..10 档这段实测行替换为每行功率 20（尾段边际为 0）→
     精确解升至 74 bit/功率 397，而贪心仍停在 65 bit，差距扩大到 9。

此外 `tests/test_greedy_counterexample.py` 还用一个 3 载波、`D=0` 的小例核验了
另一类交错机制：相邻链必须同档，从全 0 出发的任何单载波升档都会造成差 1 而被
贪心拒绝（贪心 0 bit、0 步），精确解把整条链协同升到 1（3 bit）；中间载波屏蔽后
链被截断，两个外侧载波可各自升档得到 `(1,0,1)`。

---

## 5. 验证范围与边界覆盖（实测）

已用本地合成数据实际执行并断言：

* 正常场景：线性/非凸/含零边际的实测表、单载波、仅 0 档表、预算为 0/恰好打满/
  宽松、浮点（decimal-ish）功率；
* 题面边界与交错：`D=0/1/2/…`、屏蔽位于链头/链尾/中部/多处、屏蔽与多频段交错、
  频段边界处的相邻约束仍生效、频段按位置/频率/显式索引三种指定、频段重叠时功率
  重复计入、乱序输入后按频率排序并执行字典序裁决；
* 裁决顺序：构造了“高功率但字典序小”与“低功率但字典序大”的对照，断言功率优先；
  同功率同比特时断言频率升序字典序最小向量；
* 替换与重算：整表替换、连续档位段替换、批量替换、原问题不可变、门面缓存刷新；
* 接口：包 API、`configure_payload`、CLI 四个路径（含真实子进程）、JSON 往返、
  非法表/非法频段/负预算报错；
* 交叉验证：Pareto DP / 稀疏 DP / 暴力枚举在数百组随机小实例上向量一致；
  24 载波三频段结构化冒烟实例（种子 7）实测 Pareto 约 1.3s、结果
  `(bits=71, power=260, band_powers=(78,88,94))`，测试阈值 10s。

**规模说明（如实记录）**：本题设计目标是题面所述“二十余个载波的小表”
（冻结反例 24 载波、无频段时默认求解约 0.2s；24 载波 3 频段冒烟约 1.3s；
完整 62 用例套件约 6–8s）。精确 Pareto DP 的标签前沿在“载波更多（60–80）、
频段更多、功率取值高度分散且总预算宽松”的对抗性随机数据上可能显著膨胀
（开发中实测稀疏后端在上述 24 载波 3 频段例上约 55s，故默认选用 Pareto 后端；
60 载波 6 频段等探索性压力例曾超过 60s 未完成，这些不属于题面规模，也未纳入
测试套件或性能承诺）。所有结论均来自本工作区实际运行与断言；未读取任何凭据、
未访问网络、未安装依赖。

## 6. 目录

```
line_configurator/
  __init__.py        公开 API 导出
  __main__.py        python -m line_configurator
  model.py           PowerTable / Carrier / Band / ConfigProblem / Solution / 校验与 JSON
  solver.py          solve_exact(Pareto 默认) / solve_sparse / solve_bruteforce
  greedy.py          greedy_run / greedy_solve（局部最小边际基线与步骤记录）
  app.py             LineConfigurator 门面、compare_strategies、configure_payload、CLI
  demo.py            冻结的 24 载波反例与 demo_summary
tests/
  _support.py        测试共享辅助与预言机
  test_model.py
  test_solver.py
  test_greedy_counterexample.py
  test_boundaries.py
  test_api_cli.py
scripts/
  verify_fixture.py  24 载波反例独立见证
  crosscheck.py      400 组三求解器随机对拍
examples/
  problem.json       示例输入（6 载波 / 2 频段 / 1 屏蔽 / D=1）
  solution.json      对应输出
pyproject.toml       元数据（无运行时依赖）
```
