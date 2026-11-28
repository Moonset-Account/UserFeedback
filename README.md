# layout_diff — 两版消息布局的静态差异审查

设备队同时维护旧版(A)与新版(B)消息布局。本工具只做静态差异审查:
在两版**约定的共同兼容范围**内,逐条报文比较两版能否给出**相同的许可结论**,
并以**区间 + 字段标识**报告语义分歧的位置、涉及的约束分支,以及应收紧的兼容声明。

纯 Python 3.11(开发验证版本 3.11.6),仅使用标准库,无第三方依赖。

## 审计输入(模型假设)

审查只依赖题面列出的声明信息:

| 信息 | 模型 |
| --- | --- |
| 字段声明(名称/偏移/长度) | `Field(name, offset, length, unit)` |
| 长度单位 | `Unit.BITS` / `Unit.BYTES`(同时作用于偏移与长度) |
| 低位有效的补齐规则 | 取值右对齐;声明值与解码值都按字段长度掩码,高位视为补齐被忽略 |
| 条件字段约束 | `Constraint(label, condition, requirement)`:条件成立时要求必须成立 |
| 参与许可判定的字段 | `Layout(..., decision, decision_fields)` |
| 共同兼容范围 | `CompatDecl`:layout 名 → 字段名 → 枚举取值集合(每个值 ≤ 16 位) |

一条物理报文(非负整数,位 0 为最低位)属于共同兼容范围,当且仅当两版各自
解码出的所有**已声明**字段取值都落在对应取值域内。许可结论 =
所有条件约束满足 **且** 判定表达式为真。

## 公开 API

```python
from layout_diff import (
    Unit, Field, Constraint, Layout, CompatDecl,   # 声明模型
    review, ReviewReport, DivergenceCase,          # 审查与报告
    intervals_of, ReviewLimitError,                # 工具与异常
)

report = review(layout_a, layout_b, compat_decl, enum_limit=2_000_000)
print(report.format())
```

- `review(layout_a, layout_b, compat, enum_limit=...) -> ReviewReport`
  在共同兼容范围内穷举比较两版许可结论。候选空间超过 `enum_limit` 时抛出
  `ReviewLimitError`(应先收紧兼容声明或显式提高上限)。
- `ReviewReport` 字段:
  - `compatible: bool` — 两版是否处处结论一致;
  - `examined: int` / `common_range_empty: bool` — 实际考察的报文数;范围为空时
    一致是**空虚**的,报告会显式警告;
  - `divergences: tuple[DivergenceCase, ...]` — 每条分歧报文的解码值、两版结论、
    被触发/被违反的约束分支标识;
  - `divergent_fields: {layout: {field: ((lo, hi), ...)}}` — 分歧取值的区间投影;
  - `triggered_branches` / `violated_branches: {layout: (label, ...)}` — 分歧实例
    涉及的条件约束分支;
  - `tightening: {layout: {field: ((lo, hi), ...)}}` — 建议收紧后的允许区间。
- `intervals_of(values)` — 整数集合压缩为有序闭区间列表。

## 精确处理的边界情形

- **字段复用**:两版字段可覆盖相同物理位(同名不同形、异名同位均可),各自独立解码。
- **零长选段**:`length == 0` 的字段不覆盖物理位,解码恒为 0,精确参与判定;
  其声明域按掩码规则归一到 `{0}`。
- **跨整数边界的比较**:字段提取使用任意精度整数位移,跨字节/跨 16 位字边界
  无截断误差;比较按完整整数值进行。
- **局部差异抵消**:只比较最终许可结论。两个字段各自解码不同、但经判定表达式
  相互抵消(如交换位置后求和不变)时,整体判定一致,不误报。

## 收紧建议的可靠性

`tightening` 按字段投影给出:从每个字段的(掩码后)声明域中剔除该字段在所有
分歧报文中出现过的取值。由于任何分歧报文的每个字段取值都属于对应投影,剔除
投影后的声明域乘积中不可能再出现分歧报文——即**按建议收紧后两版必然一致**
(可能偏保守,但可靠)。该性质由 `TestFieldReuse.test_tightening_is_sound`
实测验证:应用收紧建议后重新 `review`,`compatible` 为真。

## 运行方法

```bash
cd <本工作区>
python3 -m unittest discover -s tests -v
```

## 验证范围(tests/test_review.py,27 个用例,全部实测通过)

- **正常场景**:完全相同的两版布局一致;同位异名字段复用一致;字节单位与位
  单位声明等价;低位有效补齐(0x1F 落入 4 位字段按 0x0F 处理)。
- **分歧检出与区间报告**:字段长度不一致(4 位 vs 5 位)时,分歧区间精确为
  `B.x ∈ [16,23]`、`A.x ∈ [0,7]`,并给出收紧建议 `B.x <- [0,15]∪[24,31]`。
- **零长选段**:恒解码为 0;不可能的判定要求(`z != 0`)被检出为处处分歧,
  分歧取值精确为 `{0}`,收紧后该字段无允许取值。
- **跨整数边界**:位 12..19 的跨字字段与拆分的高低半字节判定等价性;判定不
  对称时分歧区间精确落在边界两侧(`[1,16]` 与 16 的倍数单点)。
- **抵消(交错)情形**:x/y 物理位置互换但判定对交换对称(`x+y>=10`)时整体
  一致;判定不对称(`x+2y>=10`)时同一互换被正确检出分歧。
- **条件约束分支**:`kind==1 → ext>=1` 约束下,分歧实例精确为
  `{kind:1, ext:0}`,报告包含被触发/被违反的分支标识 `ext-required` 及收紧建议。
- **边界**:共同兼容范围为空时报告空虚一致并警告;枚举规模超限抛出
  `ReviewLimitError`;非法声明(负重叠、超 16 位域值、未声明的判定字段)被拒绝。
