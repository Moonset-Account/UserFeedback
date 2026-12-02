# atlas_guard — 隔离桌面图集布局核验与修整模块

隔离桌面的合成器把不同租户的矩形纹理放进同一套多级图集缓存。
`atlas_guard` 在发布前做两件事：

1. **布局核验**：对每个“公开纹理”的每条允许有理采样坐标，按给定仿射映射
   复算每一级的双线性四邻域与精确权重，判定实际读取的纹素属于本租户、
   其他租户还是未初始化格子，并输出可逐步复算的坐标轨迹；
2. **修整规划**：从给定空闲矩形中选择「复制边带」或「搬移整块」动作，
   在所有允许采样都只读取本租户的约束下，求**总改写格子数最小**的方案，
   并对修复后的布局重新核验。

只使用 Python 3.11 标准库（`fractions` / `dataclasses` / `json` /
`argparse` / `unittest`），无第三方依赖、无网络访问。

---

## 1. 坐标与采样约定（复算口径）

- 第 `L` 级图集尺寸为 `width × height`，纹素整数索引
  `(x, y)`，`0 ≤ x < width`、`0 ≤ y < height`。
- 采用**纹素中心坐标空间**：纹素 `(x, y)` 的中心坐标就是 `(x, y)`，
  该格覆盖 `[x−1/2, x+1/2] × [y−1/2, y+1/2]`。
- 有理采样坐标 `q=(u,v)`（JSON 中可用 `"3/4"` 字符串或数字）经该级
  仿射映射 `p = A_L(q) = (a·u + b·v + e, c·u + d·v + f)`
  得到中心坐标 `p=(px,py)`。全部系数与中间量都是 `Fraction`，无浮点误差。
- 双线性四邻域：
  `x0=floor(px), y0=floor(py), x1=x0+1, y1=y0+1`，
  `fx=px−x0, fy=py−y0`；四角权重依次为
  `(1−fx)(1−fy)`、`fx(1−fy)`、`(1−fx)fy`、`fx·fy`，权重和恒为 1。
  **权重恰为 0 的角点不计入读取**（例如采样点正好落在纹素中心线上时，
  另一列/行的两个角点被丢弃）。
- **层级权重范围** `weight_ranges[L]=[lo,hi]` 表示该层在层级插值中可能
  取得的贡献权重区间；只要 `hi>0`，该层就必须参与核验（保守覆盖所有允许
  混合）。未给范围时，凡提供了仿射映射的层级都按权重 1 逐级别核验。
  另有 `evaluate_mip_pair(layout, sample, mip)` 给出连续 mip 坐标下
  相邻两层的精确混合权重：`mip=1/2` 时两层权重均为 `1/2`，两层都计算；
  `mip` 为整数时权重为 0 的上层被省略。
- 归属分类（对每个非零权重角点的**实际读取格**）：
  - `safe_own`：格子仅由本纹理的矩形或已存在复制边带覆盖；
  - `other_tenant`：格子被其他纹理/租户的矩形覆盖（记录外源
    `texture_id` / `tenant_id`）；
  - `uninitialized`：格子在图集内但不属于任何矩形/边带；
  - `outside_atlas`：邻格索引超出该级图集范围。
- **边缘复制规则**（每个放置可声明，也可用场景级 `edge_rules` 按纹理给
  默认值）：
  - `direct`（默认）：直接按图集坐标读取四个邻格——图集串色/越界的
    根源，违规可被检出；
  - `replicate_band`：同样按原始邻格读取，但越界格必须是本租户已复制的
    边带（`ReplicaBand`）才算安全；
  - `clamp_to_edge` / `repeat` / `mirror`：按规则把越界邻格解析回本纹理
    矩形内的边界/周期/镜像格，解析后的读取必然落在本租户矩形内
    （原始四邻域仍保留在报告中供复算）。

### 验收模式

`verify_layout` 自动计算 `AcceptanceVerdict`：以**最细级**（最小 level，
通常为 0）零发现为 `fine_clean`，且**缩小一级**（`fine+1`）存在越界为
`coarse_bad`，二者同时成立则 `matches_acceptance_pattern=True`。
这正是题面要求的「最细一级没问题、缩小一级才发生越界」布局验收，
也可用 `check_acceptance(report, fine_level, coarse_level)` 显式指定层级。

---

## 2. 修整方案与最小代价

规划器 `solve_repair(layout, report)` 只生成题面允许的两类动作，且目标
函数为**总改写格子数**：

- `band_copy`（复制边带）：把本纹理某条边（长度等于矩形对应边长）的
  边带复制到某个**给定空闲矩形**内的条带目标 `dest`；目标必须完全落在
  某个 `FreeRect` 内、不得与现有归属格重叠；代价 `= dest.area`
  （厚度 × 边长，即被改写的目的格数）。候选条带厚度枚举 1..3，
  并要求目标至少覆盖一个当前违规格，避免无用动作。
- `move_block`（搬移整块）：把该纹理在某一级的矩形以**相同尺寸**搬到
  某个空闲矩形内的整数放置 `target`；代价 `= 原矩形面积`（目的块写入的
  格子数，旧位置腾出）。

语义约定（题面未规定处在此明确，并有测试锁定）：

- 核验所用的有理坐标与仿射映射是**固定的采样事实**，修整不修改它们；
  修整只改变缓存归属（矩形位置 / 新增边带归属）。因此搬移是否有效，以
  「同一套采样坐标在新归属下是否全部落回本租户」为准——对应纠正矩形
  与采样映射错位的布局错误。
- 搜索对生成的候选动作子集做带分支限界的精确 DFS：按代价升序尝试，
  找到可行前缀即剪枝（动作代价均为正），并在同代价下按动作数、动作 ID
  字典序确定性平局。每个候选方案都经 `simulate()` 生成修复后布局并
  再次 `verify_layout()`，只有零发现才被接受；返回的
  `plan.report_after` 就是这次独立复核的结果。
- 若所有候选组合都不能消除违规（例如违规格全部位于其他租户矩形内且没有
  可写空闲区），返回 `feasible=False` 并说明原因，而不是给出无效方案。

---

## 3. 目录结构

```
atlas_guard/
  geometry.py   # Rect / Affine2D / Fraction 精确双线性足迹与边缘解析
  model.py      # Layout/LevelSpec/Placement/SampleSpec/FreeRect/... + JSON 加载
  verify.py     # verify_layout、Finding、报告、验收判定、mip 对评估
  repair.py     # 候选生成、simulate、solve_repair 精确最小代价搜索
  fixtures.py   # 本地合成场景构造器（验收布局与各类边界/交错）
  cli.py        # python -m atlas_guard 命令行
  __main__.py
tests/
  test_geometry.py   # 精确几何/权重/边缘规则（15 项）
  test_verify.py     # 核验、跨租户、零权重、层级交错、验收模式（18 项）
  test_repair.py     # 最小代价、组合边带、搬移、穷举预言机（12 项）
  test_cli.py        # JSON 往返、CLI、gate 退出码、子进程入口（5 项）
examples/
  canonical_acceptance.json          # 题面验收布局的可运行场景
  canonical_acceptance_result.json   # 该场景的报告+方案导出（实测产物）
scripts/generate_examples.py         # 由 fixtures 重新生成示例 JSON
demo.py                              # 端到端合成演示（打印完整复算轨迹）
README.md
```

---

## 4. 运行方法

环境：Python 3.11.6（开发与实测版本），仅标准库。

### 4.1 运行测试（题面指定命令）

在工作区根目录执行：

```bash
python3 -m unittest discover -s tests -v
```

最近一次实测结果（本机 Python 3.11.6，多次运行约 0.35–0.45s）：

```
Ran 50 tests in 0.412s

OK
```

50 个测试全部通过，覆盖：

- 正常多租户布局全部采样安全、零改写；
- 题面验收布局：L0 干净、L1 恰有 6 处越界（4 个空隙格，含
  `fx=0/fy=0` 的零权重角点被丢弃），`acceptance.matches=True`；
- 读到**其他租户**格（`other_tenant`，含外源纹理/租户名与轨迹）与
  **未初始化**格（`uninitialized`）、图集外格；
- 零权重格子不计读取、精确纹素中心单格读取、权重和恒为 1；
- 有理坐标 `1/3, 2/3` 等无浮点误差，报告 JSON 中权重为 `"1/4"` 字符串；
- mip 交错：权重范围并集评估两级；`mip=1/2` 两层非零都计算；
  整数 mip 省略零权重层；`[0,0]` 层级被排除；
- `clamp_to_edge` / `repeat` / `mirror` 规则把越界邻格解析回本纹理；
- 已存在复制边带（`ReplicaBand`）算本租户读取，移除边带后 L0 立即报错；
- 修整：规范场景最优代价 4（一条覆盖 2×2 空隙的边带，1 个动作）；
  两条分离 1 宽空闲列需两条边带、总代价 4；3×1 微型布局与
  **独立穷举所有候选子集的预言机**结果一致（最优代价 1）；
  搬移整块候选可单独修复错位场景；无空闲矩形的跨租户场景判定不可行；
- 修复后布局独立复核零发现；方案 JSON 可序列化；
- JSON 场景往返、手写有理数 schema、CLI 文本/`--json-out`/`--gate`
  退出码、`python3 -m atlas_guard` 子进程入口。

### 4.2 命令行核验与修整

```bash
# 人类可读报告 + 最优修整方案
python3 -m atlas_guard examples/canonical_acceptance.json

# 额外导出机器可读 JSON（report + plan）
python3 -m atlas_guard examples/canonical_acceptance.json \
    --json-out examples/canonical_acceptance_result.json

# 只核验；CI 门禁：有违规且无可行方案时退出码 1
python3 -m atlas_guard scenario.json --verify-only
python3 -m atlas_guard scenario.json --gate --no-text
```

对自带示例的实测关键输出：

```
结论: 发现 6 处越界读取，分组如下:
  [纹理 public_a / 租户 tenant-a / 级 L1] 类型=uninitialized
  格子=[[2, 0], [2, 1], [3, 0], [3, 1]] 样本=['sample-q34', 'sample-v14', 'sample-v34']
验收模式(最细 L0 干净 -> 缩小一级 L1 越界): 满足
=== 修整方案 ===
最小总改写格子数: 4（共 1 个操作）
  - A005: 复制纹理 public_a L1 边带(left/right-edge) -> 空闲矩形 free-gap
    的 Rect(x=2, y=0, w=2, h=2)，改写 4 格
修复后核验: 剩余越界读取 0 处
```

其中可复算的一例（`sample-q34`，坐标 `(3/4,1/2)`，L1 映射
`px=4u−1/2, py=2v−1/2`）：

```
(px, py) = (5/2, 1/2)
x0=2, y0=0; fx=1/2, fy=1/2
角点00: 纹素 (2,0) 权重 1/4 (读取)   # 未初始化空隙
角点10: 纹素 (3,0) 权重 1/4 (读取)   # 未初始化空隙
角点01: 纹素 (2,1) 权重 1/4 (读取)
角点11: 纹素 (3,1) 权重 1/4 (读取)
```

### 4.3 端到端合成演示

```bash
python3 demo.py
```

依次运行验收布局、干净布局、不可行跨租户、搬移错位、clamp 规则与
mip 交错六组本地合成场景，并打印完整轨迹与方案。

重新生成示例 JSON：

```bash
python3 scripts/generate_examples.py
```

---

## 5. 公开 API

```python
from fractions import Fraction
from atlas_guard import (
    Rect, Affine2D,
    Layout, LevelSpec, Placement, SampleSpec, FreeRect, ReplicaBand, WeightRange,
    load_layout, dump_layout,
    verify_layout, check_acceptance, evaluate_mip_pair, mip_pair_weights,
    solve_repair, repair_layout, simulate, generate_candidates,
)
```

### 5.1 构造场景（Python）

```python
layout = Layout(
    levels=[LevelSpec(0, 8, 4), LevelSpec(1, 6, 3)],
    placements=[
        Placement("public_a", "tenant-a", 0, Rect(0, 0, 4, 4), "direct"),
        Placement("public_a", "tenant-a", 1, Rect(0, 0, 2, 2), "direct"),
        # ... 其他租户矩形
    ],
    samples=[
        SampleSpec(
            sample_id="s1",
            texture_id="public_a",
            coord=(Fraction(3, 4), Fraction(1, 2)),   # 也接受 "3/4" 字符串
            maps={
                0: Affine2D.uv_center_map(Rect(0, 0, 4, 4)),
                1: Affine2D.create(a=4, b=0, e="-1/2", c=0, d=2, f="-1/2"),
            },
            weight_ranges={0: WeightRange(0, 1), 1: WeightRange(0, 1)},  # 可选
        ),
    ],
    free_rects=[FreeRect("gap", 1, Rect(2, 0, 2, 2))],
    replicas=[],   # 已存在的租户复制边带，可选
    name="my-scenario",
)
```

`Affine2D.uv_center_map(rect)` 生成标准 UV→中心坐标映射
`px = rect.x − 1/2 + rect.w·u`、`py = rect.y − 1/2 + rect.h·v`；
也可用 `Affine2D.create(a,b,e,c,d,f)` 给任意有理仿射。

### 5.2 核验

```python
report = verify_layout(layout)          # 自动判定 L0 干净 / L1 越界模式
report.ok                                # 无发现且无输入一致性问题
len(report.findings)                     # 越界读取（每个非零角点一条）
report.offending_groups()                # 按 (纹理, 级别) 分组的结论
report.acceptance.matches                # 题面验收模式是否成立
print(report.render_text())              # 中文可读报告（含逐条复算轨迹）
report.to_dict()                         # 全量 JSON 可序列化结构
```

`Finding` 关键字段：`finding_id, sample_id, texture_id, tenant_id, level,
kind（`other_tenant`/`uninitialized`/`outside_atlas`）, `cell`（实际读取
格）, `raw_cell`, `corner_label`, `weight`（`Fraction`）, `coord`,
`mapped`, `edge_rule`, `foreign_textures`, `foreign_tenants`,
`trace`（逐步复算行）；`f.recompute_text()` 返回完整轨迹文本。

单层级复算与 mip 对：

```python
from atlas_guard import evaluate_sample_level, evaluate_mip_pair
ev = evaluate_sample_level(layout, sample, level=1)
ev.footprint.read_corners               # 仅非零权重角点
pairs = evaluate_mip_pair(layout, sample, Fraction(1, 2))
# -> [(LevelEvaluation(L0), 1/2), (LevelEvaluation(L1), 1/2)]
```

### 5.3 修整

```python
report, plan = repair_layout(layout)     # = verify_layout + solve_repair
plan.feasible                            # bool
plan.cost                                # 最小总改写格子数
[(a.action_id, a.kind, a.cost, a.dest or a.target) for a in plan.actions]
verify_layout(simulate(layout, plan.actions)).findings   # 修复后独立复核 -> []
plan.to_dict()                           # 含 report_after 全量结果
```

也可先 `generate_candidates(layout, report)` 查看候选动作，或用
`simulate(layout, actions)` 自行组合方案后复核。

### 5.4 JSON 场景 schema（摘要）

```json
{
  "name": "scenario",
  "levels":      [{"level": 0, "width": 8, "height": 4}],
  "edge_rules":  {"public_a": "direct"},
  "placements":  [{"texture_id": "public_a", "tenant_id": "tenant-a",
                   "level": 0, "rect": {"x": 0, "y": 0, "w": 4, "h": 4},
                   "edge_rule": "direct"}],
  "replicas":    [{"texture_id": "public_a", "tenant_id": "tenant-a",
                   "level": 0, "rect": {"x": 4, "y": 0, "w": 1, "h": 4},
                   "side": "right"}],
  "samples":     [{"sample_id": "s1", "texture_id": "public_a",
                   "coord": ["3/4", "1/2"],
                   "maps": {"0": {"a": "4", "b": "0", "e": "-1/2",
                                  "c": "0", "d": "4", "f": "-1/2"}},
                   "weight_ranges": {"0": ["0", "1"]},
                   "mip": "1/2"}],
  "free_rects":  [{"free_id": "gap", "level": 1,
                   "rect": {"x": 2, "y": 0, "w": 2, "h": 2}}]
}
```

有理数字段接受 `"3/4"`、`"0.5"` 或 JSON 数字；格矩形一律整数。
完整可运行样例见 `examples/canonical_acceptance.json`。

---

## 6. 验证范围与证据边界

- 所有验证均基于**本地合成数据**（`atlas_guard/fixtures.py` 与测试内联
  小场景），未访问网络、未读取任何凭据或真实目标。
- 测试断言全部基于实际执行；本文引用的数字（50 项 OK、规范场景 6 条
  发现、代价 4、修复后 0 发现）来自本工作区的真实运行，复现命令即
  第 4.1 节。
- 规划器最优性在测试中以两种方式背书：规范场景枚举所有**代价低于最优值**
  的候选子集均不可行；微型场景对全部候选子集做独立穷举预言机，求解器
  代价与预言机一致。
- 本模块只实现题面规定的**防御性布局判断与修整计算**，不包含、也不生成
  任何利用、入侵或规避载荷。

## 7. 已知约定与限制

- 坐标口径（纹素中心为整数坐标、UV 边界映射到 `rect.x−1/2`）是本模块
  的显式契约；若上游使用「纹素索引即中心」的另一套约定，只需在构造
  仿射映射时平移半格，核验逻辑不变。
- 边带候选厚度上限为 3（合成数据规模下足够；超大越界跨度可通过多个
  厚度 1 条带组合覆盖）；搜索有 20 万节点预算，超限会在 `plan.exhaustive`
  中如实标记 `False`（当前全部测试场景均未触发）。
- 代价只统计修整动作写入的目的格数（边带面积 / 整块面积），不模拟像素
  值内容、不统计旧块清空或缓存驱逐的额外开销；`simulate` 会拒绝重叠
  写入与矩形碰撞的动作组合。
- 输入中矩形越界、纹理引用缺失等一致性问题记入 `report.input_issues`，
  不静默丢弃。
