# wmmf —— 精确的加权最大最小公平速率分配库

面向“多条共享链路 + 固定路径长连接”的速率分配问题：

1. **先校验全部最低保证**：逐链路汇总经过流的最低保证速率；若容量不足，
   列出每一个**超额端口（链路）**的容量、最低需求、超额量与贡献流。
2. **余量按带权最大最小公平分配**：把超过最低保证的部分记为
   `x_i = r_i - m_i`，题面定义的公平量（水位）为
   `λ_i = x_i / w_i`（`w_i > 0` 为权重）。用有理数事件水填充求
   加权最大最小公平解。
3. **精确有理数**：所有输入数值与中间/结果量均为
   [`fractions.Fraction`](https://docs.python.org/3/library/fractions.html)，
   速率如 `10/3`、`5/4` 原样给出，无浮点误差。
4. **冻结来源可追溯**：每条流给出最终速率、水位，以及冻结它的
   **上限**（`cap`）或一个/多个**瓶颈链路**（`link`）；并列事件在同一
   水位同时冻结。
5. **单链路容量更新后整体重算**：`AllocationEngine.update_link_capacity()`
   以当前完整拓扑从头求解，保证与全新求解一致。

仅依赖 Python 标准库；在 **Python 3.11.6**（macOS）上实测通过。

---

## 目录结构

```
wmmf/
  __init__.py    # 公开 API 出口
  model.py       # Link / Flow / 报告 / 结果等不可变数据模型与精确转换
  engine.py      # 可行性检查 + 事件水填充求解 + AllocationEngine
tests/
  test_feasibility.py     # 最低保证检查、超额端口明细、输入校验（19 个用例）
  test_waterfill.py       # 分配数值、边界、并列饱和、交错拓扑、序列化（20 个）
  test_updates.py         # 单链路容量更新与重算一致性（8 个）
  test_random_oracle.py   # 60+25 组固定种子随机网络对独立预言机交叉验证（2 个）
examples/
  demo.py                 # 7 组本地合成场景的可运行演示
validation/
  unittest-output.txt     # 最近一次完整测试的真实 -v 输出（49 tests OK）
  demo-output.txt         # examples/demo.py 的真实运行输出
README.md
```

## 运行方法

在本工作区根目录下执行：

```bash
python3 --version                 # 实测 Python 3.11.6
python3 -m unittest discover -s tests -v
```

最近一次实测结果（完整日志见 `validation/unittest-output.txt`）：

```
Ran 49 tests in 0.042s

OK
```

也可以直接运行单个测试文件（测试文件会自行把仓库根目录加入 `sys.path`）：

```bash
python3 tests/test_waterfill.py
```

运行合成场景演示（包含题面提示的“释放共享链路未必加速每条流”交错案例）：

```bash
python3 examples/demo.py
```

无需安装任何第三方依赖，也不需要联网。

---

## 公开 API

### 数据模型

```python
from fractions import Fraction
from wmmf import Link, Flow

# 链路（即题面中的“端口”）：id + 容量；数值接受 int / str / Fraction / Decimal / float
link = Link("L1", "10")          # 容量 Fraction(10)
link = Link("L2", "3/2")         # 容量 Fraction(3, 2)
link = Link("P", 0.1)            # float 按最短十进制解释为 Fraction(1, 10)

# 流：id、固定路径（链路 id 序列）、正权重、最低保证、上限
flow = Flow(
    id="f1",
    path=["L1", "L2"],           # 固定路径；至少一条链路；id 必须存在
    weight=2,                    # 必须 > 0
    min_rate="1/2",              # 最低保证，默认 0，必须 >= 0
    max_rate=12,                 # 上限，必须 >= min_rate；None 表示无上限
)
```

> 约定：若同一链路在 `path` 中重复出现，按经过次数累计该流对链路容量与
> 最低保证负载的占用（正常路由路径不会重复）。

### 一次性函数式入口

```python
from wmmf import compute_allocation, allocate, check_minimum_guarantees

# 第一步：只检查最低保证（不做分配）
report = check_minimum_guarantees([link], [flow])
report.feasible            # bool
report.violations          # tuple[MinViolation, ...]，按链路输入顺序
report.overloaded_links    # 超额端口 id 元组
report.min_loads           # {link_id: 最低保证需求 Fraction}

# 完整求解；最低保证不可行时返回 feasible=False 的结果（不抛异常）
result = compute_allocation([link], [flow])
if not result.feasible:
    for v in result.violations:
        print(v.link_id, v.capacity, v.required_minimum, v.excess)
        for c in v.contributions:      # 每条贡献流及其 min_rate
            print(c.flow_id, c.min_rate)

# 严格入口：不可行时抛出 MinimumGuaranteeError（携带 report）
result = allocate([link], [flow])
```

`MinViolation` 字段：`link_id`、`capacity`、`required_minimum`（最低保证
之和 `S_l`）、`excess`（`S_l - C_l > 0`）、
`contributions: tuple[MinContribution, ...]`（每项含 `flow_id`、
`min_rate`）。

### 有状态引擎与容量更新

```python
from wmmf import AllocationEngine

engine = AllocationEngine(links=[...], flows=[...])
result = engine.solve()                       # 校验 + 分配
result = engine.check_minimum_guarantees()    # 只检查
result = engine.allocate()                    # 不可行则抛 MinimumGuaranteeError

# 更新单条链路容量并立即从头重算，返回新结果
result = engine.update_link_capacity("L1", 20)   # 也接受 "3/2"、Fraction 等
engine.links["L1"].capacity                       # 已是 Fraction(20)
engine.last_result                               # 最近一次结果
```

更新采用**整体重算**而非增量修补：更新后结果与用当前链路/流定义新建
`AllocationEngine(...).solve()` 完全一致（测试中以脚本化变更和 25 组
随机变更逐流比对过）。把容量缩到低于最低保证之和时，`solve()` 返回
`feasible=False` 与超额端口明细；恢复容量后再次调用即可回到可行分配。

### 结果对象

```python
result.feasible                 # bool
result.allocations              # dict[flow_id, FlowAllocation]
result.link_loads               # dict[link_id, Fraction] 最终负载
result.residual_capacity        # dict[link_id, Fraction] 剩余容量
result.saturated_links          # 负载恰等于容量的链路 id 元组
result.overloaded_links         # 不可行时的超额端口
result.rate_of("f1")            # Fraction 总速率 r_i
result.allocation_of("f1")     # FlowAllocation
result.as_dict()               # JSON 友好字典，有理数一律为精确字符串
```

`FlowAllocation` 字段：

| 字段 | 含义 |
| --- | --- |
| `rate` | 最终总速率 `r_i = m_i + x_i`（`Fraction`） |
| `min_rate` | 最低保证 `m_i` |
| `surplus` | 超出保证的余量 `x_i = r_i - m_i` |
| `weight` | 权重 `w_i` |
| `water_level` | 公平水位 `λ_i = x_i / w_i` |
| `cap_rate` | 上限总速率；无上限为 `None` |
| `constraints` | 冻结该流的全部并列约束 `tuple[FreezeConstraint, ...]` |
| `frozen_by` | 首要冻结约束：命中上限时为 `cap`，否则为首个瓶颈链路 |
| `bottleneck_links` | 冻结水位上同时饱和并限制该流的链路 id 元组 |
| `at_cap` | 是否正好运行在上限 |

`FreezeConstraint`：`kind` 为 `"cap"` 时 `target` 是上限总速率
（`Fraction`）；`kind` 为 `"link"` 时 `target` 是瓶颈链路 id（`str`）；
`level` 是冻结时的水位 `λ`。例如：

```python
a = result.allocation_of("f1")
a.rate                  # Fraction(4)
a.water_level           # Fraction(4)
a.frozen_by.kind        # "cap"
a.frozen_by.target      # Fraction(4)
a.bottleneck_links      # ("L",)  （若上限与链路同时绑定，也会记录链路）
```

## 算法说明（精确事件水填充）

设最低保证负载为 `S_l = Σ_{i 经过 l} m_i`。

**第一步：可行性。** 若存在链路 `l` 使 `S_l > C_l`（`Fraction` 精确
比较），则最低保证不可行，输出这些链路的 `MinViolation`。否则
`B_l = C_l - S_l ≥ 0` 为可分配余量。

**第二步：加权水填充。** 维护活跃流集合（尚未被冻结）与已冻结流的
固定余量 `x_i`。每轮令所有活跃流共享同一水位 `t`，即 `x_i = w_i·t`，
计算两类下一个事件水位：

- 上限事件：`t_cap_i = (M_i - m_i) / w_i`；
- 链路事件：`t_link_l = R_l / W_l`，其中
  `R_l = B_l − Σ_{已冻结且经过 l 的流} x_i`，
  `W_l = Σ_{活跃且经过 l 的流} w_i`。

取最小值 `t`。所有在 `t` 处绑定的事件**并列同时生效**：

- 上限绑定的流冻结在 `x_i = M_i − m_i`，记录 `cap`；
- 水位等于 `t` 的链路在该水位恰好饱和，其上**所有**活跃流都强制冻结
  在 `x_i = w_i·t`，记录该链路为瓶颈；一条流可同时携带多个瓶颈链路
  （路径上多条链路并列饱和）。

每轮至少冻结一条流，至多 `n` 轮结束。该过程是“逐次最大化最小水位
`λ_i`”的阈值强制构造：在首个事件水位 `t` 上，任何满足所有
`λ_i ≥ t` 的可行分配都必须让绑定约束处的流取等，因此冻结是必要且
最优的；后续轮次在剩余流上递归。结果即题面定义的加权最大最小公平
分配。

**关键性质（均有测试覆盖）：**

- 并列饱和时，所有受限流停在**同一水位** `λ = t`
  （`test_parallel_saturation_all_flows_same_water_level` 等）。
- 释放一条共享链路的容量，**未必**让经过它的每条流加速：被自身上限
  冻结的流（`test_release_shared_link_does_not_speed_capped_flow`）
  或被另一条瓶颈链路钉住的流
  （`test_release_one_link_does_not_speed_flow_bottlenecked_elsewhere`）
  速率不变，只有真正受该链路瓶颈约束的流受益。

## 验证范围与实测证据

全部验证使用**本地合成数据**，不访问网络、不读取凭据、不安装依赖。

| 测试文件 | 用例数 | 覆盖内容 |
| --- | --- | --- |
| `tests/test_feasibility.py` | 19 | 最低保证可行/恰好相等边界；单/多个超额端口的容量、需求、超额、贡献流精确断言；分数超额 `1/6`；严格 `allocate` 抛错并携带报告；重复 id、未知链路、空路径、非正权重、负保证、上限小于保证、负容量、非法有理数等校验 |
| `tests/test_waterfill.py` | 20 | 等权 `5/5`；加权 `10/3, 20/3`；最低保证后平分 `9/2, 11/2`；加权+保证；分数容量/权重 `5/4, 13/4`；上限先冻结后再分配；加权上限水位；`cap==min` 与零余量链路在水位 0 冻结；零容量链路；无上限流受路径瓶颈；空闲链路不饱和；**并列饱和同水位**；上限与链路同水位绑定；双链路交错瓶颈传播；事件错开的不同水位；`as_dict` 精确字符串；空网络 |
| `tests/test_updates.py` | 8 | 共享链路扩容后上限流不变/瓶颈流 `6→16`；双链路拓扑中释放 L1 只让 B `5→15`、A 仍被 L2 钉在 5，再释放 L2 三者同水位 10；容量改回后还原；缩容到最低保证之下返回超额并可恢复；未知链路 `KeyError`；负容量拒绝且不破坏状态；字符串分数容量；8 步脚本化变更与全新求解逐流一致 |
| `tests/test_random_oracle.py` | 2 | 固定种子的 **60 组**随机小网络（2–5 链路、1–7 流、整数/分数权重、随机保证与上限、含零容量）与独立编写的阈值递归预言机逐流比对 `rate`/`water_level`；独立重算链路负载并校验容量约束；校验“非上限流必存在饱和且水位最高的瓶颈链路”的 MMF 结构刻画；**25 组**种子各做 6 次随机容量更新，比对引擎增量结果与全新求解并复查不变量 |

实测命令与结果：

- `python3 -m unittest discover -s tests -v` → **Ran 49 tests … OK**
  （0.042s，Python 3.11.6），完整逐用例日志：
  [`validation/unittest-output.txt`](validation/unittest-output.txt)。
- `python3 examples/demo.py` → 7 组场景数值全部符合手工计算，
  结尾断言“场景7 所有受限流水位均为 5”通过，输出存档：
  [`validation/demo-output.txt`](validation/demo-output.txt)。
- `python3 -m compileall -q wmmf tests examples` → 通过。

### 验证的边界与局限（如实说明）

- 随机交叉验证规模为小型合成网络（每例最多 5 链路 / 7 流），用于
  正确性与不变量；未做大规模性能基准。算法轮数至多为流数，每轮
  扫描活跃流与链路，复杂度约为 `O(n·(n+E))`（`E` 为路径关联总数），
  对题面描述的长连接配置量级足够；超大规模式需进一步增量优化。
- 测试中的“预言机”与主实现遵循同一数学刻画，但用独立代码组织方式
  实现；真正的外部基准（如 LP/商用求解器）未引入（环境禁止安装
  依赖，且本库目标是无依赖精确实现）。
- 本库是进程内求解库，不包含网络服务、报文采集或真实设备交互；
  所有数据均为本地构造。
