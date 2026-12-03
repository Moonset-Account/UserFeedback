# 近场身份核验 · 保守距离判定层

为近场身份核验提供一层**保守、精确、可复核**的距离判定：输入读头多轮
“挑战发送刻度 / 已认证回执接收刻度”时间对、计数器模数、共同时钟刻度
范围、应答器校准处理时延区间与传播速度，枚举计数器回绕歧义，用所有轮次
共同约束同一个物理距离与同一个时钟刻度，输出**可行距离区间的并集**，并按
“整个可行集合都在准入半径内（半径边界等号算在内）”给出承认 / 拒绝 /
不可判定三态结论。

- 语言：Python 3.11.6（仅标准库，无第三方依赖、无联网、无安装）
- 所有连续量均使用 `fractions.Fraction` 精确运算：整数刻度、有理数校准
  边界、半径相等判定均无浮点误差
- 测试：`python3 -m unittest discover -s tests -v` → **27 tests OK**
- 合成验证：`python3 examples/synthetic_check.py` → **16/16 checks passed**

---

## 1. 判定模型（语义约定）

一次会话包含 `n` 轮。第 `i` 轮读头记录两个计数器余数刻度
`(a_i, b_i)`（挑战发送时刻、回执接收时刻），计数器模数为 `M`，刻度取值
在 `[0, M-1]`。设两次读取之间计数器总共回绕 `w_i` 次，题面给定上界
`max_wraps = W`，即 `0 ≤ w_i ≤ W`。该轮经过的整数刻度数为

```
E_i(w_i) = b_i - a_i + w_i * M        （E_i < 0 的候选丢弃）
```

其中 `w_i` 即两次戳记之间越过的模边界次数（恰落在模边界上计一次回绕）。
例如 `M=100, (a,b)=(90,10)`：`W=0` 时无合法候选（必须回绕）；`W=1` 时
`E=20`。

一次会话使用**同一个时钟刻度**：每刻度秒长 `s` 可以是给定有理数
`tick_seconds`，也可以落在共同校准范围 `tick_range=(s_lo, s_hi)` 内，
且该 `s` 由所有轮次共享（不是每轮各自取刻度）。

每轮的应答器处理时延 `p_i` 可以不同，但都落在校准区间
`processing_delay=(p_lo, p_hi)` 内（秒，有理数边界，闭区间）。传播速度
`v>0`（距离/秒）。挑战→回执是读头处的往返时间，故

```
E_i * s = 2D / v + p_i
```

对固定回绕组合 `(w_1,…,w_n)`，每轮给出线性约束

```
v/2 * (E_i*s - p_hi) ≤ D ≤ v/2 * (E_i*s - p_lo)，  D ≥ 0，  s_lo ≤ s ≤ s_hi
```

所有轮次共享同一个 `(s, D)`。该约束集是 `(s,D)` 平面上的凸多边形
（可能为空 / 点 / 线段），其在距离轴上的投影是一个精确闭区间；实现通过
枚举全部边界直线的临界刻度（端点、与 `D=0` 交点、两两交点）并逐点精确
校验求得该投影。随后枚举所有轮的回绕组合（笛卡尔积），把各组合区间取
并集并合并相交/相接的闭区间，得到最终的 `intervals`（按左端点排序的
极大闭区间序列）。

### 结论三态

| 条件 | `verdict` | `relation` | 含义 |
|---|---|---|---|
| 并集非空且 `max(high) ≤ R`（`R` 为准入半径，**等号在内**） | `ADMIT` | `within` | 全部可行距离都在半径内，承认近场身份 |
| 并集非空且 `min(low) > R` | `REJECT` | `beyond` | 记录一致，但所有可行距离都严格超出半径 |
| 并集非空且 `min(low) ≤ R < max(high)` | `REJECT` | `straddle` | 可行集跨过半径（含落在区间间隙的情形），保守不予承认 |
| 并集为空（任何回绕/刻度/时延组合都无法同时满足所有轮） | `UNDECIDABLE` | `empty` | 相互冲突的记录，返回不可判定 |

保守性体现为：只要存在任何一个被允许的解释使 `D>R`，就不能 `ADMIT`；
回绕上界、刻度范围、时延区间中的全部不确定性都被完整枚举。

---

## 2. 目录结构

```
workspace/
├── README.md                     # 本文件
├── nearfield/                    # 公开库（仅标准库）
│   ├── __init__.py               # 导出公开 API
│   └── core.py                   # 精确区间/投影/枚举/判定核心
├── tests/
│   ├── test_nearfield.py         # 手算场景、边界、回绕、交错、共享刻度、校验
│   └── test_differential.py      # 独立顶点预言机差分 + 合成真值回放性质
└── examples/
    └── synthetic_check.py        # 本地合成数据验证脚本（16 项检查 + 差分）
```

---

## 3. 公开 API

### 主函数

```python
assess_nearfield(
    rounds,
    *,
    modulus,                         # int 或有理数字符串/Fraction，正整数模数 M
    processing_delay,                # (lo, hi)：校准处理时延区间（秒），0 ≤ lo ≤ hi
    speed,                           # 传播速度 v > 0（距离/秒），int/Fraction/str
    max_wraps,                       # 每轮两次读取间回绕次数上界 W（非负 int）
    admission_radius,                # 准入半径 R ≥ 0（int/Fraction/str，闭区间）
    tick_seconds=None,               # 单一共同刻度秒长（与 tick_range 二选一）
    tick_range=None,                 # (lo, hi)：共同刻度秒长范围，0 < lo ≤ hi
) -> DistanceReport
```

- `rounds`：轮次序列，每项为 `nearfield.TickPair(challenge=int, response=int)`
  或 `(challenge_tick, response_tick)` 二元组；刻度必须是 `[0, modulus-1]`
  内的整数余数。
- 所有有理边界接受 `int`、`fractions.Fraction` 或字符串（如 `"1/3"`、
  `"0.5"`、`"1/1000000000"`）。刻意不接受 `float`，避免二进制近似进入
  保守判定。
- 配置非法（模数非正整数、速度 ≤0、时延/刻度区间倒置或为负、回绕上界为
  负、同时/均不提供刻度参数、空轮次、刻度超出模数范围等）抛出 `ValueError`
  或 `TypeError`。

### 返回对象 `DistanceReport`（frozen dataclass）

| 字段 | 类型 | 说明 |
|---|---|---|
| `verdict` | `Verdict` | `ADMIT` / `REJECT` / `UNDECIDABLE`（均为 `str, Enum`，值为小写蛇形） |
| `relation` | `RadiusRelation` | `WITHIN` / `STRADDLE` / `BEYOND` / `EMPTY` |
| `intervals` | `tuple[Interval, ...]` | 合并后的可行距离区间并集，升序、闭区间 |
| `radius` | `Fraction` | 准入半径 |
| `feasible` | `bool` | 并集是否非空 |
| `all_within_radius` | `bool` | 整个并集是否 `≤ radius` |
| `min_distance` / `max_distance` | `Fraction \| None` | 并集最小左端点 / 最大右端点 |
| `wrap_combinations_tested` | `int` | 枚举的回绕组合总数 `(W+1)^n` |
| `wrap_combinations_feasible` | `int` | 其中联合可行的组合数 |
| `admitted` | `bool` | 等价于 `verdict is Verdict.ADMIT` |
| `distances_within_radius()` | `tuple[Interval, ...]` | 并集落在半径内的部分 |

`Interval(low: Fraction, high: Fraction)` 为闭区间，提供
`Interval.parse(lo, hi)` 与 `contains(d)`。

另有可直接复用的底层函数：`to_fraction`、`candidate_elapsed_ticks`、
`project_wrap_combo`（单回绕组合的精确投影）、`merge_intervals`。

### 最小示例

```python
from fractions import Fraction
from nearfield import assess_nearfield, Verdict

report = assess_nearfield(
    rounds=[(100, 300), (200, 400)],     # 两轮，每轮 E = 200 ticks
    modulus=10**10,
    tick_seconds=Fraction(1, 10**9),     # 1 ns / tick
    processing_delay=(Fraction(1, 10**8), Fraction(1, 50_000_000)),  # [10,20] ns
    speed=300_000_000,                   # m/s
    max_wraps=0,
    admission_radius=30,                 # m
)
print(report.intervals)
# (Interval(Fraction(27, 1), Fraction(57, 2)),)  -> [27 m, 28.5 m]
print(report.verdict is Verdict.ADMIT)               # True（28.5 ≤ 30）
```

半径恰好取 `Fraction(57, 2)`（=28.5 m）时同样 `ADMIT`——边界等号算在内；
取 `Fraction(57, 2) - Fraction(1, 1000)` 则 `REJECT/straddle`。

冲突示例：

```python
report = assess_nearfield(
    rounds=[(0, 2), (0, 3)], modulus=1000, tick_seconds="1",
    processing_delay=("0", "0"), speed="2", max_wraps=0,
    admission_radius="100",
)
report.verdict          # Verdict.UNDECIDABLE
report.intervals        # ()
```

---

## 4. 运行方法

在工作区根目录（本 README 所在目录）执行：

```bash
python3 --version          # 实测 Python 3.11.6
python3 -m unittest discover -s tests -v
python3 examples/synthetic_check.py
```

无需安装任何依赖、无需联网。测试通过 `sys.path` 引导引入根目录下的
`nearfield` 包，因此从其他目录调用测试文件亦可。

---

## 5. 验证范围与实测证据

以下结果均为本工作区在本机（macOS / Python 3.11.6）实际执行所得。

### 5.1 单元测试（题面指定命令）

命令：`python3 -m unittest discover -s tests -v`

结果：**`Ran 27 tests in 0.931s — OK`**（27/27 通过，0 失败、0 错误）。

覆盖的题面场景：

- **正常多轮场景**：两轮一致的纳秒级合成会话，手算区间 `[27, 57/2]` m，
  `R=30` 承认；两轮 `E=4`、时延 `["1/4","3/4"]`、有理字符串入参，
  区间 `[13/4, 15/4]` 且 `R=15/4` 边界承认。
- **半径边界（恰好落在半径上算在内）**：`R=上界` 时 `ADMIT`；`R=上界-1/1000`
  时 `STRADDLE/REJECT`；`R=下界`、`R=0` 配 `D=0` 等边界均有断言。
- **回绕与上界**：`M=100,(90,10)` 在 `W=0` 时无候选→不可判定，`W=1` 得
  `E=20`；`(10,20),M=100` 的候选 `[10,110,210]`；`W=2` 时同轮双轮产生
  `{2,12,22}` 三个点区间并集，`R=22` 承认、`R=13` 跨带拒绝、`R=1` 全在
  半径外。
- **交错情况**：两轮候选 `E∈{5,15}` 与 `{6,16}`、时延 `[0,2]`，仅
  `(5,6)→[4,5]` 与 `(15,16)→[14,15]` 可行，输出交错并集
  `[4,5] ∪ [14,15]`，并校验组合计数 `tested=4 / feasible=2`；时延放宽到
  `[0,12]` 时各带链状重叠，合并为单区间 `[0,15]`。
- **共同时刻刻度**：`E={2,3}`、`s∈[1,4]`、时延 `[0,2]`、`v/2=1` 时，
  共享 `s` 的联合条件把投影收紧为 `[1,4]`（逐轮独立取刻度会错误得到
  `[1,8]`）；另有 `delay_hi=1` 收缩到单点 `D=2`（`R=2` 承认）、
  `delay_hi=3/2` 得 `[3/2,3]` 两组精确断言；刻度范围 `[0.9ns,1.1ns]`
  的真实量纲用例得 `[24,63/2]`。
- **冲突→不可判定**：零时延下 `E=2` 与 `E=3` 无共同距离；`E=0` 但最小
  处理时延为正导致无解；上述必须回绕却 `W=0` 的记录。
- **输入校验**：非法模数（0、负数、非整数有理数、不可解析字符串）、负的
  `max_wraps`/浮点上界、`speed≤0`、时延区间倒置/负值、刻度区间倒置/
  非正、同时或省略刻度参数、空轮次、刻度越出模数余数范围、非法轮次项，
  均断言抛出 `ValueError/TypeError`。
- **精确性与差分**：`tests/test_differential.py` 用一条独立编写的通用
  半平面顶点求交预言机，对 10 组固定手算用例 + 120 组确定性随机有理
  用例逐一比对 `project_wrap_combo` 的端点，全部一致；另对 80 个
  确定性随机生成、已知真值 `(D, s, p_i, M, W)` 的合成会话做回放，断言
  真实距离必在输出并集中、`R=并集最大端` 必承认、`R=最小端-1/1000` 必
  不承认。

### 5.2 独立合成验证脚本

命令：`python3 examples/synthetic_check.py`

结果：**`SUMMARY: 16/16 checks passed`**，包含 8 组场景打印
（正常两轮、半径等式边界、刻度范围、回绕交错带、共享刻度耦合、两类冲突、
零刻度/零半径、120 组随机差分 `mismatches=0`）。脚本可重复运行，失败时
以非零退出码结束。

### 5.3 验证范围的边界说明

- 验证全部基于**本地合成数据与手算期望值**，未接触任何真实读头、凭据或
  网络目标；库本身也不发起任何网络/文件操作。
- 差分预言机与被测算法是同一数学模型的两种独立实现路径（临界刻度扫描 vs
  全边界顶点枚举），用于捕捉实现错误；模型本身的物理约定见第 1 节。
- 未做性能压测；组合数上界为 `(W+1)^n`，每个组合为 `O(n²)` 临界刻度、
  `O(n)` 校验，面向题面的少量轮次 / 小回绕上界完全够用。

---

## 6. 建模假设（与题面措辞的对应）

1. 时间对是读头侧的“挑战发送戳 + 已认证回执接收戳”，测量的是往返时间，
   故传播项为 `2D/v`。若实际协议是单向时间，只需把 `speed` 按两倍语义
   传入或调整公式系数，区间引擎不变。
2. 计数器读数为模 `M` 余数；`max_wraps` 约束的是**每轮**两个读取之间的
   总回绕次数（这是唯一进入往返时间的回绕）。
3. `tick_range` 的单位是“秒/刻度”，表示会话内共用的时钟刻度校准范围；
   若上游给的是频率范围（Hz），先取倒数换算为秒/刻度再传入。
4. 本层只实现题面规定的防御性距离判定，不包含、也不生成任何攻击/利用
   载荷；认证与回执真实性由上游协议保证，输入按“已通过认证”处理。
