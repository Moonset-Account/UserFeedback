# privacy_verify — 生物特征分箱模板的隐私核验库

面向“外审只拿到分箱结果”的场景：模板是**最多 10 维的有界小整数向量**，公开标记
（marker）描述若干维加权和落在某个**半开区间**，或描述向量到两个公开中心的
**平方距离**谁更小/相等。库对指定敏感维完成三件事：

1. 求该敏感维在全部标记下的**所有可行取值**，并为每个取值给出一条完整见证向量；
2. 找出能**单独暴露**该维的**最小公开标记子集**（最小基数，并返回该基数下的全部
   子集，数量受 `max_reports` 上限约束）；
3. 对“原本就没有任何可行模板”的输入，严格区分
   **`contradictory`（证据互相矛盾，给出最小矛盾子集 MUS）** 与
   **`unique`（敏感值被一致证据唯一确定）**；对矛盾输入还会额外报告由**自洽子集**
   给出的唯一确定，且绝不把不可行子集经“空洞真”当成暴露子集。

仅使用 Python 标准库；所有验证均为本地合成输入，不接触真实账户/设备/外部系统，
不包含任何攻击或利用代码。

- 目标运行环境：Python **3.11.6**（实测 `/usr/local/bin/python3` → 3.11.6，macOS）
- 依赖：**无第三方依赖**，无需联网、无需安装

---

## 1. 目录结构

```
workspace/
├── privacy_verify/
│   ├── __init__.py        # 公开 API 导出
│   ├── model.py           # TemplateProblem / IntervalMarker / DistanceMarker
│   │                      #   JSON 规格解析、原始语义 marker_holds/check_assignment
│   ├── constraints.py     # 标记 → 整数线性 ≤ 行（含平方距离差线性化）
│   ├── solver.py           # 区间传播 + MRV 回溯的精确有限域整数求解器
│   ├── analysis.py        # analyze()、可行投影、最小暴露子集、MUS、文本报告
│   └── cli.py             # python3 -m privacy_verify.cli <spec.json> [--json]
├── tests/
│   ├── _util.py           # 测试共享工具：独立暴力枚举预言机、随机实例生成
│   ├── test_model_compilation.py   # 半开边界、负权、距离线性化、规格校验（16）
│   ├── test_solver_oracle.py       # 求解器 vs 笛卡尔积暴力预言机（4）
│   ├── test_interval_scenarios.py  # 分箱组合重建、边界与交错场景（8）
│   ├── test_contradiction.py       # 矛盾 vs 唯一确定、MUS 性质（7）
│   ├── test_subset_minimality.py   # 最小子集与暴力子集枚举对照（6）
│   ├── test_scale.py               # n=10、51 值投影、12/20 标记规模（3）
│   └── test_api_cli.py            # 公开 API、JSON 往返、CLI 子进程端到端（7）
├── examples/
│   ├── example_spec.json          # 两个分箱联合还原 x0=3 的示例
│   ├── contradiction_spec.json    # 两条互相冲突的“唯一值”声明示例
│   └── synthetic_validation.py    # 103 条断言的离线合成验证脚本
└── README.md
```

> 测试目录含 **7 个 `test_*.py` 文件、合计 51 个 `test_` 方法**
> （16+4+8+7+6+3+7=51）；`tests/_util.py` 不匹配 `test*.py` 模式，
> 不会被 unittest 发现机制当作测试收集。

---

## 2. 运行方法

所有命令均在**本仓库根目录**执行（`python -m` 会把当前目录加入 `sys.path`）。

```bash
# 题面要求的验收命令：
python3 -m unittest discover -s tests -v

# 不含 -v 的摘要形式：
python3 -m unittest discover -s tests

# 离线合成场景验证脚本（自带断言，失败时退出码为 1）：
python3 examples/synthetic_validation.py

# CLI：可读文本报告 / JSON 报告
python3 -m privacy_verify.cli examples/example_spec.json
python3 -m privacy_verify.cli examples/example_spec.json --json
python3 -m privacy_verify.cli examples/contradiction_spec.json

# 字节码编译检查：
python3 -m compileall -q privacy_verify tests examples
```

也可以直接运行单个测试文件（文件头部会自行把仓库根加入 `sys.path`）：

```bash
python3 tests/test_contradiction.py
```

---

## 3. 输入规格

### 3.1 编程 API

```python
from privacy_verify import (
    TemplateProblem, IntervalMarker, DistanceMarker, analyze,
)

problem = TemplateProblem(
    n=3,                                   # 维度数，1 <= n <= 10
    bounds=((0, 9), (0, 9), (0, 9)),       # 每维 inclusive 整数下界/上界
    markers=(
        IntervalMarker((1, 1, 0), 4, 6, label="sum-bin"),
        # 半开区间：4 <= x0+x1 < 6（整数加权和 => 取值 4 或 5）
        IntervalMarker((1, -1, 0), 1, 3, label="diff-bin"),
        DistanceMarker(
            center_a=(0, 0, 0), center_b=(10, 0, 0),
            relation="lt",                 # d(x,A)^2 < d(x,B)^2；"eq" 表示相等
            label="closer-to-origin",
        ),
    ),
    sensitive=0,                           # 敏感维 0-based 索引
    name="headline",
)

report = analyze(problem)
print(report.status)                 # "unique"
print(report.sensitive_value_unique) # 3
print(report.minimum_exposing_subset.indices)  # (0, 1)
```

`IntervalMarker` 的 `weights` 也接受 `{维度: 权重}` 映射（直接构造时需传 `n=`）；
JSON 中的权重既可以是等长数组，也可以是对象。端点、权重、中心坐标均为整数
（布尔按 0/1 处理；传入浮点会报 `SpecError`，避免静默的精度问题）。

距离关系 `relation` 接受规范记号 `lt|le|eq|ge|gt` 及别名
`"<"`, `"<="`, `"="`, `"=="`, `"equal"`, `"same"`, `"smaller"`, `"closer_a"` 等；
题面要求的“更小/相等”对应 `lt` 与 `eq`。交换两个中心等价于反转关系。

### 3.2 JSON 规格

```json
{
  "name": "headline",
  "dimensions": 3,
  "bounds": [[0, 9], [0, 9], [0, 9]],
  "sensitive": 0,
  "markers": [
    { "type": "interval",
      "weights": [1, 1, 0], "lower": 4, "upper": 6, "label": "sum-bin" },
    { "type": "interval",
      "weights": {"0": 1, "1": -1}, "lower": 1, "upper": 3, "label": "diff-bin" },
    { "type": "distance",
      "center_a": [0, 0, 0], "center_b": [10, 0, 0], "relation": "lt" }
  ]
}
```

- `type` 别名：`interval` / `bin` / `weighted_sum` / `range`；
  `distance` / `distance_comparison` / `squared_distance` / `dist`。
- 距离标记也可用 `"centers": [[...], [...]]` 代替 `center_a`/`center_b`。
- 加载：`from privacy_verify import load_problem; p = load_problem("spec.json")`。
- 完整可运行样例：`examples/example_spec.json`、`examples/contradiction_spec.json`。

### 3.3 典型题面场景（两个箱子合起来还原一维）

`x0,x1 ∈ [0,9]`，敏感维 `x0`：

- 标记 0：`4 ≤ x0 + x1 < 6`（和 ∈ {4,5}）
- 标记 1：`1 ≤ x0 − x1 < 3`（差 ∈ {1,2}）

整数奇偶约束排除非整数解，只剩 `(x0,x1)=(3,1)` 与 `(3,2)`，两者都有 `x0=3`。
于是**没有任何单个箱子能确定 `x0`，两个箱子的最小子集 `{0,1}` 精确暴露 `x0=3`**，
见证为 `(3,1,0)`。这正是评审方担心的“多箱合起来还原某一维”。

---

## 4. 公开 API 与报告结构

### 4.1 顶层函数/类（`privacy_verify` 包导出）

| 名称 | 作用 |
|---|---|
| `analyze(spec, *, max_reports=256)` | 主入口；接受 `TemplateProblem` 或 JSON 映射，返回 `PrivacyReport` |
| `TemplateProblem(n, bounds, markers, sensitive, name=None)` | 不可变标记 + 可变问题容器；含 `rows_for(indices)`、`all_rows()`、`marker_description(i)` |
| `IntervalMarker(weights, lower, upper, label=None, n=None)` | 半开加权和区间标记 |
| `DistanceMarker(center_a, center_b, relation="lt", label=None)` | 平方距离比较标记 |
| `problem_from_dict(data)` / `load_problem(path)` | JSON 映射/文件 → 问题 |
| `marker_holds(marker, x)` | 按**原始公式**直接判定单个标记（独立校验路径） |
| `check_assignment(problem, x)` | 校验向量长度、边界与全部标记，返回 `AssignmentCheck(ok, violations)` |
| `find_witness(rows, bounds, fixes=None)` / `is_feasible(...)` | 底层精确求解器 |
| `evaluate_marker_subset(problem, indices)` | 评估子集：`unsat` / `unique` / `multiple` + 固定值/见证 |
| `find_minimum_exposing_subsets(problem, *, max_reports=256)` | 迭代加深搜索最小基数暴露子集，返回 `(reports, cardinality, truncated)` |
| `find_minimal_conflict(problem)` | 删除法求一个包含极小 UNSAT 标记子集（MUS） |
| `format_human_report(report)` | 中文可读文本报告（CLI 默认输出） |
| `SpecError` | 规格非法异常 |

### 4.2 `PrivacyReport` 关键字段

| 字段 | 含义 |
|---|---|
| `status` | `"unique"` / `"ambiguous"` / `"contradictory"`，描述**全部标记**联合可行性与敏感投影 |
| `sensitive_values: list[SensitiveValueReport]` | 全部可行敏感取值；每项含 `value` 与满足**全部标记+边界**的 `witness` |
| `sensitive_value_unique` | 仅当 `status=="unique"` 时为唯一值，否则 `None`（矛盾时绝不伪造） |
| `exposing_subsets: list[SubsetReport]` | 最小基数的**自洽且单独暴露**子集（每个含 `indices/labels/cardinality/pinned_value/witness`） |
| `minimum_exposing_subset` | 上述列表的第一个（便捷属性） |
| `minimum_subset_cardinality` | 最小子集标记数；`0` 表示边界本身已固定敏感维（空子集） |
| `minimum_subsets_truncated` | 命中数达到 `max_reports` 时为真 |
| `conflict: ConflictReport \| None` | `contradictory` 时的 MUS（`indices/labels/description`） |
| `notes: list[str]` | 分类依据与语义说明（中文） |
| `to_dict()` | 全部转为 JSON 安全结构（元组→列表），供 CLI `--json` 使用 |

### 4.3 三态语义与“矛盾 vs 唯一确定”的区分（题面最后一条）

- **`unique`**：全部标记存在模板，且敏感投影恰为单值。此时 `sensitive_values`
  有且仅有一条带完整见证的记录，`exposing_subsets` 给出是哪些标记 suffices。
- **`ambiguous`**：全部标记可行，但敏感维有 ≥2 个取值（隐私目标在该维成立）。
  由于任意子集约束更弱，其子集可行投影是全集投影的**超集**，故数学上不可能存在
  暴露子集，`exposing_subsets=[]`，报告 `notes` 说明该单调性论证。
- **`contradictory`**：有界整数域内不存在满足全部标记的模板。此时
  `sensitive_values=[]`、`sensitive_value_unique=None`，并返回通过删除收缩得到的
  **MUS**（删去其中任意一个标记即恢复可行，已由 `test_mus_has_minimal_unsat_property`
  断言）。库不会把矛盾系统经 ex falso 得到的任何值当成答案。
  同时，`exposing_subsets` 仍会报告**自洽的最小暴露子集**：例如两条标记分别声明
  `x0=1` 与 `x0=2` 时，全集矛盾、MUS 为 `{0,1}`，而 `{0}` 与 `{1}` 各自以真实
  见证唯一确定 `1` 和 `2`（见 `examples/contradiction_spec.json` 与
  `test_contradiction_between_two_different_unique_claims`）。这些子集见证**只满足
  该子集**，报告字段与 `notes` 均明确标注，不会与全集可行值混淆。

> 关键防错：一个不可行子集的“敏感投影为空集”在逻辑上会让“所有可行向量的敏感值
> 相同”空洞成立；本库的子集判定先要求 `find_witness` 成功（SAT），再要求投影为
> 单值，因此 UNSAT 子集永远不会被选为暴露子集（`test_unsat_subset_never_counts_as_exposing`）。

---

## 5. 算法与正确性要点

1. **半开区间整数化**：坐标与权重均为整数，故加权和为整数。
   `a ≤ S < b` 等价于两行 `−w·x ≤ −a` 与 `w·x ≤ b−1`。`[a,a)`、`[b,a)`
   （空/反向区间）无需特殊处理，编译后自然 UNSAT，可作为矛盾证据。
2. **距离比较线性化**：对固定中心 A、B，
   `‖x−A‖² − ‖x−B‖² = Σ 2(Bᵢ−Aᵢ)xᵢ + Σ(Aᵢ²−Bᵢ²)`，二次项抵消，
   距离标记因此与区间标记进入同一个整数线性系统。严格不等号利用差值为整数翻译为
   `≤ rhs±1`；相等翻译为方向相反的两行。编译结果与原始平方公式在
   `test_gt_ge_are_checked_against_raw_formula` 中逐点比对。
3. **精确求解器**（`solver.py`）：
   - 传播：对每行 `Σ cᵢxᵢ ≤ rhs`，用各变量当前域内的最小贡献构造**可靠的必要界**
     收紧每个变量的 `[lo,hi]`，并在下行包络 `Σ minⱼ > rhs` 时判定矛盾；
     迭代至不动点。
   - 搜索：MRV（最小域宽，平局按行参与度/下标）逐个枚举整数取值，复制域后递归；
     叶节点对所有行做精确复核。搜索树有限且枚举所有取值，故为**完备**判定。
   - 敏感投影：对敏感维域内每个整数 `v` 固定 `x_s=v` 后求一条见证，因此
     “全部取值”不漏不重（域宽即候选数）。
4. **最小暴露子集**：按基数 `k=0,1,…,m` 迭代加深，枚举全部 `k` 组合并做
   `SAT + 单值投影` 判定（先求一条见证，再扫描其余敏感值）；第一个出现命中的
   基数即最小基数，该层全部命中均返回（达 `max_reports` 截断并置标志）。
   因而返回的最小子集自动是包含极小的（删除任一成员得到的 `k−1` 子集已在更早层
   被全部证伪）。
5. **MUS 提取**：从全集出发顺序尝试删除标记，若删除后仍 UNSAT 则永久删除；
    infeasibility 对加约束单调，单遍删除即得到包含极小 UNSAT 核。
6. **双路独立校验**：库内 `check_assignment` 走原始标记公式；测试中的
   `tests/_util.py` 用 `itertools.product` 枚举整个笛卡尔域作为独立预言机，
   对随机实例的投影集合、可行性与子集枚举结果做交叉断言。

复杂度：求解为最坏指数的有限整数 CSP（题面限定 `n≤10`、小整数域，传播+MRV
在合成实例上很快）；子集搜索最坏 `O(2^m)` 次求解，按基数迭代加深并在首个成功
基数返回。本机临时规模实测（同一用例已固化为 `tests/test_scale.py`，仅断言正确性
不断言耗时）：`m=20` 核心对场景 `analyze` 约 **0.017s**；`m=12` 矛盾且需枚举全部
子集约 **0.046s**；`n=10`、每维 0..50、枚举敏感维 51 个取值约 **0.004s**。

---

## 6. 验证范围与实测证据

所有证据均来自本仓库内**实际执行**的命令与断言（Python 3.11.6，macOS）：

| 验证手段 | 命令 | 实测结果 |
|---|---|---|
| 单元/集成测试 | `python3 -m unittest discover -s tests -v` | **Ran 51 tests … OK**（最近一次约 1.03s，0 失败 0 错误） |
| 合成场景断言脚本 | `python3 examples/synthetic_validation.py` | **All 103 synthetic validation checks passed in ≈0.084s** |
| 字节码编译 | `python3 -m compileall -q privacy_verify tests examples` | 无输出、退出码 0 |
| CLI 端到端 | `python3 -m privacy_verify.cli examples/example_spec.json --json` | 退出码 0，`status=unique`、`sensitive_value_unique=3`、`minimum_exposing_subset.indices=[0,1]` |
| CLI 矛盾样例 | `python3 -m privacy_verify.cli examples/contradiction_spec.json` | `status=contradictory`，MUS `[0,1]`，并列输出两个自洽单点暴露 `{0}→1`、`{1}→2` |
| CLI 坏规格 | 向 CLI 传入非法 JSON | 退出码 2，stderr 输出 `privacy_verify: error: ...` |

测试与脚本覆盖的题面要求/边界/交错情况：

- **正常场景**：单个箱子精确钉值；两箱加权和/差联合还原 `x0=3`（题面核心担忧）；
  三标记重叠权重下冗余标记不改变最小子集；无标记时 10 个取值各有见证。
- **半开区间边界**：`[a,b)` 左闭右开（`[3,4)` 仅含 3、`[0,5)` 含 0..4）；
  负端点/负权重（`−x∈[0,3)` → `{-2,-1,0}`）；零权重常量校验；
  空区间 `[2,2)` 与反向区间 `[7,3)` 判矛盾。
- **距离标记**：`lt/le/eq/gt/ge` 编译行与原始平方公式逐点一致；
  `d(A=(0,0),B=(10,10))<` 等价 `x0+x1≤9`；等距标记落在中垂超平面
  （`A=(0,0),B=(4,0)` 的 eq ⇔ `x0=2`）；严格不等号的整数偏移。
- **交错情况**：区间与距离标记按任意顺序混合（4 标记交替、含 eq 距离标记强制
  `x1=2`），全系统一致且最小暴露对仍是两个区间；随机混合实例（种子固定）
  与暴力预言机一致。
- **矛盾 vs 唯一**：纯矛盾（宽箱不交）、两条互斥的“唯一值”声明、跨维矛盾+
  无关钉值标记、距离标记矛盾；MUS 的“自身不可行且删任一成员恢复可行”性质；
  矛盾输入下自洽暴露子集的正确报告与见证归属。
- **最小子集正确性**：40 个随机小实例上，最小基数与全部最小组合同
  `itertools` 全子集枚举完全一致；返回子集删任一成员不再唯一；多个并列最小
  子集全部返回；边界单值域返回空子集 `()`；UNSAT 子集不计暴露。
- **求解器完备性**：80 个随机投影对照 + 60 个随机线性系统可行性对照，全部与
  笛卡尔积暴力枚举一致；每个报告见证都经 `check_assignment`（原始公式）复核。
- **规模边界**：`n=10`（题面上限）最后一维被组合箱钉住；`n=10`、域宽 51 时
  51 个取值与见证齐全；12 标记矛盾全子集搜索、20 标记最小搜索均正确完成。
- **工程接口**：dict/对象两种入口结果一致；报告 `to_dict()` 可 JSON 序列化；
  JSON 文件加载；CLI 的文本/JSON/错误退出码均由 `subprocess` 实测。

验证**未覆盖/限制**（如实说明）：

- 未使用也未安装任何第三方依赖；未做性能压测以外的大规模 benchmark；子集搜索
  的最坏复杂度仍是指数级，设计目标是题面给出的“≤10 维 + 小整数 + 少量公开标记”
  核验场景；`max_reports` 只限制物化的命中数量，不限制枚举层数。
- 所有数据均为脚本/测试内构造的合成整数向量，未使用任何真实生物特征模板；
  未进行网络访问。

---

## 7. 安全与使用边界

本库是**防御性隐私核验工具**：它只对公开标记做约束求解与暴露面分析，帮助判断
“公开的分箱/距离声明组合能否反推敏感维”。仓库内不生成、不运行任何攻击、入侵、
绕过或利用载荷；验证脚本与测试只断言约束语义和隐私结论。若将其用于真实模板，
应由使用者自行确保输入数据的合法性与授权，并理解本库结论依赖于“标记完整、
边界真实、权重/中心为整数”的输入假设。
