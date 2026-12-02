# 物证标志点镜像复核库（forensic_review）

一个仅使用 Python 标准库的取证复核库。它对两台扫描仪得到的带标签整数坐标点集进行
**同标签、一一配对**，在设备标定允许的“坐标轴互换 + 正负号翻转”和给定有理数比例
候选中，求每个手性类别下满足逐轴误差的最大配对数，并分别报告：

- `preserved`：变换行列式为 `+1`，保留手性；
- `mirrored`：变换行列式为 `-1`，包含镜像/反向手性。

若两类都达到调用方要求的覆盖数，`direction` 标为 `undetermined`（方向未定），
并在两个 `ClassResult` 中各给出一组完整配对和可复算的 `Transform`。

运行环境：Python 3.11.6，无第三方依赖，不需要联网或安装包。

## 1. 运行测试

在本工作区根目录执行题面要求的命令：

```bash
python3 -m unittest discover -s tests -v
```

本次工作区实测结果：

```text
Ran 22 tests in 15.286s

OK
```

测试覆盖：

- `tests/test_geometry_matching.py`：有理数转换、48 个有符号轴映射、行列式/手性、
  变换复算与序列化、Hopcroft–Karp 匹配；
- `tests/test_samples.py`：题目要求的共面点样例、额外离面标志的镜像样例，以及
  对称的保留手性离面样例；
- `tests/test_edge_cases.py`：重名标签、乱序交错、同标签组数量不等、任一扫描仪
  漏掉标志、逐轴误差边界（等于容差接受、间隔超过两倍容差不能共同满足）、
  覆盖率阈值、非法参数和 CLI JSON；
- `tests/test_synthetic_roundtrip.py`：固定随机种子的 10 组随机有符号轴变换
  往返恢复测试。

也可以直接运行内置合成样例演示：

```bash
python3 -m forensic_review --sample all
python3 -m forensic_review --sample coplanar --json
```

实测三个内置样例的结论为：

| 样例 | 点集规模 | 保留手性最优 | 镜像最优 | 报告方向 |
|---|---:|---:|---:|---|
| 只有共面标志 `coplanar-ambiguous` | 6 / 6 | 6 | 6 | `undetermined` |
| 共面 + 离面标志，镜像导出 `offplane-mirror` | 7 / 7 | 6 | 7 | `mirrored` |
| 共面 + 离面标志，保留手性导出 `offplane-preserved` | 7 / 7 | 7 | 6 | `preserved` |

共面样例中，把源点恒为零的法向轴符号翻转，不会改变所有共面点的像，但会改变
行列式，因此两类变换可以给出相同的 6 对结果。加入 `P7=(2,4,2)` 后，镜像构造与
保留手性等价构造在该点的 z 坐标上相差 6；在 `(1,1,1)` 逐轴容差下，离面标志
可以区分两种结论。

## 2. 公开 API

### 2.1 主入口

```python
from fractions import Fraction
from forensic_review import AxisMap, Point, Transform, review_point_sets, verify_report_against_points

# Integer readings; the rational scale 3/2 is chosen so all generated B coords are integers.
points_a = (
    Point("P1", 0, 0, 0),
    Point("P2", 4, 0, 0),
    Point("P3", 0, 6, 0),
)
reference = Transform(
    axis_map=AxisMap((0, 1, 2), (-1, 1, 1)),  # determinant -1: mirror export
    scale=Fraction(3, 2),
    translation=(10, 20, 7),
)
points_b = tuple(
    Point(point.label, *(int(value) for value in reference.apply(point)))
    for point in points_a
)

report = review_point_sets(
    points_a,
    points_b,
    scales=[Fraction(3, 2)],
    tolerances=(0, 0, 0),
    required_matches=3,
)

print(report.direction)           # 三个点共面，保留/镜像可等价，因此为 undetermined
print(report.preserved.matched_count)   # 3
print(report.mirrored.matched_count)    # 3

# 使用原始点集独立复算所有配对、索引唯一性、标签、变换手性和误差。
problems = verify_report_against_points(report, points_a, points_b)
assert problems == []

print(report.to_dict())          # 全部 Rational 已序列化为字符串，可直接 json.dumps
```

`review_point_sets` 参数：

| 参数 | 说明 |
|---|---|
| `points_a`, `points_b` | 两个扫描仪的点序列。元素可为 `Point`、`{"label": ..., "x":..., "y":..., "z":...}` 或 `("标签", x, y, z)`。坐标必须是整数。 |
| `scales` | 给定的正有理数比例候选；元素可为 `int`、`Fraction`、`"3/2"`、`"1.5"`。默认 `(1,)`。 |
| `tolerances` | 三个非负逐轴容差，顺序为**目标坐标系的 `(x, y, z)`**，即轴映射后与 B 的坐标轴比较。默认 `(0, 0, 0)`。 |
| `required_matches` | 判定某一类“达到所需覆盖”的整数配对数。 |
| `required_coverage` | `[0,1]` 分数覆盖率；需求数为 `ceil(coverage * min(len(a), len(b)))`。若同时给出 `required_matches`，以 `required_matches` 为准。 |

若两者都未给 `required_matches`/`required_coverage`，默认要求覆盖较小输入点集的
全部点；一台扫描仪漏掉标志时，较小列表通常就是漏扫后的集合。

`direction` 判定：

1. `preserved.matched_count >= required_matches` 且
   `mirrored.matched_count >= required_matches`：`undetermined`；
2. 仅保留手性类达标：`preserved`；
3. 仅镜像类达标：`mirrored`；
4. 两类均不达标：`insufficient`。

无论方向如何，`report.preserved` 和 `report.mirrored` 都包含各自类别的当前最优
配对和变换；`undetermined` 时两组结果均可直接复算。

### 2.2 结果对象

- `ReviewReport`
  - `direction`、`required_matches`、`points_a_count`、`points_b_count`；
  - `preserved: ClassResult`、`mirrored: ClassResult`；
  - `coverage_ratio(result)`：相对于较小点集长度的覆盖率；
  - `verify()`：检查报告内部计数、索引/手性一致性和已存残差；
  - `to_dict()`：JSON 可序列化字典。
- `ClassResult`
  - `chirality`：`"preserved"` 或 `"mirrored"`；
  - `matched_count`；
  - `transform: Transform | None`；
  - `matches: tuple[PairMatch, ...]`；
  - `total_absolute_error`、`axis_maps_tried`、
    `translation_candidates_evaluated`；
  - `to_dict()`。
- `PairMatch`
  - `a_index`、`b_index`、`label`；
  - `residuals`：`B - (s Q A + t)` 的三个精确分数；
  - `absolute_errors`、`max_axis_error`；
  - `to_dict()`。
- `Transform`
  - 模型：`y = scale * AxisMap * x + translation`；
  - `axis_map.perm[k]` 表示输出轴 `k` 选择的源轴；`axis_map.signs[k]` 为该轴符号；
  - `determinant`、`chirality`；
  - `apply(point)`、`residuals(a,b)`、`absolute_residuals(a,b)`、
    `recompute_check(a,b,tolerances)`；
  - `to_dict()` / `Transform.from_dict(data)`。
- `AxisMap.all_maps()` 返回全部 6 个轴排列 × 8 个符号组合，共 48 个映射，其中
  行列式 `+1` 和 `-1` 各 24 个。

### 2.3 内置样例

```python
from forensic_review.samples import (
    coplanar_sample,
    offplane_mirror_sample,
    offplane_preserved_sample,
    all_samples,
)

sample = offplane_mirror_sample()
report = sample.review()
```

每个 `ForensicSample` 带有 `points_a`、`points_b`、`scales`、`tolerances`、
`required_matches`、`expected_direction` 和 `reference_transforms`，可用于复现
README 中的三个结论。

## 3. 求解方法与正确性要点

对固定的轴映射 `Q` 和比例 `s`，同标签候选边 `e=(i,j)` 对平移 `t` 的约束是一个
三维区间盒：

```text
center[k] = B[j][k] - s * signs[k] * A[i][perm[k]]
t[k] ∈ [center[k] - tol[k], center[k] + tol[k]]
```

算法枚举每个坐标轴上的区间下端点组合。若某个配对集合在某个平移下可行，则各边
区间交集非空；把每个轴的平移取为该轴所有已选边下界的最大值，仍满足全部已选边，
而该值一定是某个枚举到的下端点。因此端点枚举不会漏掉最优配对集合。

对每个候选平移：

1. 建立仅含同标签且满足逐轴误差的二分图；
2. 用 Hopcroft–Karp 求最大一一配对；
3. 记录配对数和精确残差。

得到某映射的最优配对后，还会在该配对的平移区间交集中，按各轴中心中位数并截断到
可行区间，选择最小 L1 残差的平移作为报告变换。该后处理不改变配对和可行性。

所有比例、容差、平移和残差均使用 `fractions.Fraction`，没有浮点误差；边界相等
（残差恰好等于容差）按题面“落在误差内”接受。

### 复杂度

设 `E` 为同标签候选边数（最坏 `n_A n_B`），第 `k` 轴不同下端点数为 `K_k ≤ E`。
单个 `(Q, s)` 的最坏复杂度约为：

```text
O(Kx Ky Kz · (E + E · sqrt(n_A + n_B)))
```

外层固定枚举 48 个轴映射和 `|scales|` 个比例。候选平移采用三层循环流式枚举，
不保存完整笛卡尔积。该精确方法面向标志点数量为几十以内的取证复核场景；本仓库
自动化验证使用的点集规模为 1–9 个点及 6/7 点样例。

## 4. 验证范围与限制

已用本地合成数据实际执行并通过：

- 正常保留手性、镜像导出和有理数比例；
- 共面点导致方向未定；
- 额外离面标志区分镜像/保留手性；
- 标签重名、同标签组内多个点、B 序列乱序交错；
- 任一扫描仪漏掉一个标志；
- 逐轴误差边界和不可共同满足的误差间隔；
- 覆盖率阈值、非法输入、JSON 序列化和 CLI；
- 10 组固定随机种子的变换往返。

未使用真实案件扫描仪数据，未访问网络，未读取凭据，未安装任何依赖；上述结论仅由
本工作区中的 `tests/` 断言和命令输出支持。
