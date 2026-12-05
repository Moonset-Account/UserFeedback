# plate_match — 脱落铭牌冲孔工装匹配库

一个纯 Python 3.11（标准库，无第三方依赖）的小规模匹配库，用于把脱落铭牌上
可辨认的实孔与候选冲孔工装批次的标签孔位做一对一匹配，枚举全部可行对照，
并给出全件共用的三项误差（横向偏移 `tx`、纵向偏移 `ty`、刀具磨损 `w`）的
可行区间。

## 模型与约定

- **标签孔 `LabeledHole`**：名义中心 `(x, y)`（精确点）与名义直径 `diameter`。
  个别孔允许未贯穿，因此标签孔可以不被任何实孔使用。
- **实孔 `RealHole`**：已看清的孔中心（精确点）与孔径测量区间
  `[diameter_low, diameter_high]`。所有实孔必须全部被匹配，且每个标签孔
  至多匹配一个实孔（注入式一对一）。
- **工装批次 `ToolingBatch`**：批次 id 与一组标签孔。
- **朝向 `Orientation`**：夹具允许的四种逆时针旋转，`0deg / 90deg / 180deg /
  270deg`（见 `DEFAULT_ORIENTATIONS`）。对标签孔坐标旋转后再与实孔比对。
- **三项共同误差**（每件工装全件共用）：
  - 横向偏移 `tx`、纵向偏移 `ty`：实孔中心 = 旋转后标签中心 + `(tx, ty)`。
    孔中心按可辨认精确点处理，因此单个解里二者为点值（退化区间
    `[tx, tx]`、`[ty, ty]`）；跨多个解时报告包络区间 `tx_range / ty_range`。
  - 刀具磨损 `w`：采用加性孔径模型
    `实测孔径 = 名义直径 + w`。
    单个配对的可行磨损为
    `[diameter_low - nominal, diameter_high - nominal]`；
    一个完整解要求所有配对磨损区间的交集非空，该交集即解的共同磨损区间；
    跨解报告包络 `wear_range`。
- **磨损方向**（`WearDirection`）：
  - `POSITIVE`：可行磨损区间整体严格大于 0（只允许 `w > 0`）；
  - `NEGATIVE`：可行磨损区间整体严格小于 0（只允许 `w < 0`）；
  - `NEUTRAL`：区间包含 0（`w == 0` 可行，端点恰好触零也算中性）。
- **相反磨损方向排除**：同一组合中若一个配对要求 `POSITIVE`、另一个要求
  `NEGATIVE`，该组合被排除并记录原因 `opposite_wear_direction`。数学上这等价
  于磨损交集为空，库中同时保留独立的交集检查，对“同号但不相交”的情况记录
  `empty_wear_intersection`，两类原因可区分。

## 算法

对每个候选批次、每种朝向做带回溯的深度优先枚举（实例规模小，可完整枚举，
从而支持“多解时哪些实孔归属已确定”的聚合）：

1. 按实孔顺序逐个分配未使用的标签孔，保证注入性；
2. 第一个配对确定共同 `(tx, ty)`，后续配对的隐含偏移必须与其一致
   （容差 `tol=1e-9`），否则记录 `translation_mismatch` 并剪枝；
3. 出现正/负磨损方向对立时立即记录 `opposite_wear_direction` 并剪枝；
4. 逐步求磨损区间交集，提前为空则记录 `empty_wear_intersection` 并剪枝；
5. 所有实孔分配完成即得到一个 `MatchSolution`。

聚合阶段汇总全部解：某实孔在所有解中都指向同一标签则进入
`BatchMatchResult.determined`，否则进入 `ambiguous`；同时给出三项误差的
跨解包络区间。实孔数多于标签孔数时直接判定不可行
（`no_injective_assignment`）。

## 公开 API

```python
from plate_match import (
    # 数据模型
    Interval, LabeledHole, ToolingBatch, RealHole,
    HolePairing, MatchSolution, BatchMatchResult, Exclusion, WearDirection,
    # 朝向
    Orientation, DEFAULT_ORIENTATIONS,
    ORIENTATION_0, ORIENTATION_90, ORIENTATION_180, ORIENTATION_270,
    # 匹配入口
    match_batch, match_batches,
    # 单配对与磨损工具
    evaluate_pairing, wear_interval_for, wear_direction_for,
    check_wear_compatibility,
    # 排除原因常量
    REASON_NO_INJECTIVE_ASSIGNMENT,
    REASON_TRANSLATION_MISMATCH,
    REASON_OPPOSITE_WEAR_DIRECTION,
    REASON_EMPTY_WEAR_INTERSECTION,
)
```

- `match_batch(batch, real_holes, orientations=DEFAULT_ORIENTATIONS, tol=1e-9)
  -> BatchMatchResult`：枚举单批次全部可行解，含 `determined / ambiguous /
  tx_range / ty_range / wear_range / exclusions`。
- `match_batches(batches, real_holes, ..., include_infeasible=False)
  -> list[BatchMatchResult]`：批量匹配；默认只返回可行批次，置
  `include_infeasible=True` 时附带不可行批次及其排除诊断。
- `check_wear_compatibility(pairings) -> (ok, intersection, reason)`：
  独立校验一组配对的磨损方向与交集。
- 所有数据类均为冻结（frozen）dataclass，输入非法时抛 `ValueError`。

### 最小示例

```python
from plate_match import (
    LabeledHole, ToolingBatch, RealHole, match_batch,
)

batch = ToolingBatch("B1", (
    LabeledHole("L1", 0, 0, 10),
    LabeledHole("L2", 10, 0, 12),
    LabeledHole("L3", 0, 10, 15),   # 未贯穿，可留空
))
reals = [
    RealHole("R1", 2, 3, 10.4, 10.6),
    RealHole("R2", 12, 3, 12.4, 12.6),
]
result = match_batch(batch, reals)
result.feasible                       # True
result.determined                     # {'R1': 'L1', 'R2': 'L2'}
result.tx_range                       # Interval(low=2.0, high=2.0)
result.ty_range                       # Interval(low=3.0, high=3.0)
result.wear_range                     # Interval(low=0.4, high=0.6)
```

## 运行方法

需要 Python 3.11（开发与验证使用 3.11.6），无需安装任何依赖：

```bash
python3 -m unittest discover -s tests -v
```

## 验证范围

全部测试仅使用进程内合成数据，离线运行，不接触真实账户、设备或外部系统，
也不包含任何攻击/绕过类内容。`tests/test_matcher.py` 覆盖：

- 区间相交/触零/为空、磨损方向分类与单配对磨损区间；
- 四种朝向的精确旋转矩阵；
- 正常单解匹配（含一个未贯穿标签孔）、聚合区间与归属判定；
- 四朝向逐一构造可行板并回验偏移与磨损；
- 题面规定的相反磨损方向组合排除（含“单孔各自可行、组合非法”的针对性
  用例），以及同号但磨损区间不相交的独立排除；
- 边界：磨损区间端点恰好相触退化为点区间、中性区间与正向区间的两种组合；
- 共同偏移不一致、同位置实孔的注入性失败、实孔多于标签孔；
- 同朝向两种对照（全部实孔归属未定）与唯一直径锚点固定全部归属；
- 跨四朝向多解时仅锚点实孔归属确定、其余实孔列出多标签；
- 多批次过滤（默认隐藏不可行批次 / `include_infeasible` 附带诊断）；
- 输入校验：重复标签/批次 id/实孔 id、非法直径区间、空输入等；
- 8 个固定随机种子的合成往返性质测试：随机生成标签布局、朝向、偏移、
  磨损与部分未贯穿孔，断言真值对照必被枚举、所有枚举解都满足几何与磨损
  约束。

最近一次本地执行结果：`Ran 23 tests ... OK`（全部通过）。

## 目录结构

```
plate_match/
    __init__.py      # 公开 API 再导出
    model.py         # 数据模型、区间、磨损方向、结果与排除原因
    orientation.py   # 四种夹具朝向与旋转
    matcher.py       # 回溯枚举、剪枝与跨解聚合
tests/
    test_matcher.py  # 合成数据单元测试
README.md
```
