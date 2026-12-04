# vector_boundary — 矢量边界发布库

面向园区作业地图对外发布场景的**精确整数几何**环简化库：把保密区（禁入区）的
详细整数坐标环简化为满足顶点预算的发布围栏，保证保密区整块被围栏包含、
禁入区内洞与有权公开的观测点不被吞没、必须保留的公共通道两端保持连通；
库会**枚举全部合法简化结果**，先按“额外遮住的面积”最小化，再按顶点编号
确定唯一版本。

- 语言：Python 3.11（仅标准库，无第三方依赖，无网络访问）
- 几何判定全部使用整数 / `fractions.Fraction` 精确运算，不使用浮点
- 验证命令：`python3 -m unittest discover -s tests -v`（当前 **60 个测试全部通过**，约 6 秒）

## 1. 问题建模（对题面的形式化）

| 题面概念 | 本库表示 | 说明 |
| --- | --- | --- |
| 闭合的整数坐标环 | `outer: Sequence[(int, int)]` | 保密/禁入区的详细边界，简单环，顺序即编号 0..n-1 |
| 禁入区内洞 | `holes: Sequence[Ring]` | 外环内部的闭合内洞（公开飞地），发布时原样保留为洞环 |
| 必须保留的公共通道 | `passages: Sequence[Passage]` | 有序整数折线，首末点即通道两端 |
| 有权公开的观测点 | `observations: Sequence[Point]` | 必须位于发布后的公共域（外围栏之外，或某个保留洞之内） |
| 顶点预算 | `max_vertices: int` | 输出外环顶点数的**上界**（≥3） |

**输出环的构造规则（硬性）**：输出外环只能是输入外环的一个**子序列**
（`itertools.combinations` 枚举的递增编号元组），保持原循环次序；输出边
是连接相邻保留顶点的弦，可以跨过若干被删除的原顶点。洞环不参与简化，
按输入原样出现在结果中（预算作用于被简化的外环）。

**一个候选合法，当且仅当全部满足**：

1. `non_simple_ring`：输出环 ≥3 个互异顶点且为简单环（非相邻边不相交；
   允许连续共线边）；
2. `confidential_not_contained`：用精确的“顶点归属 + 边无 proper 交叉 +
   内部见证点”判定，原保密环完整落在输出外环闭区域内
   （即只允许补齐凹口这类**只增不减**的简化，不能切掉凸角）；
3. `hole_not_retained`：每个内洞仍完整位于输出外环内；
4. `observation_swallowed`：每个观测点都在公共域
   `外环外 ∪ 洞 interior/边界`，不在围栏实体 `outer \ holes` 内；
5. `passage_connectivity`：逐条通道段做精确区间分析——不得被输出外环边
   proper 交叉/共线重叠切断，任何开区间不得落入围栏实体；并用并查集验证
   通道折线的所有有效段把两端连在一起。

**目标与唯一版本**：在所有合法候选中取
`key = (extra_area2, retained_index_tuple)` 的最小值。

- `extra_area2 = |shoelace2(输出外环)| − |shoelace2(原外环)|`，是“额外遮住
  面积”的两倍（整数，精确；洞面积在原保密区与发布实体中同时扣除，相互
  抵消）。包含关系合法时该值 ≥0，恰好等于被补齐凹口的面积并集。
- 面积相同时，按保留顶点的**递增编号元组字典序**取最小，等价于“优先保留
  编号更小的顶点”。每个子序列对应唯一元组，因此答案唯一、可复现。

### 两个凹口的交错风险

两个凹口各自都存在几何上合法的拉直（弦补齐凹口），但公共通道可能从两个
凹口的 pocket 中穿过；逐凹口贪心拉直（或直接把两个凹口都拉直）会用新
弦切断/覆盖通道。本库不做贪心：每个子序列候选都过完整约束，通道连通性是
全局硬条件，因此“分别可行、同时切断”的组合会在穷举中被识别并排除。
`tests/test_two_notch_passage.py` 用 12 顶点样例实测了这一点。

## 2. 公开 API

包入口 `vector_boundary` 导出：

```python
from vector_boundary import (
    publish_boundary,        # 主入口，返回 PublishResult
    enumerate_candidates,    # 穷举全部预算内子序列及逐个合法性报告
    NoLegalPublicationError, # 无合法解时抛出（带 rejection_counts）
    Passage,                 # 公共通道折线
    PublishResult, Candidate, PassageReport,
    check_passage, lattice_connected, point_public, point_in_solid,
)
from vector_boundary.samples import (
    headline_two_notch_sample,   # 题面要求的 ≤16 顶点样板（12 顶点）
    symmetric_tie_sample,        # 对称双凹口 + 编号平局
    sixteen_vertex_sample,       # 真正的 16 顶点双阶梯凹口样例
)
```

### `publish_boundary(outer, *, holes=(), passages=(), observations=(), max_vertices) -> PublishResult`

```python
from vector_boundary import publish_boundary, Passage

result = publish_boundary(
    [(0, 0), (12, 0), (12, 10), (11, 10), (11, 7), (8, 7),
     (8, 10), (4, 10), (4, 6), (1, 6), (1, 10), (0, 10)],
    holes=[((4, 1), (9, 1), (6, 5))],
    passages=[Passage([(9, 8), (9, 12), (2, 12), (2, 8)],
                      name="two-notch-u-corridor")],
    observations=[(6, 2)],
    max_vertices=10,
)

result.outer              # 选中的输出外环（点坐标元组）
result.outer_indices      # 保留的原顶点编号，如 (0,1,2,3,5,6,7,9,10,11)
result.extra_area2        # 额外遮住面积的两倍：21
result.extra_area         # fractions.Fraction(21, 2)，即 10.5 平方单位
result.holes              # 原样保留的洞环
result.passage_reports    # 每条通道的 PassageReport（connected/ok/reason）
result.candidates_evaluated  # 4004（= Σ C(12,k), k=3..10）
result.legal_candidates   # 全部合法候选，按 (extra_area2, indices) 排序
result.rejected_counts    # 各类拒绝原因计数
result.notes              # 平局裁决、预算大于顶点数等说明
print(result.summary())
```

`PublishResult` 还提供 `chosen_candidate()` 与 `summary()`。需要审查每个候选
（包括被拒候选的具体原因）时使用 `enumerate_candidates(...) -> list[Candidate]`；
`Candidate` 含 `indices / ring / extra_area2 / legal / rejection_reasons /
passage_reports`。

### 精确几何与连通性工具

- `vector_boundary.geometry`：`cross`、`segment_intersection_kind`
  （`proper / endpoint / collinear / none` 四分类）、`point_in_ring`
  （`inside/outside/boundary`，支持 `Fraction` 点）、`shoelace2 / abs_area2`、
  `is_simple_ring`、`polygon_contains_polygon`、`interior_witness` 等。
- `vector_boundary.connectivity`：`check_passage`（通道保全报告）、
  `point_public / point_in_solid`、以及独立的 `lattice_connected`
  （单位整数格网 + 精确屏障求交的可达性探针，供测试交叉核对，不参与目标
  函数）。

## 3. 目录结构

```
vector_boundary/
  geometry.py      精确整数/分数几何谓词
  model.py         Passage / Candidate / PassageReport / PublishResult
  connectivity.py 通道段级保全检查、并查集连通性、格网可达探针
  solver.py        穷举枚举 + 约束过滤 + 面积/编号择优
  samples.py       本地合成样板（题面双凹口样例等）
examples/
  two_notch_sample.py  可直接运行的端到端演示（含四项独立复核）
tests/
  test_geometry.py            几何原语与包含判定
  test_solver_core.py         子序列/预算/枚举计数/错误路径/确定性
  test_tie_break.py           等面积按顶点编号唯一裁决
  test_two_notch_passage.py   ★ ≤16 顶点双凹口：包含、孔洞、通道连通、交错
  test_holes_observations.py  内洞与观测点保护
  test_connectivity.py        通道检查与格网探针
  test_interleaving.py        16 顶点穷举金标 + 多预算/多样板不变量扫描
  test_example_script.py      以子进程运行 examples 演示脚本
```

## 4. 运行方法

```bash
# 运行全部测试（任务指定命令）
python3 -m unittest discover -s tests -v

# 运行题面双凹口样例演示（打印择优过程、关键候选裁决与四项复核）
python3 examples/two_notch_sample.py
```

无需安装任何依赖（标准库即可）；不需要网络。若以隔离模式运行外部脚本，
`examples/two_notch_sample.py` 会自行把仓库根目录加入 `sys.path`。

## 5. 验证范围与实测证据

以下结果均来自本机 Python 3.11.6 实际执行（2026-12-05）：

- `python3 -m unittest discover -s tests`：**Ran 60 tests … OK**（约 5.8 s）；
  其中 `test_example_script` 以 `python3 -I` 子进程运行演示脚本并断言
  退出码 0 且输出 `ALL CHECKS PASSED`。
- 题面样板 `headline_two_notch_sample`（外环 **12 个顶点 ≤ 16**）：
  - 预算 10 下穷举 **4004** 个子序列（= Σ_{k=3}^{10} C(12,k)，与组合数
    完全一致）；拒绝直方图
    `confidential_not_contained=2188, non_simple_ring=1772, passage_connectivity=43`；
  - 唯一合法版本为保留编号 `(0,1,2,3,5,6,7,9,10,11)`（各凹口只删一个
    底角顶点、以对角弦小幅削切），`extra_area2=21`（额外遮住 10.5 面积
    单位），`legal_candidates` 长度为 1；
  - 独立复核全部通过：原保密环 ⊆ 输出环；两个被削凹口底角
    `(11,7)`、`(4,6)` 落在输出环内部；三角洞
    `((4,1),(9,1),(6,5))` 原样保留且被输出环包含；观测点 `(6,2)` 严格
    位于洞内、不在围栏实体中；U 形通道
    `[(9,8),(9,12),(2,12),(2,8)]` 报告 `connected=True` 且测试侧用原始
    谓词另写并查集复核两端连通；
  - 候选矩阵实测：只拉直 A `(0,1,2,3,4,5,6,7,10,11)`、只拉直 B
    `(0,1,2,3,6,7,8,9,10,11)`、同时拉直 `(0,1,2,3,6,7,10,11)` 均因
    `passage_connectivity` 被拒（分别切断通道段 2 / 段 0 / 段 0+2）。
- 预算边界（同样板）：预算 12 → 保留原环、`extra_area2=0`；预算 11 →
  `(0,1,2,3,5,6,7,8,9,10,11)`、`extra_area2=9`；预算 10 → 上述唯一版本；
  预算 9 → 抛出 `NoLegalPublicationError`。
- 编号平局：镜像对称双凹口 `symmetric_tie_sample`（两凹口均为宽 3 深 4，
  各加面积 12）预算 10 时，左/右拉直候选 `extra_area2` 均为 24，字典序
  裁决选中左拉直 `(0,1,2,3,4,5,6,7,10,11)`；有 12 个等最小面积候选，
  `result.notes` 记录了平局规则。
- 面积优先于贪多：对称环 + 顶部通道时，单凹口拉直成本 24（双倍面积），
  双凹口拉直 `(0,1,2,3,6,7,10,11)` 合法但成本 48，目标函数正确地不选
  联合拉直。
- 16 顶点样例 `sixteen_vertex_sample`（含洞、观测点、顶部通道，预算 12）：
  穷举 64702 个候选（≈2.7 s），金标答案
  `(0,1,2,3,7,8,10,11,12,13,14,15)`、`extra_area2=12`，全部包含/孔洞/
  观测/通道不变量成立。
- 几何原语另有独立测试覆盖：四类线段相交、整数/分数点内外判定、顺/逆
  时针无关、蝴蝶结自交识别、共线边允许、包含判定（补齐凹口为真、切角
  为假）等。

## 6. 复杂度与边界说明

- 穷举是题面“比较所有合法简化结果”的直接实现，复杂度为
  `O(Σ_{k=3}^{B} C(n,k) · n²)`（候选数上限 2^n）。题面要求的 ≤16 顶点
  样例可在数秒内完成；库面向小规模精确发布场景，若用于更大环，可改用
  `enumerate_candidates` 流式/剪枝或在调用层限制预算。
- 所有几何决策精确；面积以双倍整数比较，输出中同时提供 `Fraction` 面积。
- 本库只实现题面规定的**防御性边界判定与优化**（包含、孔洞、通道保全），
  不包含任何网络、凭据读取或攻击/利用代码。
