# gateway_capacity — 小规模网关稳态容量估算

容量评审工具：估算多类长请求是否会挤占紧急流量。各类请求按**独立泊松过程**到达，
服务时长服从各自速率的**指数分布**；每个在途请求同时占用固定数量的**连接**和
**计算槽**；普通请求入场后必须留出指定的**紧急余量**（紧急类不受余量限制）；
被拒绝的请求直接离开（loss system，不重试不排队）。

给定有理数到达率/服务率和若干候选容量，模块只枚举**从空网关可达的状态**，
精确求解稳态分布，输出各类到达时被拒绝的概率，并选出**满足每类目标且成本最低**
的配置。

## 模型

- 状态 `n = (n_1, …, n_k)`：各类在途请求数。只保留从空网关 `(0,…,0)` 经准入到达
  可达的状态（BFS 枚举；到达率为 0 的类、需求超过容量的类自然不会出现）。
- 准入规则：普通类要求 `用量 + 需求 ≤ 容量 − 紧急余量`（连接和槽两个维度同时满足）；
  紧急类要求 `用量 + 需求 ≤ 容量`。
- 稳态：紧急余量使准入策略不具备乘积形式，因此直接建立 CTMC 生成元，用
  `fractions.Fraction` 精确求解全局平衡方程 `πQ = 0, Σπ = 1`（Gauss–Jordan，
  无有理数以外的近似）。所有输入拒绝 float，结果可逐位复算。
- 拒绝概率：由 PASTA，某类的拒绝概率 = 处于"该类到达会被拒"状态的稳态概率之和。

## 公开 API

```python
from gateway_capacity import (
    RequestClass, Capacity, Headroom, NORMAL, EMERGENCY,
    evaluate_capacity, Evaluation, StateWeight,
    reachable_states, admitted, resource_usage, transitions,
    select_configuration, Selection, CandidateResult,
)
```

- `RequestClass(name, arrival_rate, service_rate, connections, slots, kind=NORMAL)`
  — 速率为精确有理数（`int` / `str` / `Fraction`）；`kind` 为 `NORMAL` 或 `EMERGENCY`。
- `Headroom(connections=0, slots=0)` — 普通请求入场后必须留出的紧急余量。
- `Capacity(connections, slots, cost, label="")` — 候选容量及其成本。
- `evaluate_capacity(classes, capacity, headroom=None) -> Evaluation`
  - `Evaluation.blocking: dict[str, Fraction]` — 各类拒绝概率；
  - `Evaluation.mean_connections / mean_slots: Fraction` — 平均占用；
  - `Evaluation.weights: tuple[StateWeight, ...]` — 全部可达状态及稳态权重，
    供复核概率守恒；
  - `Evaluation.total_probability()` 应恒为 1；`Evaluation.balance_residuals()`
    给出每个状态的流入−流出（应全为 0）；`Evaluation.verify_conservation()`
    一键校验两者。
- `select_configuration(classes, candidates, targets, headroom=None) -> Selection`
  — `targets` 为 `{类名: 可容忍的最大拒绝概率}`（必须覆盖所有类，精确有理比较）。
  返回每个候选的 `CandidateResult`（含 `feasible` 与 `violations`），`Selection.chosen`
  为成本最低的可行配置（成本并列时按 connections、slots、label 确定性裁决），
  无可行配置时为 `None`。

### 示例

```python
from fractions import Fraction
from gateway_capacity import (
    RequestClass, Capacity, Headroom, EMERGENCY,
    evaluate_capacity, select_configuration,
)

classes = [
    RequestClass("web", arrival_rate=2, service_rate=1, connections=1, slots=0),
    RequestClass("emg", arrival_rate=1, service_rate=1, connections=1, slots=0,
                 kind=EMERGENCY),
]
headroom = Headroom(connections=1)
candidates = [
    Capacity(connections=2, slots=9, cost=3, label="small"),
    Capacity(connections=3, slots=9, cost=5, label="mid"),
    Capacity(connections=4, slots=9, cost=9, label="big"),
]

ev = evaluate_capacity(classes, candidates[0], headroom)
print(ev.blocking)            # {'web': Fraction(9, 11), 'emg': Fraction(3, 11)}
assert ev.verify_conservation()

sel = select_configuration(classes, candidates,
                           targets={"web": Fraction(1, 2), "emg": Fraction(1, 5)},
                           headroom=headroom)
print(sel.chosen.capacity.label)
```

## 运行方法

仅依赖 Python 3.11 标准库，无需安装任何依赖。

```bash
python3 -m unittest discover -s tests -v
```

## 验证范围（全部基于合成数据、本地离线）

- **状态空间**：无余量时枚举出全部可行状态；零到达率的类保持为空；余量只限制
  普通类（紧急类仍可占满容量，如状态 `(0,2)` 可达而 `(2,0)` 不可达——交错情形）；
  需求超过容量的类永不出现。
- **拒绝概率正确性**：
  - 单类情形与 Erlang B 公式精确一致（ρ=2, c=3 → 4/19）；
  - 无余量多类完全共享与乘积形式解 `∏ ρᵢⁿⁱ/nᵢ!` 逐状态精确一致；
  - 两个带余量的小例子（容量 1、容量 2）与手工解平衡方程的结果逐状态一致
    （权重 (2/11, 8/33, 10/33, 4/33, 5/33)，web 拒绝率 9/11，emg 3/11）。
- **概率守恒**：每个评估的权重和恒为 1 且每个状态流入=流出（精确 Fraction 断言）。
- **边界**：超大需求类拒绝率恒为 1；零到达率类可正常评估；非法输入
  （负速率、零服务率、float 速率、负余量等）被拒绝。
- **平均占用相同但拒绝率不同**：镜像容量 (1,2) 与 (2,1) 总平均占用均为 13/10，
  但 per-class 拒绝率为 1/2 与 1/5 互换——精确复现题面警示。
- **选型**： cheapest-feasible 选择、每类目标独立生效、目标恰等于拒绝率时精确
  通过/差 1e-9 即拒绝（无 ε 容差）、成本并列确定性裁决、无可行配置返回 None、
  目标校验（缺类/未知类/越界）。
- **可复算性**：同一输入两次评估的权重与拒绝率完全一致。

## 局限

- 状态数随容量与类别数组合增长，精确有理数求解为 O(状态数³)，仅面向小规模网关
  （测试覆盖 ≤ 数十状态；上百状态仍可行但变慢）。
- 模块只做稳态估算与选型，不做瞬态分析，也不与任何真实网关/账户/外部系统交互。
