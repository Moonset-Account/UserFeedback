# 长度隐私核算库（length_privacy）

面向加密记录协议评审的**长度隐私核算**工具：协议先随机填充、再按固定载荷
容量分帧，外部观察者只能看到每帧的线上长度和记录结束标记。本库在给定
各消息类别的先验、原长分布、按原长选择的填充概率表与帧头开销后，精确计算：

1. 任一可观察帧序列下各消息类别的**后验概率**；
2. 单次观察猜中类别的**整体最优成功率**（贝叶斯最优）；
3. 不同（原长, 填充）路径产生同一串帧时的**路径合并**；
4. 两种**相同平均开销**配置下，使后验裁决不同的**具体观察**及两边的精确概率。

所有概率与期望均为 Python 标准库 `fractions.Fraction`，全程精确有理运算，
不引入浮点误差；库直接拒绝 `float` 输入。本库只接受调用者提供的小型合成
概率表，不采集真实流量、不对接目标系统、不包含任何攻击或规避功能。

## 1. 协议与观察模型

记消息类别为 `c`，原始长度为 `l >= 0`，填充量为 `p >= 0`，分帧参数为

- `M = payload_capacity`：每帧固定载荷容量（正整数）；
- `h = header_overhead`：每帧帧头开销（非负整数）。

填充后总载荷 `S = l + p`，帧数

```
n = 0                       若 S = 0（空消息）
n = ceil(S / M)             若 S > 0
```

- 空消息（`S=0`）没有数据帧，观察仅为结束标记：`(END_MARKER,)`。
- `S > 0` 时前 `n-1` 帧为满帧，线上长度 `h + M`；最后一帧线上长度
  `h + (S - (n-1) * M)`。
- 每条记录的观察元组末尾都带 `END_MARKER`。因此恰好落在整帧边界
  （`S` 为 `M` 的倍数）与存在剩余载荷的记录可由结束标记位置区分。

示例（`M=2, h=1`）：

| 原长 l | 填充 p | S | 观察 |
|---:|---:|---:|---|
| 0 | 0 | 0 | `(END_MARKER,)` |
| 1 | 0 | 1 | `(2, END_MARKER)` |
| 2 | 0 | 2 | `(3, END_MARKER)`（整帧边界，仍带结束标记） |
| 3 | 0 | 3 | `(3, 2, END_MARKER)` |
| 1 | 1 | 2 | `(3, END_MARKER)`（与上一行路径合并） |

观察只取决于 `S = l+p`，所以不同原长或填充只要总载荷相同就产生同一观察。

## 2. 精确概率口径

给定配置：

- 先验 `π(c)`；
- 条件原长分布 `P(l | c)`；
- 按原长选择的填充表 `Q(p | l)`；

单条路径概率为

```
P(c, l, p) = π(c) · P(l | c) · Q(p | l)
```

对观察 `o`，**路径合并**通过对所有产生 `o` 的 `(l, p)` 求和实现：

```
P(o | c) = Σ_{(l,p): obs(l,p)=o} P(l | c) · Q(p | l)
P(o)     = Σ_c π(c) · P(o | c)
P(c | o) = π(c) · P(o | c) / P(o)
```

单次观察的贝叶斯最优猜测是后验最大类别；整体最优成功率为

```
succ = Σ_o P(o) · max_c P(c | o)
     = Σ_o max_c π(c) · P(o | c)
```

平均开销把填充字节与帧头字节都计入：

```
overhead = E[p + h · n]
```

另有 `expected_wire_length() = E[l + p + h · n]` 供参考。

后验并列时按 `priors` 的声明顺序确定性取第一个，并在 `OptimalGuess.tied_classes`
中保留全部并列类别，保证结果可复现。

## 3. 快速上手

```python
from fractions import Fraction
from length_privacy import (
    Configuration, Framing, END_MARKER,
    posterior, bayes_success_rate, average_overhead,
    compare_configs,
)

framing = Framing(payload_capacity=2, header_overhead=1)
config = Configuration(
    name="basic",
    priors={"A": Fraction(1, 2), "B": Fraction(1, 2)},
    length_distributions={
        "A": {1: 1},
        "B": {1: Fraction(1, 2), 2: Fraction(1, 2)},
    },
    padding_table={
        1: {0: Fraction(1, 2), 1: Fraction(1, 2)},
        2: {0: 1},
    },
    framing=framing,
)

obs = (3, END_MARKER)
print(posterior(config, obs))          # {'A': 2/5, 'B': 3/5}
print(bayes_success_rate(config))      # 5/8
print(average_overhead(config))        # 11/8
```

### 等平均开销配置对比

`compare_configs(a, b)` 要求两配置类别集合与分帧参数一致，默认还要求平均
开销相等，否则抛出 `ValueError`（可用 `check_equal_overhead=False` 放宽）。
返回的 `ComparisonReport.disagreements` 中每个 `Disagreement` 都给出：

- 产生分歧的具体观察；
- 两配置各自的最优猜测与全部并列类别；
- 该观察在两边的边缘概率；
- 两边完整的精确后验分布。

同时 `only_in_a` / `only_in_b` 列出只在单配置中可能出现的观察及其概率。

## 4. 主要 API

| API | 作用 |
|---|---|
| `Framing(M, h)` | 固定分帧参数（不可变） |
| `Configuration(...)` | 先验、原长分布、填充表、分帧的完整配置，构造时强校验 |
| `frame_observation(l, p, framing)` | 单路径的观察元组 |
| `observation_likelihoods(cfg)` | 观察 -> 类别 -> `P(o|c)`（路径已合并） |
| `observation_joint_masses(cfg)` | 观察 -> 类别 -> `π(c)P(o|c)` |
| `observation_probabilities(cfg)` | 观察 -> 边缘概率 `P(o)` |
| `posterior(cfg, o)` / `all_posteriors(cfg)` | 单个 / 全部观察的后验 |
| `path_contributions(cfg, o, c)` | 某类别产生该观察的全部 `(l,p,路径概率)` |
| `optimal_guesses(cfg)` | 每个观察的最优猜测、并列类别、后验与边缘概率 |
| `bayes_success_rate(cfg)` | 单次观察整体最优成功率（精确分数） |
| `average_overhead(cfg)` | 平均填充+帧头开销 `E[p+h·n]` |
| `expected_wire_length(cfg)` | 平均线上总字节数 |
| `compare_configs(a, b)` | 等平均开销配置的后验裁决对比报告 |

## 5. 输入校验

- 概率输入必须是 `int` 或 `Fraction` 等精确 `Rational`，禁止 `float`/布尔；
- 每个概率映射非空、取值非负且总和恰为 1；
- 原长、填充量、载荷容量、帧头开销均为非负整数（容量须为正）；
- 类别标签需可哈希；原长分布与先验的类别集合必须一致；
- 所有出现过的原长都必须在填充表中有对应行；
- 概率为零的观察无法定义后验，查询时抛出 `ValueError`。

## 6. 测试

测试为纯标准库 `unittest`，所有期望值均为手工推导的精确分数，覆盖分帧与
结束标记、空消息、整帧边界、路径合并、后验、并列裁决、成功率、平均开销、
等开销翻转对比以及输入校验。离线运行（不联网、不安装依赖）：

```bash
python3 -I -m unittest -v test_length_privacy
```

## 7. 文件与边界

- `length_privacy.py`：库实现，无第三方依赖；
- `test_length_privacy.py`：离线功能单测；
- `README.md`：本说明。

本库是防御性、评审用途的概率核算工具：仅在调用者提供的小型合成数据上做
精确计算，不采集或分析真实流量，不对接任何目标系统，也不生成或执行漏洞
利用、攻击或规避测试。
