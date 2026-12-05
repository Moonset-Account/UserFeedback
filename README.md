# 小网络容量求解库

在共享无线介质上，给定一组固定路由流的有理需求、经过的有向链路、
每条链路独占时的速率，以及允许并发的链路组，求解：

1. 所有流能**等比放大的最大倍数 α\***；
2. 一帧时长按有理比例切给各并发组的**具体时长** `t_g`；
3. 每条链路的**非负价格** `p_l`，使任一允许组单位时长创造的总价格
   `Σ_{l∈g} p_l` 有共同上界 `q`，并用同一组价格证明 α 再大就供不起来。

全程使用 Python 标准库 `fractions.Fraction` 做精确有理运算，
线性规划由本库自带的有理单纯形求解，不安装任何第三方依赖。

## 目录结构

```
src/capacity/
  model.py      # 输入数据模型与校验（Flow / NetworkProblem）
  simplex.py    # 通用精确有理单纯形（Bland 规则，max c·x s.t. Ax<=b, x>=0）
  solver.py     # 容量 LP 的构造、求解、对偶价格提取与证书核验
tests/          # unittest 测试（合成数据，纯本地离线）
scripts/smoke.py# 题面风格端到端冒烟脚本
```

## 数学模型

帧长归一化为 1。变量为放大倍数 `alpha` 与每组占用时长 `t_g`。

**原问题（primal）**

```
maximize alpha
s.t.  Σ_g t_g ≤ 1                                   # 帧时长
      对每条流 f:
          alpha·d_f ≤ Σ_g a_fg · t_g                # 流需求
      alpha, t_g ≥ 0
```

服务系数 `a_fg = Σ(c_l : l 在 f 的路径上且 l 属于组 g)`：
组 g 工作单位时间时，f 路径上每条被组覆盖的链路都按其独占速率 c_l
为该流提供速率-时间服务，按链路相加；组内各链路同时独立工作。

**对偶问题（dual）**

```
minimize q
s.t.  Σ_f λ_f·d_f ≥ 1                               # alpha 列
      对每个组 g:  Σ_{l∈g} p_l ≤ q                  # t_g 列
      q, λ_f ≥ 0
```

其中 `λ_f` 是流 f 需求约束的对偶变量，链路价格定义为

```
p_l = c_l · Σ(λ_f : l 在 f 的路径上)
```

强对偶给出 `α* = q*`。价格证书的证明逻辑：任何候选调度若能满足
放大倍数 α′ 的全部需求，把各流约束乘以 λ_f 求和可得

```
α′ · Σ_f λ_f·d_f  ≤  Σ_g t′_g · (Σ_{l∈g} p_l)  ≤  q · Σ_g t′_g  ≤  q
```

左边归一化约束 ≥ 1，因此 `α′ ≤ q = α*`。同一组价格直接给出上界。

## 公开 API

```python
from capacity import Flow, NetworkProblem, solve, certify, weak_duality_ceiling
from capacity import solve_tableau, UnboundedError  # 通用单纯形
```

- `Flow.build(name, demand, path)`：构造一条流；`demand` 接受
  `int` / `str`（如 `"3/2"`）/ `Fraction`，拒绝 `float` 与 `bool`。
- `NetworkProblem.build(links, flows, groups)`：校验并构造问题；
  `links` 为 `{链路名: 速率}`，`groups` 为链路名元组的序列。
- `solve(problem) -> CapacitySolution`，字段与方法：
  - `alpha: Fraction`：最大等比放大倍数；
  - `durations: tuple[Fraction, ...]`：每个并发组的帧时长（和 ≤ 1）；
  - `time_price: Fraction`：帧约束对偶价格 q（= α\*）；
  - `flow_weights: tuple[Fraction, ...]`：各流对偶权重 λ_f；
  - `link_prices: dict[str, Fraction]`：链路价格 p_l；
  - `group_price_sum(g)`、`flow_weighted_demand()`、`flow_slack()`、
    `link_supply()`、`link_load()`、`link_active_time()`、
    `achieved_rates()`、`required_rates()` 等账目查询。
- `certify(solution) -> Certification`：独立重算原问题可行性、
  对偶可行性、价格定义一致性、强对偶与互补松弛；`ok` 为布尔，
  `violations` 列出全部不满足项，`raise_on_violation()` 可直接断言。
- `weak_duality_ceiling(solution, durations, alpha)`：用同一组价格
  核验任意候选调度，返回价格收入、需求计价与 `alpha_upper_bound`。
- `solve_tableau(A, b, c)`：通用有理单纯形，返回最优解、目标值、
  全部检验数（松弛变量列即对偶变量）与基变量下标；无界抛
  `UnboundedError`，负右端项抛 `ValueError`。

## 运行方法

要求 Python 3.11+（开发与验证使用 3.11.6），仅用标准库。

```bash
# 运行全部测试
python3 -m unittest discover -s tests -v

# 端到端冒烟（隔离模式，不加载当前目录的同名模块）
python3 -I scripts/smoke.py
```

## 验证范围

所有输入均为本地合成数据，不接触真实账户、设备或外部系统，
不包含任何攻击、漏洞利用或绕过类测试。35 个 unittest 用例覆盖：

- **通用单纯形**：单约束/多约束顶点、有理系数精确值、多次转轴、
  无界检测、退化（零右端项）下 Bland 规则有限终止、负右端项拒绝、
  检验数非负与基变量完整性；
- **容量正常场景**：单链路单流、两条链路分时（时间片切分）、
  两条链路同帧并发、串联多跳路径、三链路三交错组多次转轴；
- **边界与退化**：无任何组覆盖路径（α\*=0）、组只覆盖部分路径、
  非紧约束流 λ=0 的退化对偶、帧时长互补松弛、字符串分数输入、
  全部输出均为 `Fraction`、重复求解确定性；
- **价格证书**：每个允许组 `Σ p_l ≤ q`、`Σ λ_f d_f ≥ 1`、
  `q = α*` 强对偶、被使用组与紧流的互补松弛（精确等式）；
- **弱对偶**：最优时长下上界恰为 α\*，次优时长上界严格更小，
  把 α 调大 1/1000 时价格不等式被破坏；
- **随机性质测试**：固定种子生成 40 个随机小网络，独立重算每条流
  的服务账并枚举全部组价格上界；另对 3 链路全部 7 个非空子集组
  做完整证书核验；
- **输入校验**：空链路/空路径/空组、非正速率或需求、未知链路引用、
  重复链路、重复流名、`float` 输入拒绝。

## 建模口径说明

服务系数按流路径上被组覆盖的链路速率**求和**，这是与题目对偶口径
（链路价格 `p_l = c_l·Σ λ_f`、组价格为链路价格之和）严格对应的
加性模型：每条 (流, 链路) 占用在流级约束中独立计价。`certify`
以流级服务约束作为可行性判据；`link_slack()` 等链路级账目仅作
信息展示，因为多跳路径会在同一条链路上被多条流约束重复计价。
