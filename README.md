# copysource —— 页源核对库

给定候选原稿的刻度位置、若干份复印件的候选复印路径、同一册必须共用的机器
序列，以及各页可见刻度的观测，判断：

* 每页的**可能原件集合**；
* 哪些页对**必然同源**；
* 哪些页对**必然不同源**；
* 哪些页对**待定**——并为每个待定页对保留“同源”与“不同源”两份复核凭据。

## 几何模型

复印机每过一代，对横向、纵向分别按各自的**有理倍率**缩放，然后**立即**
按机器规则舍入到整点；舍入之后才允许**整数平移**裁边。题面明确要求
“同一机器连过两次要逐次舍入”，因此库绝不把两代倍率相乘后一次性舍入。

```
x_{k+1} = round_half_up(x_k * scale_x) + dx_k   (dx_k 为整数)
y_{k+1} = round_half_up(y_k * scale_y) + dy_k
```

* 舍入规则固定为 **half-up**（四舍五入，.5 向正无穷进位），
  即 `round_half_up(x) = floor(x + 1/2)`。例如 `5/2 -> 3`，`-5/2 -> -2`。
* 所有坐标、倍率均使用 `fractions.Fraction`，舍入判定精确，无浮点误差。
* 页面级的裁边平移 `(dx, dy)` 是**未知整数**，由求解器从观测反推。

## 语义约定

* **共用机器序列**：每册给出若干代；每代是一个“允许机器集合”。一个可能世界
  会为整册选定**一条具体序列**（每代选一台机器），册内所有页面都必须实现这
  同一条序列，而不能各页各选一条。
* **候选复印路径**：每页可给出多条路径，每条路径必须与共用序列逐代兼容
  （代数一致、每代机器在允许集合内）。与共用序列不兼容的路径会被拒绝，并在
  结果中给出拒绝原因。
* **编号匹配**：带编号的观测刻度必须对上编号相同的模型刻度；无编号刻度
  （`label=None`，表示编号看不清）可以对上任意尚未被占用的模型刻度。
* **单射**：观测页上每个可见刻度都必须命中不同的模型刻度。
* **页对判定**：同册页对在“同一具体机器序列”下比较；跨册页对两个册各自独立
  选序列，只比较可能原件集合。判定分四类：

| status | 含义 |
| --- | --- |
| `always_same` | 每个可能世界下两页都来自同一原稿（必然同源） |
| `never_same` | 每个可能世界下两页都不来自同一原稿 |
| `undetermined` | 两种关系都有成立的可能世界，附两种凭据 |
| `no_hypothesis` | 至少一页没有任何可满足解释 |

## 公开 API

```python
from fractions import Fraction
from copysource import (
    Tick, CandidateOriginal, Machine, MachineSequence, Booklet,
    Offset, CandidatePath, Page, solve,
)
```

* `Tick(x, y, label=None)` —— 刻度；`x/y` 为 `Fraction`/int/`"p/q"`，`label` 可空。
* `CandidateOriginal(original_id, ticks)` —— 候选原稿，刻度通常带编号。
* `Machine(name, scale_x, scale_y)` —— 一台复印机设置，倍率为正有理数。
* `MachineSequence(steps)` —— 逐代允许机器集合，`steps` 为若干元组，每元组若干
  `Machine`。
* `Booklet(booklet_id, machine_sequence)` —— 一册及其共用机器序列。
* `Offset(dx=0, dy=0)` —— 某一代舍入后的整数平移（可选）。
* `CandidatePath(path_id, machines, offsets=())` —— 一条候选复印路径；`offsets`
  若给出，长度必须等于 `machines` 长度。
* `Page(page_id, booklet_id, candidate_paths, ticks)` —— 页面观测。

主入口：

```python
result = solve(originals, booklets, pages)
```

`SolveResult` 的属性与方法：

| 成员 | 说明 |
| --- | --- |
| `result.pages[page_id].possible_originals` | 该页可能原件 id 元组（升序） |
| `result.possible_originals` | `{page_id: (original_id, ...)}` |
| `result.pages[page_id].options` | 每个可能假设的完整解释（路径、原稿、dx/dy、刻度对应） |
| `result.pages[page_id].by_sequence` | 每条可行机器序列下该页的原稿集合 |
| `result.pages[page_id].rejected_paths` | 被拒绝的路径及原因 |
| `result.necessary_same_pairs` | 必然同源页对 |
| `result.never_same_pairs` | 必然不同源页对 |
| `result.undetermined_pairs` | 待定页对 |
| `result.pair(a, b)` | 单个页对的 `PairVerdict` |
| `result.booklets[id]` | 该册的可行机器序列与是否可满足 |
| `result.to_dict()` | 全部结果的 JSON 可序列化结构 |

待定页对的 `PairVerdict.evidence` 恒为两条：`relation="same"` 与
`relation="different"`，每条都带两页的完整 `PageOption`（机器序列、路径、
原稿、裁边平移、刻度对应），复核员可据此逐步核对。

辅助函数（也对外导出）：`round_half_up`、`coerce_fraction`、`apply_path`、
`apply_steps`、`transform_ticks`、`find_translations`、`tick_from_specs`。

## 运行方法

需要 Python 3.11.6；无第三方依赖。

```bash
python3 -m unittest discover -s tests -v
```

## 验证范围

测试全部使用本地合成数据（`tests/_helpers.py` 按同一几何模型渲染观测）。
已覆盖：

* `tests/test_rounding.py`：half-up 平局方向、正负数舍入、逐次舍入与一次性
  乘倍率的差异、代间整数平移、拒绝 `float`/`bool` 入参。
* `tests/test_matching.py`：编号锚定平移、错编号不可行、重复编号兜底、
  无编号刻度的单射匹配、每个可见刻度必须命中模型、非整数平移不成立、
  结果排序确定性。
* `tests/test_solver.py`：唯一原稿、必然同源、必然不同源、三页两两判定、
  待定页对的“同源/不同源”双凭据、册内共用机器序列导致的拒绝与可满足情形。
* `tests/test_sequences.py`：册级序列必须被所有页同时实现、同名不同倍率不算
  同一条序列、序列不可满足的原因分类。
* `tests/test_edge_cases.py`：多代逐次舍入反例（合并倍率无法复现）、非整数
  裁边不成立、跨册页对、输入校验（重复 id、未知册、偏移长度）与 JSON 序列化。

未验证 / 明确不做的部分：

* 不读取或生成任何真实公文、不联网、不安装依赖；所有数据为合成数据。
* 未做性能基准；规模上限取决于可能的平移候选与机器序列笛卡尔积，
  当前实现对每条允许序列、每条候选路径、每个原稿独立求解，适合中小规模
  核对。候选序列数量为各代允许机器数的乘积，若有大量可选机器需注意组合增长。
* 舍入规则只实现题面所需的 half-up 一种；其它机器规则不在本库范围内。
