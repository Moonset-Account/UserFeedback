# 离散机制隐私验收库（discrete_acceptance）

对相邻数据集对上的离散随机机制做**客户端可见回执**层面的隐私验收。输入两个
数据集各自带**有理数概率**的内部路径分布、内部路径到公开回执的映射，给定放大
倍数 `m` 与允许概率差 `delta`，对两个方向分别求所有公开事件中最大的超额概率，
并返回达到该最大值的回执集合。

> 本库只实现题面规定的防御性合规判定：精确算术 + 阈值比较。不包含、不生成、
> 也不执行任何利用、入侵、攻击或规避载荷；所有数据均为调用方提供的本地合成
> 输入，测试不接触真实账户、设备或外部系统，全程离线、无第三方依赖。

## 验收口径

对方向 `A -> B` 与任意公开事件 `S`（回执的任意集合），超额概率定义为：

```
excess_A->B(S) = P_A(S) - m * P_B(S)
```

其中 `P_A(S)` 是数据集 A 下所有映射到 `S` 中回执的内部路径概率之和。由于该式
对回执**可加**，把所有单项超额 `P_A(r) - m*P_B(r)` 严格为正的回执纳入事件、
其余排除，即得到最大超额事件（数学上唯一的正超额部分）：

- 单项恰为 0 的回执可任意加入而不改变最大值，单列为 `tied_zero_receipts`；
- 空事件恒给出超额 0，因此最大超额恒为非负；
- 方向 `B -> A` 对称独立计算；
- 当且仅当两个方向的最大超额都 `<= delta` 时，整体验收 `accepted`。

题面强调的两个情形均按此处理：

1. **两条内部路径显示成同一回执**：先按映射合并概率，再以合并后的回执质量
   比较，客户端无法区分的内部差异不会被单独计入。
2. **每项单独合格、合在一起超标**：判定针对的是最大事件（正超额回执的并集）
   而非逐回执阈值，因此 `3 个各 1/100 的超额` 在 `delta=1/50` 下会被正确判为
   不合规（并集 3/100 > 2/100）。测试
   `test_each_receipt_alone_passes_but_union_exceeds_delta` 专门锁定该行为。

## 公开 API

```python
from fractions import Fraction
from discrete_acceptance import audit_mechanism

report = audit_mechanism(
    dist0,                 # dict[路径, 有理数概率]，概率和必须恰为 1
    dist1,                 # 同上，相邻数据集 data1
    receipt_map,           # dict[路径, 客户端可见回执]，覆盖两侧全部路径
    multiplier,            # 放大倍数 m，必须为正
    allowed_delta=0,       # 允许概率差 delta，非负，默认 0（纯乘法口径）
    names=("0", "1"),      # 可选：两个数据集在报告中的名字
)
```

### 输入类型

概率 / `multiplier` / `allowed_delta` 接受且仅接受精确有理数形式：

- `int`、`fractions.Fraction`；
- 有理数字符串：`"1/3"`、`"2"`；
- `(分子, 分母)` 整数二元组；
- **`float` 一律拒绝**（二进制浮点无法保证阈值比较精确，`bool` 同样拒绝）。

回执可以是任意可哈希对象（字符串、整数、元组等），因此可以把
`(状态, 重试次数, 返回值)` 这类**客户端实际能看到的整组回执**作为一个单元
比较；重试次数、拒答、最终返回值只要对客户端可见，就应编码进回执本身。

### 返回结构（均为冻结 dataclass）

| 对象 | 关键字段 / 方法 |
| --- | --- |
| `MechanismAuditReport` | `multiplier`、`allowed_delta`、`forward`、`backward`、`accepted`、`direction(from, to)` |
| `DirectionAudit` | `direction`、`max_excess`、`attaining_receipts`（frozenset）、`tied_zero_receipts`、`receipt_masses`、`allowed_delta`、`accepted`、`event_excess(事件)` |
| `ReceiptMass` | `receipt`、`mass_from`、`mass_to`、`per_receipt_excess` |

另有辅助函数 `aggregate_receipts(distribution, receipt_map)`，把单侧路径分布
聚合成 `{回执: 概率}`。输入规格非法时统一抛出 `MechanismSpecError`
（`ValueError` 子类），错误信息标明具体路径/参数。

## 运行方法

要求 Python 3.11.6（仅用标准库 `fractions`、`dataclasses`、`unittest`，无需
安装任何依赖）：

```bash
python3 -m unittest discover -s tests -v
```

隔离模式（`-I`，忽略环境变量与用户站点包）下需显式给出工作区路径：

```bash
python3 -I -c "import sys, unittest; \
sys.path.insert(0, '$PWD'); \
suite = unittest.TestLoader().discover('$PWD/tests'); \
raise SystemExit(0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1)"
```

## 验证范围

`tests/` 下 4 个模块共 33 个测试，全部使用本地合成的有理数分布：

- `test_core_directions.py`：同分布零超额、紧乘法界（打平点）、单边回执、
  确定性机制同/异回执、聚合辅助函数；
- `test_merging_and_events.py`：多路径共享回执的合并、单项合格但并集超标、
  **对全部 8 个公开事件暴力枚举**验证达标集与最大值、零超额回执的可选性、
  `delta` 边界等号放行、两个方向独立、零概率路径；
- `test_inputs_and_arithmetic.py`：int/Fraction/字符串/二元组四种输入等价、
  分数乘数精确性、循环小数无浮点漂移、float 被拒、复合元组回执（含重试/拒答
  字段）、自定义数据集名、冻结结构、辅助函数校验；
- `test_validation_and_e2e.py`：概率不归一/为负、映射缺项/多余路径、m 非正、
  delta 为负、非法有理串、布尔值、不可哈希回执、非法 names、非映射输入，以及
  一个含首次成功/重试/拒答整组回执的端到端验收场景。

实测结果：普通模式与 `python3 -I` 隔离模式下均为 `Ran 33 tests ... OK`；
另以独立暴力枚举脚本交叉核对过最大超额值（脚本为一次性用途，已删除）。

## 边界与限制

- 路径空间与回执空间按有限离散集合处理；不支持连续输出。
- 概率必须**严格**归一到 1（精确分数相等），不做近似归一化。
- 回执必须可哈希；不可哈希对象无法构成公开事件，直接报错。
- 库只做判定与量化，不建议任何调整机制以规避检测的做法。
