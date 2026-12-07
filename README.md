# sourceattr —— 可变采样率存证副本的归源模块

## 1. 问题与模型

现场有一条原始整数采样带 `x[0..N-1]` 和一条用可变采样率导出的存证副本
`y[0..M-1]`。导出设备只在**标记边界**改变步长，步长取自给定的有理数集合，
跨边界继续使用累积的分数相位；每个输出样本由相邻原样本**线性插值**后按指定
整数规则舍入得到。

本模块在一个**有限的起始相位候选集**下，穷举所有能把副本**逐样本重放**出来的

* 起始相位，以及
* 分段常量步长序列，

并对“争议样本”给出每套解释所引用的原带区间与并集。当重复/平坦波形导致多解
时，返回多套解释，且每一套都能独立、完整地重放出同一条副本。

### 1.1 精确重放不变式

全程使用 `fractions.Fraction` 精确有理运算，**拒绝任何浮点输入**，分数相位与
有理步长不会累积舍入误差。

副本索引按标记边界划分为若干常量步长段，记 `owner(k)` 为样本 `k` 所属段，
`s(j)` 为段 `j` 选定的步长，则位置序列满足

```
t[0]   = 起始相位（来自候选集）
t[k+1] = t[k] + s(owner(k + 1))
```

即：**到达样本 `k+1` 所用的步长，是拥有 `k+1` 的那一段的步长**。在边界处，
设备在产出新段首个样本前切换到新步长，而累积的分数相位原样跨边界延续；同一段
内部步长恒定。

位置 `t` 的取值：

* `t` 为整数：直接取原样本 `x[t]`；
* 否则在 `x[floor(t)]` 与 `x[floor(t)+1]` 之间线性插值；
* 再按所选整数规则舍入。位置超出 `[0, N-1]` 视为越界，该解释被剪枝。

### 1.2 舍入规则（全部精确，无浮点）

| 规则名 | 含义 |
| --- | --- |
| `floor` | 向下取整（不大于该值的最大整数） |
| `ceil` | 向上取整（不小于该值的最小整数） |
| `trunc` | 向零取整 |
| `half_up` | 四舍五入，平局远离零 |
| `half_even` | 四舍六入，平局取偶数（银行家舍入，默认） |

负数平局（如题面涉及的 `-11/2`）在各规则下的结果均有测试覆盖。

## 2. 公开 API

```python
from sourceattr import (
    attribute,        # 核心：穷举所有一致解释 + 争议区间
    replay,           # 给定相位与每样本步长，重放一条副本
    positions,        # 给定相位与每样本步长，求精确有理位置序列
    ambiguous_pair,   # 歧义时取出两套不同但都能完整重放的解释
    Explanation,      # 数据类：start_phase / steps / positions
    DisputedReference, # 数据类：copy_index / intervals / union
    AttributionResult,# 数据类：explanations / disputed / is_ambiguous ...
    AttributionError, # 非法输入或重放越界
    round_value,      # 对单个 Fraction 做精确整数舍入
    ROUNDERS,         # 规则名 -> 舍入函数
)
```

### 2.1 `attribute(...)`

```python
result = attribute(
    band,                       # list[int] / tuple[int]，长度 >= 2
    copy,                       # list[int] / tuple[int]，非空
    start_phases=[...],         # 有限、非空、非负的有理起始相位候选
    allowed_steps=[...],        # 非空、严格为正的有理步长集合
    segment_boundaries=(b1,b2), # 可选，严格递增且 < len(copy) 的边界下标
    rounding="half_even",       # 见上表
    disputed_indices=None,      # 默认：所有解释间引用不一致的下标
)
```

有理输入接受 `Fraction`、`int`、有理数字符串（`"1/3"`、`"2"`）或
`(分子, 分母)` 元组（元素也可是有理数字符串）；重复候选自动去重。

返回 `AttributionResult`：

* `explanations`：`Explanation` 元组，每个含
  `start_phase`、`steps`（长度 `M-1`，`steps[k]` 为到达样本 `k+1` 的步长）、
  `positions`（长度 `M` 的精确有理位置）；
* `is_ambiguous`：解释数大于 1；
* `disputed`：每个争议下标的 `DisputedReference`，含
  `intervals`（每套解释引用的 `[i, i+1]` 闭区间；整数落点退化为点 `(i, i)`）、
  `union`（合并后的覆盖区间）、`integer_citation()`（全部解释一致落在某整数
  下标时返回该下标，否则 `None`）；
* `replay_explanations(band)`：用每套解释重新合成副本，便于断言“逐样本重放”。

无任何一致解释时 `explanations` 为空；此时若显式查询争议下标会抛出
`AttributionError`。

### 2.2 `replay(...)` / `positions(...)`

```python
positions(start_phase, steps, count)          # -> list[Fraction]，长度 count
replay(band, start_phase, steps, count=..., rounding=...)  # -> list[int]
```

`steps` 长度至少 `count - 1`；位置越界抛 `AttributionError`。

## 3. 运行方法

环境：Python 3.11.6，仅使用标准库（`fractions`、`dataclasses`、`math`、
`unittest`），**无第三方依赖、无需联网、不安装任何包**。

在工作区根目录运行：

```bash
python3 -m unittest discover -s tests -v
```

## 4. 目录结构

```
workspace/
├── README.md
├── sourceattr/
│   ├── __init__.py     # 公开 API 导出
│   ├── core.py         # 精确插值、分段穷举 DFS、争议区间、replay/positions
│   └── rounding.py     # 五种精确整数舍入规则
└── tests/
    ├── test_rounding.py    # 舍入规则，含负数平局 -11/2 等边界
    ├── test_core.py        # 多段步长、边界相位延续、插值、剪枝、越界
    ├── test_ambiguity.py   # 周期/平坦波形多解、两套完整重放、争议并集
    └── test_validation.py  # 非法输入、浮点拒绝、边界与零分母校验
```

## 5. 本地合成数据验证范围

全部数据均为测试内手工/经公开 `replay` 构造的合成整数带，**不接触真实账户、
设备或外部系统，不含任何攻击、利用或绕过载荷**。已用实际执行与断言覆盖：

1. **正常重放**：单段与三段（两个边界）场景，相位、每样本步长、位置序列与
   副本逐样本一致，并能由解释反推出完全相同的副本。
2. **分数相位跨边界延续**：段内常量步长、边界切换步长但相位连续累积；验证
   `t[k+1] = t[k] + s(owner(k+1))`。
3. **线性插值与精确落点**：分数位置走相邻原样本插值；整数位置直接取原样本，
   引用区间退化为点。
4. **五种舍入规则**：含 `±5/2、±7/2、±9/2、±11/2` 等精确平局与非平局，覆盖
   floor/ceil/trunc/half_up/half_even 的差异；并验证同一副本在 half_even 下
   可达、在 floor 下不可达，而 floor 解释对其自身副本可达。
5. **交错/剪枝**：段内多个候选步长，错误分支在后续样本处被剪枝；平坦尾部
   产生两套都能完整重放的真实歧义，换成差异化尾部后收敛为唯一解释。
6. **重复波形歧义**：周期为 2 的交替带，相差整周期的两个起始相位给出两套逐
   样本相同的重放；`ambiguous_pair` 返回两套不同解释，争议下标给出各解释的
   引用区间、合并并集与整数引用判定。
7. **越界与参数校验**：位置超出原带、空候选、非正步长、负相位、浮点输入、
   非法有理字符串、零分母、非递增/越界边界、未知舍入规则、越界争议下标等，
   均抛出 `AttributionError`（未知舍入规则在 `round_value` 下抛 `ValueError`）。

### 实测证据

最近一次 `python3 -m unittest discover -s tests -v` 结果：

```
Ran 33 tests in 0.004s

OK
```

### 未覆盖/局限

* 搜索为有限候选集上的穷举 DFS（随段数与候选步长数组合增长），面向题面的
  小规模归源；未对超大输入做专门的复杂度工程优化。
* 起始相位候选必须由调用方显式给定，模块不自行从连续实数空间生成相位。
* 仅处理一维整数采样带；不涉及真实采集设备、网络或外部服务。
