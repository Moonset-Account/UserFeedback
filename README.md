# 墨迹配方同源性取证模型（forensic_recipe）

> 任务：档案复核拿到两处墨迹的合成反射谱与同批校色卡，判断两处墨迹
> **是否可能出自同一配方**。本仓库用 Python 3.11.6 纯标准库实现一个
> **穷尽枚举 + 联合相容性判定**的取证模型，并以本地合成数据验证正常
> 场景、饱和边界与题面要求的“交错/换组/简并”陷阱。

## 1. 题面模型与判定规则

每份墨由**至多 3 种**候选色料组成，每种色料取输入给定范围内的
**正整数份额**。输入给出每个候选色料、每张纸在各波段的线性响应。

对扫描 `s`、纸张 `p`、配方 `r = {(色料 c, 整数份额 s_c), ...}`、
校准 `(gain g, dark d)`，正演读数为：

```
L[b]      = paper_response[p][b] + Σ_{(c, s_c) ∈ r} s_c · colorant_response[c][b]
y_pred[b] = g · L[b] + d
```

测量约定（与题面逐条对应）：

- **一次扫描共用一组候选增益和暗电流**：校准空间是输入候选
  `gain_candidates × dark_candidates` 的笛卡尔积，一次分析中该扫描的
  校色卡与两处墨迹必须共用同一个 `(g, d)`；不存在“每处墨迹各选一组
  校准”的合法联合解。模型支持多个 `scan_id`，但查询的两处墨迹必须
  位于同一扫描，该扫描的校色卡约束该扫描的校准。
- **纸底响应按纸张编号共用**：`papers[paper_id].response` 是按
  `paper_id` 索引的固定向量，同一纸张编号的所有记录走同一向量，
  不允许每条读数单独拟合纸底。
- **饱和（超出量程）只记录饱和端**：`saturated_bands` 列出的波段
  记录值为量程高限 `range_max`（如 1.0），判定时使用删失不等式
  `y_pred[b] + tol ≥ range_max`（预测达到/超过饱和端即相容），
  **绝不把饱和端当作精确测量值**；其余波段用
  `|y_pred − y_obs| ≤ tolerance + relative_tolerance·|y_obs|`。
- **校色卡配方与纸张编号已知**：卡片不枚举配方，只用其已知配方检验
  候选校准。

### 四分类（最终结论）

对查询扫描，记 `C_card` 为通过全部校色卡的候选校准集合，
`R_A(c)`、`R_B(c)` 分别为校准 `c` 下与墨迹 A/B 读数相容的全部配方
集合。联合可行解空间为

```
J = { (c, rA, rB) : c ∈ C_card, rA ∈ R_A(c), rB ∈ R_B(c) }
```

| 条件 | 结论常量 | 中文 |
| --- | --- | --- |
| `J` 为空（卡片或墨迹在任何共享校准下都无法同时满足） | `measurement_contradiction` | **整次测量矛盾** |
| 每个 `(c,rA,rB) ∈ J` 都有 `rA == rB` | `necessarily_same` | **必然同配方** |
| 存在 `rA == rB` 的解，也存在 `rA != rB` 的解 | `possibly_same` | **可能同配方** |
| 每个解都有 `rA != rB` | `necessarily_different` | **必然不同** |

`J` 为空时进一步给出矛盾阶段诊断：`cards`（没有任何候选校准能复现
全部已知卡片，如候选集遗漏真实参数或卡片被换组测量）或
`ink_recipe`（卡片可行的校准下至少一处墨迹无任何相容配方，典型为
墨迹与卡片实际使用了不同校准组）。

每条结论都附带**可代回原读数的见证参数** `Witness`：具体的
`(gain, dark)`、两墨配方，以及本扫描全部墨迹/卡片的逐波段
`observed / predicted / residual / saturated / compatible` 证据。

### 为什么必须把校色卡一起联合枚举（题面关键陷阱）

单独拟合一处墨迹时，校准与配方都在候选空间内自由搜索，线性模型的
**校准简并（别名）**会让不同 `(校准, 配方)` 产生相同谱：

- 本仓库场景 `twist_switch_contradiction` 中，两处墨迹**各自脱离卡片
  穷尽拟合都唯一指向同一配方 `C_blk×1`、同一校准 `gain=2,dark=0`**
  （朴素结论会是“必然同配方”）；但三张已知校色卡只接受
  `gain=1,dark=0`，而该校准下两墨都没有相容配方。遵守“一次扫描
  一组校准”的联合模型因此判定 **整次测量矛盾**，并诊断出
  “卡片要 g=1、墨迹要 g=2”的换组分歧。
- 场景 `twist_alias_flip` 中，两墨在诱饵校准 `g=2` 下单独固定拟合
  都唯一得到诱饵配方 `X×1`；卡片把共享校准锁定到 `g=1` 后，同一组
  谱分别精确代回两个不同的真实配方 `TA×1` 与 `TB×1`，结论由
  “看似必然同”翻转为 **必然不同**。

`fit_ink_standalone` / `fit_ink_under_calibration` 保留为**对照诊断
基线**，用于复现和解释上述反转；正式结论一律以 `analyze_case` 的
联合四分类为准。

## 2. 目录结构

```
forensic_recipe/          # 纯标准库包
  model.py                # 数据类型、正演、逐波段相容性（含饱和删失）
  enumeration.py          # 配方/校准穷尽枚举、联合求解、四分类、见证、文本报告
  io.py                   # JSON schema 读写与校验
  synthetic.py            # 7 个本地合成场景 + 确定性噪声 + 数据生成入口
  cli.py                  # python3 -m forensic_recipe.cli
tests/
  test_model_and_forward.py       # 值对象/正演手算/饱和不等式
  test_joint_classification.py    # 7 场景四分类、见证代回、噪声、多扫描边界
  test_twist_and_boundaries.py    # 两个交错陷阱专项 + 饱和方向专项
  test_io_and_cli.py              # JSON 往返、产物、CLI、schema 错误
data/synthetic/           # 由 synthetic 生成的 7 个案件 JSON + manifest.json
scripts/run_validation.py # 一键跑全部场景并写 validation/ 证据
validation/
  test-run.log            # 题面指定测试命令的完整 verbose 日志（实测）
  run-validation.log      # 验证驱动输出
  scenario_summary.json/.md  # 逐场景预期 vs 实测、耗时、见证残差
  reports/*.report.json   # 每个场景的完整机器可读分析报告
README.md
```

## 3. 运行环境与方法

- Python **3.11.6**（仅使用标准库：`dataclasses / itertools / json /
  unittest / argparse / random / pathlib` 等），**无需 pip 安装任何
  依赖、不联网**。

```bash
# 1) 运行题面要求的测试命令（在仓库根目录）
python3 -m unittest discover -s tests -v

# 2) 生成本地合成案件到 data/synthetic/（已随仓库提供，可重新生成）
python3 -m forensic_recipe.synthetic --out data/synthetic

# 3) 对单个案件出中文文本报告
python3 -m forensic_recipe.cli data/synthetic/twist_switch_contradiction.json

# 4) 输出机器可读 JSON，并把完整报告落盘
python3 -m forensic_recipe.cli data/synthetic/same_recipe.json --json
python3 -m forensic_recipe.cli data/synthetic/metamer_possible_same.json \
    --out validation/reports/demo.json

# 5) 复现全部合成场景验证（写 validation/scenario_summary.*）
python3 scripts/run_validation.py
```

CLI 退出码：分析正常完成（含“整次测量矛盾”这一有效结论）为 `0`；
文件缺失/JSON 或 schema 错误为 `2`。

## 4. 输入 JSON Schema（`forensic-recipe-case/1.0`）

```json
{
  "schema": "forensic-recipe-case/1.0",
  "bands": ["B450", "B520", "B580", "B650", "B720"],
  "tolerance": 1e-8,
  "relative_tolerance": 0.0,
  "range_max": 1.0,
  "recipe_limits": {"share_min": 1, "share_max": 4,
                    "max_colorants": 3, "min_colorants": 1},
  "calibration": {
    "gain_candidates": [0.8, 1.0, 1.25],
    "dark_candidates": [0.0, 0.02]
  },
  "colorants": [{"id": "C_red", "response": [0.02, 0.05, 0.10, 0.16, 0.12]}],
  "papers":    [{"id": "P_W", "response": [0.80, 0.82, 0.81, 0.80, 0.78]}],
  "records": [
    {"id": "ink_A", "role": "unknown_ink", "scan_id": "S1",
     "paper_id": "P_W", "reading": [1.0, 1.0, 0.5, 0.5, 0.5],
     "saturated_bands": [0]},
    {"id": "card_1", "role": "calibration_card", "scan_id": "S1",
     "paper_id": "P_W", "reading": [...], "saturated_bands": [],
     "recipe": {"colorants": [{"id": "C_red", "share": 2}]}}
  ],
  "query": {"ink_ids": ["ink_A", "ink_B"]}
}
```

要点：

- `response` / `reading` 长度必须等于 `bands` 长度；份额为正整数，
  配方色料数受 `max_colorants` 限制。
- `saturated_bands` 是波段下标（从 0 开始）；这些波段的 `reading`
  填饱和端值，模型只按删失下界使用。
- 卡片必须带已知 `recipe`；未知墨迹不得带配方。
- `query.ink_ids` 可省略：此时要求案件中恰好有两条 `unknown_ink`。

## 5. 公开 API

```python
from forensic_recipe import (
    load_case, analyze_case, render_text_report,
    enumerate_recipes, enumerate_calibrations,
    fit_ink_standalone, fit_ink_under_calibration,
    forward_reading, Recipe, Calibration,
    STATUS_NECESSARILY_SAME, STATUS_POSSIBLY_SAME,
    STATUS_NECESSARILY_DIFFERENT, STATUS_CONTRADICTION,
)

case = load_case("data/synthetic/same_recipe.json")
result = analyze_case(case)          # 也可 analyze_case(case, ink_ids=("ink_A","ink_B"))

print(result.status, result.status_zh)   # necessarily_same 必然同配方
print(result.summary_zh)
print([c.to_dict() for c in result.feasible_calibrations])

# 枚举规模（穷尽性）
print(result.counts)                  # recipes_enumerated / calibrations_enumerated ...

# 每个候选校准下两墨各自的相容配方集合
for ev in result.evaluations:
    print(ev.calibration, ev.cards_ok,
          {ink: [str(r) for r in rs] for ink, rs in ev.ink_recipes.items()})

# 可代回原读数的见证（含逐波段证据）
w = result.same_witness or result.different_witness
print(w.calibration, w.recipes, w.all_compatible())
for ev in w.evidence:
    for b in ev.bands:
        print(b.band, b.observed, b.predicted, b.residual, b.saturated, b.compatible)

# 矛盾诊断（仅 status == measurement_contradiction）
if result.contradiction:
    print(result.contradiction.stage, result.contradiction.message_zh)

# 中文文本报告 / JSON 字典
print(render_text_report(result))
report_dict = result.to_dict()

# 对照基线：单墨脱离卡片的完整自由拟合（诊断用，不是正式结论）
standalone = fit_ink_standalone(case, "ink_A")
print(standalone.unique_recipe(), [str(r) for r in standalone.recipes])
```

主要对象：

- `CaseData`：案件全部输入（`config / colorants / papers /
  gain_candidates / dark_candidates / records / query_ink_ids`），
  `validate()` 做交叉校验。
- `Recipe`：规范化配方（按色料 id 排序的 `(id, 正整数份额)` 元组，
  可哈希、可做集合身份）；`Recipe.from_dict` / `to_dict`。
- `Calibration(gain, dark)`；`Record`；`BandEvidence` /
  `RecordEvidence` / `Witness`。
- `AnalysisResult`：`status` 四分类常量、`feasible_calibrations`、
  `evaluations`（每个候选校准的卡片与两墨配方集合）、
  `same_witness` / `different_witness`、`contradiction`、
  `to_dict()`。
- `forensic_recipe.synthetic.build_scenario(name)`：返回
  `(CaseData, expectation)`；`SCENARIO_NAMES` 列出全部场景；
  `generate_all(out_dir)` 落盘 JSON + manifest。

## 6. 本地合成验证范围与实测结果

全部数据由包内合成器按同一正演模型生成（确定性，无外部数据），
覆盖正常路径与题面要求的边界/交错：

| 场景 | 验证点 | 预期 | 实测 |
| --- | --- | --- | --- |
| `same_recipe` | 正常同配方；3 张已知卡片唯一锁定 `(1,0)`；两墨配方唯一 | 必然同配方 | ✅ |
| `different_recipe` | 两墨不同配方、不同纸张；配方集合不交 | 必然不同 | ✅ |
| `metamer_possible_same` | 两种色料在 5 波段响应完全相同（同色异谱） | 可能同配方（同/异见证都存在） | ✅ |
| `saturation_censored` | 两带真实预测 1.2 > 量程 1.0，记录饱和端；删失判定 | 必然同配方（真实配方不被误拒） | ✅ |
| `contradiction_cards` | 一张卡片来自候选集外校准 `(1.37,0.01)` | 整次测量矛盾（`cards` 阶段） | ✅ |
| `twist_switch_contradiction` | 两墨单独拟合唯一同配方 `C_blk×1@g=2`；卡片只接受 `g=1` | 整次测量矛盾（`ink_recipe` 阶段），结论反转 | ✅ |
| `twist_alias_flip` | 诱饵校准 `g=2` 下共同 `X×1`；卡片校准 `g=1` 下真实配方 `TA/TB` | 必然不同，结论反转 | ✅ |
| `noise_robust_extra`（测试构造） | 全读数叠加 ±1e-5 确定性噪声、容差 1e-4 | 必然同配方且见证相容 | ✅ |

实测证据（本机 macOS / Python 3.11.6）：

- `python3 -m unittest discover -s tests -v` → **Ran 37 tests … OK**
  （完整日志：`validation/test-run.log`；本机 Python 3.11.6 约 4.6 s）。
- `python3 scripts/run_validation.py` → **8/8 PASS**，逐场景耗时
  0.001–0.23 s；摘要见 `validation/scenario_summary.md` /
  `scenario_summary.json`，逐场景完整报告见 `validation/reports/`。
- 所有见证均通过独立的“公开正演 API 重新代回”断言
  （`tests/test_joint_classification.py::assert_witness_roundtrip`），
  精确场景最大残差为 `0` 或浮点量级（别名场景 2.8e-17），噪声场景
  最大精确残差 9.8e-6（与注入噪声一致）。
- 专项边界测试还断言：饱和删失不等式方向（预测 0.99 被拒、
  1.0/1.2/1.9 相容）、容差边界、配方规范化/非法份额、正演手算值、
  跨扫描查询报错、其他扫描记录不约束本扫描、JSON/schema 错误路径、
  CLI 文本/JSON/`--out`/缺文件退出码。

## 7. 设计边界与使用注意

- 枚举是**完备的**（配方与校准候选均为有限离散空间的全组合），
  因此结论是“与全部已知读数相容”的严格逻辑分类，而非概率推断；
  结论强度受候选库、份额范围、波段数与容差约束。若真实参数不在
  候选网格/份额范围内，模型会如实给出矛盾或更宽的相容集合，
  不会强行拟合。
- 容差用于吸收浮点与（可选的）微小合成噪声；真实案件应按仪器
  不确定度设置 `tolerance / relative_tolerance`。容差过大可能把
  `necessarily_same` 降级为 `possibly_same`，这是数据区分度的真实
  反映。
- 当前饱和建模只实现题面所述的**高端饱和删失**（`saturated_bands`
  统一以 `range_max` 为下界）；未建模低端欠量程、波段相关量程或
  非线性仪器响应——这些可在 `model.evaluate_bands` 中扩展而不改变
  联合分类框架。
- 混合模型是题面规定的**线性整数份额叠加**（纸底加色料线性响应，
  再统一乘增益加暗电流）；未引入减法混色/Kubelka-Munk 等物理模型。
- 本仓库只包含题面要求的防御性/取证判定逻辑与本地合成数据，
  不包含任何利用、入侵或规避载荷；运行不访问网络、不读取凭据、
  不安装依赖。
