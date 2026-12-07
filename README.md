# 保密档案封套分配：统一可见容量分布下的最低邮资方案

收件人只能看到封套的总长度（即所选封套的容量）。给定每类档案的真实长度分布、
可购的离散封套容量与各自邮资，本仓库求解如下优化问题：

- 为**每个类别、每个正概率真实长度**分配选择各封套的概率（小实例用指定分母
  `D` 的整数份额精确表示：概率 = `n / D`，`n` 为非负整数且每行份额之和为 `D`）；
- 封套容量必须 **不小于** 档案真实长度（装得下）；
- 所有类别对外呈现的**容量分布必须逐容量完全一致**（精确相等，而非近似）；
- 在所有可行方案中最小化**期望邮资**；
- 零概率真实长度直接略过（即使它大到没有任何封套能装下也不影响求解）；
- “所有档案都用同一个最大封套”永远可行（天然满足一致性并隐藏真实长度），
  但邮资可能很高；本求解器找到更便宜的混合方案。

核心求解器为**纯 Python 标准库**实现，所有等式与费用均使用
`fractions.Fraction` 精确运算；另附基于 SciPy HiGHS 的连续概率 LP 模式，
用于较大实例与交叉验证（可选依赖，缺失时仅该模式不可用）。

## 运行方法

环境：Python 3.11.6（仅用标准库即可运行全部核心功能与绝大多数测试；
连续 LP 测试在装有 scipy 1.13.1 的本机环境中运行，缺失时自动 skip）。

```bash
# 运行全部测试（题目规定的验收命令）
python3 -m unittest discover -s tests -v

# 运行内置的本地合成演示（经典预算权衡算例）
python3 -m envelope_plan
```

不需要联网、不需要安装依赖、不接触任何真实账户或外部系统；所有输入均为
进程内的合成数据。

## 公开 API

包名 `envelope_plan`，在工作区根目录下即可导入（测试文件也会自行把根目录
加入 `sys.path`）。

```python
from fractions import Fraction
from envelope_plan import solve, solve_integer, solve_continuous, Envelope, verify_plan

distributions = {
    "A": {1: 1},                       # 类别 A：真实长度恒为 1
    "B": {1: Fraction(1, 2), 3: Fraction(1, 2)},  # 类别 B：长度 1/3 各半
}
envelopes = [(2, 1), (4, 5)]          # (容量, 邮资)；也接受 Envelope(...) 或 dict

plan = solve_integer(distributions, envelopes, denominator=2)
# 或统一入口：solve(distributions, envelopes, mode="integer", denominator=2, budget=None)
# 连续模式：solve_continuous(distributions, envelopes, budget=None)

plan.expected_postage          # Fraction(3)：最优期望邮资（精确）
plan.expected_postage_float   # 3.0
plan.visible["A"]              # {2: Fraction(1,2), 4: Fraction(1,2)}
plan.visible["B"]              # 与 A 完全相同
plan.shares["B"][3]            # (0, 2)：长度 3 只能用容量 4
plan.shares["B"][1]           # (2, 0)：长度 1 全部走容量 2
plan.shares["A"][1]           # (1, 1)：A 必须复刻同一可见分布
report = plan.check()          # VerificationReport(ok=True, errors=[])
report_dict = plan.report()   # 可 json.dumps 的复核报告（分数转字符串）
```

输入约定：

- `distributions`：`{类别 id: {真实长度(正整数): 权重}}`。权重接受 `int`、
  `float`（按十进制字面量精确转换，如 `0.1 -> 1/10`）、`Fraction` 或
  `"1/3"` 形式的字符串；每个类别内部自动归一化。权重为 `0` 的长度被跳过；
  某类别没有任何正权重长度时抛 `InputError`。
- `envelopes`：`Envelope(capacity, postage)`、`(capacity, postage)` 二元组，
  或 `{"capacity": ..., "postage": ...}`（兼容 `length/size`、`cost/price`
  别名）。容量为正整数，邮资非负（同样接受有理数字符串/浮点）。
  相同容量的多个封套自动合并为该容量下**最低邮资**（可见的只有容量），
  合并数量记录在 `Plan.merged_duplicate_capacities`。
- `denominator`：正整数 `D`，每个 `(类别, 长度)` 的条件选择都是和为 `D` 的
  非负整数份额拆分；默认 `12`，题目示例使用 `2/3/4` 等小分母。
- `budget`：可选的期望邮资上限（精确有理数）；丢弃超过预算的方案，
  若无可行方案抛 `InfeasibleError`。

异常：`EnvelopePlanError` 为基类；`InputError` 表示输入非法；
`InfeasibleError` 表示某正概率长度装不进任何封套，或预算下无可行方案。

`Plan` 主要字段：`denominator`、`envelopes`（按容量升序）、`class_ids`、
`weights`（归一化权重，供独立复核）、`shares[cid][length]`（按封套顺序的
整数份额元组）、`probabilities[cid][length]`（`Fraction(n, D)`）、
`visible[cid][capacity]`（每类精确可见分布 `q`，含零分量）、
`signature`（`S = D·q` 的精确向量）、`expected_postage`、
`states_per_class`（每类 DP 状态数，便于评估规模）。

## 算例与直觉

内置演示（`python3 -m envelope_plan`）：

| 封套容量 | 邮资 | 能装的长度 |
|---|---|---|
| 2 | 1 | 长度 1 |
| 4 | 5 | 长度 1、3 |

类别 A 只有长度 1；类别 B 一半长度 1、一半长度 3。长度 3 被迫使用容量 4，
因此 B 的可见分布中容量 4 至少占 `1/2`；优化把 B 的全部长度 1 走便宜的
容量 2，并要求 A 以 `1/2` 对 `1/2` 拆分来复刻同一分布。结果：

```
各类对外呈现的容量分布：A {容量2: 1/2, 容量4: 1/2}
                         B {容量2: 1/2, 容量4: 1/2}
最优期望邮资: 3；全部使用最大封套的基线邮资: 5；节省 2
独立复核: 全部约束通过 [OK]
```

这正对应题面最后一句：统一用同一个大封套虽能掩盖真实长度，期望邮资却是 5；
利用“短档案走便宜小封套、长档案走大封套”的交错分配并让各类边际分布一致，
可把期望邮资降到 3。

## 算法与正确性

1. **精确建模**：把每类权重化为公共分母 `W_k` 下的整数计数 `m_{k,l}`
   （`w_{k,l} = m_{k,l}/W_k`，各类权重归一化后求和为 1）。
2. **份额枚举**：对每个正概率 `(k,l)`，枚举把 `D` 份分给所有“装得下”的
   封套的全部非负整数组合（隔板递归），得到完整的 `J` 维份额向量。
3. **类内动态规划**：按长度逐组转移，累计整数台账
   `T_k[j] = Σ_l m_{k,l}·n_{k,l,j}`；同一 `T` 只保留一条实现链。
   状态数为组合规模，小实例（`D≤6`、数个长度/封套）下为数千至数万。
4. **跨类精确交集**：类 `k` 的可见分布由规范化签名
   `S_k = T_k / W_k`（逐分量 `Fraction`）决定，而 `q = S/D`。
   所有类别签名集合的交集就是全部满足“可见分布完全一致”的方案。
5. **最优选择**：期望邮资 `E = (1/D)·Σ_j S_j·p_j`；`D` 为公共因子，
   在交集中取 `Σ S_j p_j` 最小者（`Fraction` 精确比较，平局按字典序
   确定性选择），再沿父链重建每类每长度的份额。
6. **独立复核**：`verify_plan` 从 `Plan` 存储的份额与权重重新计算：
   份额非负整数且和为 `D`、拟合约束、概率 = 份额/`D`、逐类 `q`、
   跨类完全相等、期望邮资一致、预算约束；`Plan.check()` 返回报告。

正确性证据（见下节测试）包括：与**独立穷举预言机**（用
`itertools.product` 枚举所有类别所有长度的全部份额组合，另写一套归一化
与等式判断）在固定算例和 48 个随机小实例上的最优值逐一相等；连续 LP
模式在解析算例上得到相同最优值，并在随机实例上验证
“整数网格最优 ≥ 连续 LP 最优”的包含关系。

连续模式（`envelope_plan/continuous.py`，可选 scipy）直接构造 LP：
变量为所有条件概率 `a_{k,l,j}` 与共享可见分布 `q_j`，约束包括每行和为 1、
对每个类别 `q_j = Σ_l w_{k,l} a_{k,l,j}`（这组等式本身强制各类可见分布
一致）、`Σ q_j = 1` 与拟合上界，目标 `min Σ p_j q_j`，由 HiGHS 求解。

## 验证范围

实际执行命令：`python3 -m unittest discover -s tests -v`
（Python 3.11.6，macOS，本机已装 numpy 1.26.3 / scipy 1.13.1）。
最近一次运行结果：**Ran 34 tests — OK**，全部通过。

| 测试文件 | 覆盖内容 |
|---|---|
| `tests/test_solver.py`（22 项） | 经典预算权衡算例的精确份额/可见分布/最优邮资（D=2 与 D=3 的 1/3 算例）；单类别按最便宜可装封套分配；单封套退化分布；**零概率长度跳过（含零权重且超大无封套的长度）**；正概率超长长度抛 `InfeasibleError`；重复容量合并取最低邮资；预算恰为最优/预算过紧/预算宽松；重复运行确定性；**三类别长度-容量交错**（容量 2/3/5、长度 1–4 的嵌套边界，解析最优 q=(0,1/2,1/2)、E=6、大封套基线 10）；`report()` JSON 安全；`verify_plan` 对合法/篡改份额/篡改邮资的判定；各类非法输入校验；统一入口与未知模式 |
| `tests/test_bruteforce.py`（4 项） | 独立穷举预言机：经典算例、交错算例、D=1 算例的最优值相等；**48 个固定种子随机合成小实例**（1–2 类、1–2 个长度、1–2 个容量、D∈{1,2}、随机整数权重与邮资）DP 最优值与全量枚举最优值逐一相等且方案通过复核 |
| `tests/test_continuous.py`（6 项，无 scipy 时 skip） | LP 在经典/1/3/交错算例上的解析最优值；可见分布跨类一致；3 组随机结构上整数最优不低于 LP 最优；预算不可行与超长长度报错 |
| `tests/test_cli.py`（2 项） | `python3 -m envelope_plan` 演示文本包含关键精确结果与复核通过标记；`main()` 返回 0 |

此外曾用临时脚本做过（脚本验证后已删除，未留在仓库）：3 类 × 4–5 长度 ×
5 封套在 D=2/4/6/12 下的性能与复核（D=6 约 0.6 秒、最大类状态约 1.8 万；
D=12 约 22 秒、状态约 24 万，说明精确 DP 面向题面所述“小实例”，更大规模
应使用 `mode="continuous"` 或减小分母）；`α=1/7`、D=7/14/21/42 时整数
最优 `31/7` 与连续 LP 最优一致（差异仅为浮点舍入 ~1e-15）；20 个随机中等
实例整数/LP 不等式与复核均通过；预算等于最优可行、低于最优正确拒绝。

**未覆盖/限制**：未做大规模（D 很大、长度/封套很多）的整数枚举性能保证；
连续模式依赖可选 scipy（缺失时测试跳过、核心功能不受影响）；邮资与权重
支持有理数但极端分母会增大 `Fraction` 与状态规模；本仓库只实现题面规定的
防御性/优化逻辑，全部数据为本地合成，不包含也不运行任何攻击、利用或绕过
载荷。

## 目录结构

```
workspace/
├── README.md
├── envelope_plan/
│   ├── __init__.py        # 公开 API 导出（solve / Plan / Envelope / 异常 ...）
│   ├── solver.py          # 纯标准库精确整数份额 DP + 独立复核 + 统一入口
│   ├── continuous.py      # 可选 scipy HiGHS 连续概率 LP
│   ├── cli.py             # 内置合成演示的文本报告
│   └── __main__.py        # python3 -m envelope_plan
└── tests/
    ├── test_solver.py     # 精确求解器：正常/边界/交错/校验/复核
    ├── test_bruteforce.py # 独立穷举预言机 + 随机合成实例
    ├── test_continuous.py # 连续 LP 交叉验证（scipy 可选）
    └── test_cli.py        # 命令行演示冒烟测试
```
