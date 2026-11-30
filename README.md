# capderive — 受限运行时能力派生模块

为沙箱分配器实现的**防御性**能力（capability）派生模块。它枚举有限指数 / 尾数字宽
下所有合法编码，在访问游标的整个合法移动范围内重建能力边界，只接受始终覆盖子对象、
不越出父能力、且不暴露任何受限邻段的派生，并按“额外暴露字节最少、编码值最小”择优。

模块只做题面规定的边界与权限判断，不包含任何利用、入侵或规避逻辑；无网络、无第三方
依赖，仅使用 Python 3.11 标准库。

## 编码与重建约定

能力是半开区间 `[base, end)` 加一个权限位掩码。一个编码包含三个无符号字段：

| 字段 | 宽度 | 含义 |
| --- | --- | --- |
| 指数 `E` | `e_bits` | 端点粒度 `G = 2**E` |
| 基尾数 `B` | `m_bits` | 截断基端点的余数 `B * G` |
| 尾尾数 `T` | `m_bits` | 截断尾端点的余数 `T * G` |

1. **对齐窗周期**：默认为自然窗 `P = 2**(E + m_bits)`，保证 `2**m_bits` 个尾数对应
   互不相同的余数。可通过 `period` 参数显式约定，但必须是 `G` 的整数倍且
   `P >= 2**m_bits * G`；支持常数、按指数的映射或回调。
2. **按游标重建截断端点**：对每个截断端点 `x`，取所有与 `x` 模 `P` 同余的地址中，
   距离当前游标最近的一个（`nearest_congruent`）。游标恰好位于两个同余地址正中间时
   **取小地址**（等距取小），实现基于 floor 除法，负地址同样确定。
3. **跨窗还原**：游标越过对齐窗边界时，最近同余地址自然落到相邻窗口，即“还原为距
   游标最近的同余地址”。
4. **尾端点周期展开**：重建后若 `end <= base`，按约定周期整体向前累加 `P`，直到
   `end > base`，保证半开区间非空。

## 派生判定（对每一个合法游标位置）

一个候选编码只有在**全部**合法游标下同时满足才被接受：

- `base <= child_lo` 且 `end >= child_hi`（始终覆盖子对象半开区间）；
- `parent.base <= base` 且 `end <= parent.end`（始终在父界内）；
- `[base, end)` 与任一禁止暴露邻段不相交（半开区间相交判定）；
- 子权限是父权限的子集（权限只能收窄；请求了父能力没有的位直接判输入错误）。

择优规则：

1. 主指标 `worst_extra_bytes = max_cursor ((child_lo - base) + (end - child_hi))`，
   即在所有合法游标下额外暴露字节的最坏值，越小越好；未覆盖子对象的候选该指标按 0
   计并由覆盖失败原因拒绝，不参与择优。
2. 平局按打包编码值 `(E << 2m) | (B << m) | T` 取小者。

无解时返回 `success=False` 的 `DerivationResult`（`derive_or_raise` 则抛
`DerivationFailure`）。诊断中包含：每个编码在哪些**极大连续游标段**失败、每段的
原因集合（`child_not_covered` / `parent_overflow_low` / `parent_overflow_high` /
`forbidden_overlap`）、失败游标计数，以及失败游标最少的若干“最接近可行”的编码，
直接指出是哪段游标使看似可行的编码放宽了边界。

## 公开 API

```python
from capderive import (
    Capability,            # Capability(base, end, permissions)
    Encoding,              # 具体编码 (exponent, base_mantissa, end_mantissa, ...)
    DerivedCapability,     # 胜出派生：capability / encoding / worst_extra_bytes
    DerivationResult,      # success, derived, valid_candidates, candidates, failure
    CandidateReport,       # 单个编码的完整诊断（failure_runs、reason_counts 等）
    FailureRun,            # 极大连续失败游标段（含原因集合）
    DerivationFailure,     # 无解异常，带 closest / candidates / reason_totals
    derive_capability,     # 主入口，返回 DerivationResult（不抛无解异常）
    derive_or_raise,       # 便捷入口，无解时抛 DerivationFailure
    reconstruct,           # 单编码、单游标的 (base, end) 重建
    nearest_congruent,     # 最近同余地址（等距取小）
)
```

`derive_capability(parent, child_range, cursor_range, forbidden, e_bits, m_bits,
child_permissions=None, period=None)`：

- `parent: Capability`
- `child_range: (lo, hi)` 子对象所需半开区间，必须在父界内
- `cursor_range: (lo, hi)` 游标合法移动范围，**闭区间**整数域，必须落在
  `[parent.base, parent.end)` 内
- `forbidden: list[(lo, hi)]` 禁止暴露的半开邻段，不得与子区间相交
- `e_bits` / `m_bits`：指数位宽与每个尾数的位宽，均为正整数
- `child_permissions`：缺省继承父权限；给定位掩码时必须是父权限子集
- `period`：`None`（自然窗）、正整数、`{E: P}` 映射或 `E -> P` 回调

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

仅依赖标准库，无需安装任何包，也不需要联网。

## 验证范围

`tests/test_capability_derivation.py` 共 33 个测试，覆盖：

- **原语规则**：最近同余地址、正中点等距取小（含负地址）、非法周期拒绝；
- **重建边界**：单窗精确截断、跨窗还原、等距取小、尾端点按周期向前展开、
  字段位宽与显式周期校验、显式周期改变对齐窗；
- **正常派生**：精确命中 `[8,16)`、多指数精确平局按编码值取小、权限继承与收窄、
  单游标位置、`(额外字节, 编码值)` 排序、映射 / 回调形式的显式周期；
- **跨窗与交错**：游标跨越多个对齐窗时逐点独立复核覆盖与父界；两侧禁邻下的可行
  编码与被禁邻封死的无解场景；多禁邻、多游标段；
- **无解诊断**：窄父界 + 跨窗游标必然无解，校验失败游标段为极大连续段、原因标签
  齐全、`derive_or_raise` 抛出携带 `closest` 诊断的异常；
- **权限**：请求父能力缺失的权限位被拒，子集掩码不会引入新位；
- **输入校验**：子区间 / 游标越界、空或反向区间、禁邻与子区间相交、非法位宽、
  非法显式周期；
- **模糊不变量**：固定随机种子生成 25 组合成场景，用测试内独立实现的重建逻辑逐
  编码、逐游标交叉核对主模块输出，验证重建一致、区间恒非空、失败游标集合与极大段
  划分一致、候选总数恰为 `2**e_bits * 2**m_bits ** 2`、择优排序与权限继承正确。

所有断言均来自实际执行；最近一次 `python3 -m unittest discover -s tests -v`
结果为 `Ran 33 tests ... OK`。

## 目录结构

```
capderive/
  __init__.py      # 公开 API 再导出
  encoding.py      # 编码、重建、校验、择优与无解诊断
tests/
  test_capability_derivation.py
README.md
```
