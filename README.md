# 联合认证有效期复核（federated_time）

对接入方（只记录整数秒时间桶）上报的一次或多次认证观察，结合发证方
（十分之一秒精度）已验签的生效/失效时刻、续发声明的会话分段、接入方已知
时钟误差，以及双方对上界是否包含的约定，判定该次认证是**确定有效**、
**确定失效**还是**边界待复核**，并返回可采信区间与不确定边界的来源。

纯标准库实现，无第三方依赖，仅使用 Python 3.11 标准库语法。

## 1. 时间模型与推导

内部统一以**十分之一秒（decisecond, ds，1 s = 10 ds）的整数**为刻度，
真实时间线视为连续，因此区间端点可以独立配置包含性。

- 发证方时刻：整数 ds；生效边界 `not_before` 约定为包含，失效边界
  `not_after` 的包含性由双方约定（`not_after_inclusive`）。
- 接入方时间桶：桶 `n` 表示接入方时钟读数 `R` 满足
  `n ≤ R < n + 1`（单位：秒）。
- 已知时钟误差 `s`（秒）：真实时刻 `T` 与读数满足 `|R − T| ≤ s`。

合并「秒桶量化」与「时钟误差」两个不确定性来源，桶 `n` 对应的所有
可能真实时刻构成允许区间：

```
A = [10·n − s_ds, 10·(n+1) + s_ds)      （下界包含、上界不包含）
```

其中 `s_ds` 为误差按**半数向上（half-up）**取整后的 ds 数，保证声明的
容忍误差不会因取整被悄悄缩小（例如 0.06 s → 1 ds，0.04 s → 0 ds）。

## 2. 三态判定规则

对每个观察，取其允许区间 `A` 与所属会话分段窗口 `V`：

| 条件 | 判定 |
| --- | --- |
| `A ⊆ V`（所有允许真实时刻均有效） | `CERTAIN_VALID` 确定有效 |
| `A ∩ V = ∅`（没有任何允许真实时刻有效） | `CERTAIN_INVALID` 确定失效 |
| 部分相交（边界把 `A` 切成有效/失效两侧） | `BOUNDARY_PENDING` 边界待复核 |

- 可采信区间（credible interval）= `A ∩ V`，按分段分组返回，**不同分段的
  区间永不合并**。
- 待复核时返回 `BoundarySource`，标明是 `not_before` 还是 `not_after`
  边界、边界时刻及其包含性、允许区间端点、桶秒数与量化后的误差。
- 切点语义：若 `A` 与 `V` 仅在一个边界点相切，只有该点**同时被两边包含**
  才构成待复核（此时该单点是唯一可采信时刻）；若边界点被任一侧排除，
  交集为空，按确定失效处理并给出 `before_not_before` / `after_not_after`
  / `empty_window` 原因。
- 续发只覆盖其声明的会话分段：每个观察只与自己绑定分段的窗口比较，
  旧凭证窗口不会被续发延长到另一个分段；分段间声明空隙内的观察不能
  借用任何其他分段的时间。

### 题意两个关键读数的结论（零误差、窗口 `[10.0 s, 20.0 s)`）

- **恰好落在失效整秒的读数**：桶 20 = `[20, 21)`，与排除点 `T=20.0 s`
  不相切包含 → 确定失效；若约定上界包含，则只有 `T=20.0 s` 单点可采信
  → 边界待复核。
- **秒桶内部的读数**：桶 19 = `[19, 20)` 整体位于排除点之前 → 确定有效；
  桶 9 = `[9, 10)` 不包含 `T=10.0 s` → 确定失效。引入误差后允许区间
  跨界时，同样的桶会转为边界待复核。

## 3. 公开 API

```python
from federated_time import (
    Interval,            # 连续时间区间值对象（ds 端点 + 双端包含性）
    Segment,             # 声明的会话分段：id + not_before/not_after(ds) + 上界包含约定
    Observation,         # 接入方观察：绑定分段 id + 整数秒桶 + 可选 label
    Verdict,             # CERTAIN_VALID / CERTAIN_INVALID / BOUNDARY_PENDING
    BoundaryKind,        # NOT_BEFORE / NOT_AFTER
    InvalidReason,       # BEFORE_NOT_BEFORE / AFTER_NOT_AFTER / EMPTY_WINDOW
    BoundarySource,      # 待复核边界的结构化来源
    ObservationReview,   # 单观察复核明细
    ReviewResult,        # 聚合结果（总判定 + 明细 + 可采信区间 + 边界来源）
    review_authentication,          # 主入口
    bucket_allowed_interval,        # 桶 + 误差(ds) -> 允许真实区间
    skew_to_deciseconds,            # 误差秒数 -> half-up 量化 ds
)
```

### 主入口

```python
review_authentication(
    segments: list[Segment],        # 原凭证窗口 + 每个续发覆盖分段，id 唯一
    observations: list[Observation],# 每个观察绑定一个已声明分段
    skew_seconds: float,            # 已知绝对时钟误差，非负
) -> ReviewResult
```

`ReviewResult` 字段：

- `verdict`：聚合判定。全部观察确定有效才为确定有效；全部确定失效才为
  确定失效；其余（含任何待复核、或判定混合）均为边界待复核。
- `observation_reviews`：每个观察的允许区间、可采信区间、边界来源与失效原因。
- `credible_intervals`：`{segment_id: (Interval, ...)}`，按分段分组、不跨段合并。
- `boundary_sources`：本次认证全部待复核边界的扁平汇总。

非法输入（空分段/空观察、重复分段 id、观察引用未声明分段、负误差）抛出
`ValueError`。

## 4. 使用示例

```python
from federated_time import Segment, Observation, review_authentication, Verdict

# 原凭证分段 A：[10.0s, 20.0s)；续发分段 B：[25.0s, 30.0s]（上界包含）
segments = [
    Segment("A", not_before_ds=100, not_after_ds=200, not_after_inclusive=False),
    Segment("B", not_before_ds=250, not_after_ds=300, not_after_inclusive=True),
]

result = review_authentication(
    segments,
    [Observation("A", bucket_second=19, label="inside-bucket"),
     Observation("A", bucket_second=20, label="at-expiry")],
    skew_seconds=0.0,
)
assert result.verdict is Verdict.BOUNDARY_PENDING  # 一有效 + 一失效 => 待复核
```

## 5. 运行方式

要求 Python 3.11.6（开发与验证环境）。在工作区根目录执行题目指定命令：

```bash
python3 -m unittest discover -s tests -v
```

独立穷举校验脚本（0.01 s 网格，独立于单测断言重新推导三态）：

```bash
python3 scripts/verify_bruteforce.py
```

说明：`python3 -I`（隔离模式）不会把当前目录加入 `sys.path`，需要显式
设置 `PYTHONPATH`（如 `PYTHONPATH=. python3 -I -m unittest discover -s tests`）；
本沙箱对带引号的环境变量赋值有权限限制，因此上面的标准命令为推荐入口。

## 6. 验证范围

全部为本地合成数据，无联网、无凭据读取、无依赖安装；本库只实现题面规定
的防御性时间判定，不包含任何验签、利用或攻击载荷。

`tests/`（52 个用例，全部通过）覆盖：

- `Interval`：端点逆序拒绝、退化空区间/单点区间、包含性感知的 `contains`
  /`intersect`/`is_subset_of`、不相交区间交集、秒级格式化。
- 桶与误差模型：零误差/带误差的允许区间公式、half-up 量化、负误差拒绝。
- **恰好落在失效整秒的读数**：上界排除→确定失效；上界包含→单点待复核；
  误差使允许区间跨界→待复核；误差后仍完全越界→确定失效。
- **秒桶内部读数**：整体在窗口内→确定有效；桶端点与生效/失效边界相切的
  四种包含性组合；误差使桶跨界→待复核及可采信前缀；零长度窗口两种约定。
- 时钟误差：把确定有效/失效翻转为待复核的上下界两侧、深内部桶抗大误差、
  单观察同时跨两条边界产生两个 `BoundarySource`。
- 续发分段隔离：声明空隙内的观察不能借用续发时间、同一读数绑定不同分段
  得到不同判定、可采信区间按分段分组且永不合并、续发失效点的包含约定。
- 聚合：全有效/全失效/混合/有效+待复核的总判定，边界来源扁平汇总。
- 输入校验：空输入、重复分段 id、未知分段引用、负误差、负秒桶支持。

`scripts/verify_bruteforce.py` 以 0.01 s 网格对 22 个合成场景穷举允许区间
内的每个真实时刻、独立计算窗口归属，再与库的三态判定和边界来源逐一对照，
实测全部一致（输出 `BRUTEFORCE OK`）。

### 已知边界与取舍

- 误差小于 0.05 s 且不足半个 ds 时按 half-up 量化为 0 ds；这是 ds 刻度下
  的保守取整规则，已在文档与测试中显式固定。
- 时间以 epoch 相对值表示，允许负秒桶/负端点（合成数据需要），不涉及时区。
- 输入的生效/失效时刻假定已验签，本库不做任何密码学校验。
