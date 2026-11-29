# 分段对时模块（录音机口令标记对齐）

法证复核场景：两台录音机各自中途暂停过，且可能以略有不同的速度录制。
本模块把现场口令标记在两条音轨之间对应起来：按已知暂停断点把每轨切成
连续段，段内用**斜率受限的线性映射** `b = slope · a + offset` 对齐，
同类口令按次序匹配、每个标记至多用一次。

仅使用 Python 标准库，在 Python 3.11.6 上验证。设计规模：每轨每段至多
约 12 个标记（小批次）。

## 匹配规则与目标

- 暂停断点 `p` 切开时间轴；`pos >= p` 的标记归入暂停之后的段。A 的第 k
  段与 B 的第 k 段配对（两轨段数必须一致，否则抛 `ValueError`）。
- 候选匹配必须**保序**、**类别相同**、每个标记至多用一次。
- 可行性门限：存在斜率范围内的 `(slope, offset)`，使每对 matched 标记的
  残差都不超过两者定位误差之和（`error_a + error_b`）。
- 目标优先级：① 匹配数最多；② 最大残差最小。
- 同等最优（匹配数相同且最大残差相同）却把口令配到不同位置的方案，
  **全部**列在 `SegmentResult.solutions` 中。

## 公开 API（`alignment.py`）

| 名称 | 说明 |
| --- | --- |
| `Marker(pos, label, error=0.0)` | 标记：样点位置（沿轨非递减）、口令类别（可重复）、定位误差（≥0） |
| `align_segment(markers_a, markers_b, slope_range, *, max_solutions=512, segment_index=0)` | 对齐单个连续段，返回 `SegmentResult` |
| `align_tracks(markers_a, pauses_a, markers_b, pauses_b, slope_range, *, max_solutions=512)` | 按暂停断点分段并对齐两条完整音轨，返回 `AlignmentResult` |
| `SegmentResult.solutions` | 全部同等最优方案（`SegmentSolution` 元组） |
| `SegmentResult.primary` | 确定性选出的代表方案（字典序最小） |
| `SegmentResult.is_ambiguous` / `match_count` | 是否存在多个同等最优对应 / 匹配数 |
| `SegmentSolution.slope / offset / max_residual` | 该方案的拟合参数与最大残差 |
| `SegmentSolution.pairs` | `MatchedPair(a_index, b_index, label, a_pos, b_pos, residual)`，段内下标 |
| `SegmentSolution.unmatched_a / unmatched_b` | 未匹配的段内下标（漏记等） |
| `AlignmentResult.segments / total_matches / is_ambiguous` | 各段结果与汇总 |

`slope_range` 为 `(lo, hi)`，要求 `0 < lo <= hi`。`max_solutions` 为同等
最优方案枚举上限，触顶时 `SegmentResult.truncated` 为 `True`（列表可能
不完整）。

## 运行方法

```bash
# 在工作区根目录执行
python3 -m unittest discover -s tests -v
```

## 验证范围（tests/test_alignment.py，23 个用例，全部实测通过）

- **题面要求场景**：重复两次的口令 `GO` 按次序正确配对、一处漏记
  （`STOP` 未被 B 轨记录）进入 `unmatched_a`
  （`TestRequiredScenario`）。
- **分段对时**：两轨各含一个暂停断点、两段斜率/偏移不同（1.01+20 与
  1.02 段），逐段恢复参数并校验残差在联合容差内；标记恰好落在断点上时
  归入后一段；两轨段数不一致报错（`TestSegmentedTracks`）。
- **小批次满额**：每轨 12 个标记、类别周期重复、一处漏记、容差内噪声，
  匹配 11 个且斜率/偏移复原（`TestFullBatch`）。
- **同等最优枚举**：同一口令被配到不同位置的全部方案（B 轨三个 `GO`
  对 A 轨两个 `GO` 给出 2 种对应；单标记双候选）；枚举上限截断标志
  （`TestAmbiguityEnumeration`）。
- **约束与边界**：类别不同不匹配；定位误差门限（容差不足时满配不可行）；
  保序（不出现交叉配对）；斜率范围之外的真实速度导致满配不可行；
  残差最小化作为决胜目标（残差 5.0 的方案被残差 0.5 的方案淘汰）；
  空轨；斜率恰好取到范围端点（`TestConstraints`、`TestBasicAlignment`）。
- **输入校验**：位置乱序、负误差、空类别、非法斜率范围、断点非递增、
  非 `Marker` 输入均抛异常（`TestInputValidation`）。

## 假设与限制

- 段间对应按断点顺序一一配对；两轨段数不一致时拒绝并抛错（对应关系
  本身有歧义，不猜测）。
- 容差取两标记定位误差之和；容差是硬门限，残差最小化在可行斜率区间
  内进行。单对标记总能精确拟合（残差 0），容差门限只在 ≥2 对时起作用。
- 拟合参数不唯一时（如单对标记），取斜率最接近 1.0 的解（两台录音机
  速度相近的先验）。
- 搜索为带回溯的枚举加剪枝，面向每段 ≤12 个标记的小批次；病态数据下
  由 `max_solutions` 兜底并置 `truncated`。
