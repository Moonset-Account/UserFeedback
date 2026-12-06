# projector_verify —— 定频投影机屏摄条纹周期 / 亮拍数联合校验模块

鉴定两段屏摄（及一块标定片）是否可能录到**同一台定频投影机**。实验室给出每段的
逐行采样时刻（整数 µs）、条纹明暗观测和候选周期范围（整数 µs）；每段有独立
未知起相；设备每个周期只亮一段**连续的固定拍数**，亮区允许跨过周期零点；被标作
遮挡的行不参与判定。

本模块用纯 Python 3.11 标准库实现一个**精确约束枚举器**：求出候选范围内能同时
解释两段屏摄与标定片的**全部 `(周期 P, 亮拍数 k)`**，并为每个候选提供各段全部
可行相位与逐行预测；当多个周期在全部现有观测上不可区分时，把它们作为**观测等价
候选组**完整报告，而不是凭最小残差单选一个“设备一致”结论。

> 仅使用本地合成数据与离线普通功能测试；不联网、不读取凭据、不安装依赖，
> 也不生成或运行任何攻击/利用载荷。

---

## 1. 模型与相位约定（全项目统一）

- 时间与周期均为整数微秒。对周期 `P`，第 `i` 行采样时刻 `t_i` 映射到余数环：
  `r_i = t_i mod P`（Python 取模对负时刻也给出 `0..P-1` 的正确环余数）。
- 亮区是余数环上一段长度恰为 `k` 的**连续循环窗口**，起点（相位）为 `s`：

  ```text
  预测亮  iff  (r_i - s) mod P < k
  即亮窗口 W(s, k) = {s, s+1, ..., s+k-1} mod P
  ```

  `s` 就是“亮区在 `t mod P` 坐标上的起点”，可位于任意余数，因此亮区天然可以
  跨过周期零点（例如 `P=10, k=3, s=8` 的亮区是 `{8,9,0}`）。
- 每个数据集（`clip_a`、`clip_b`、`calibration`）的 `s` 互相独立——对应每段
  独立未知起相；但 `(P, k)` 必须为三者共享。
- `k` 是周期内连续亮拍数；在整数 µs 网格上一拍即一个整数时间格，默认枚举
  `1..P`，也可用 `BeatBounds(lo, hi)` 限定绝对拍数范围（`hi=None` 表示按 `P` 截断）。
- 遮挡行（`occluded=true`）完全不进入约束与残差统计；复核视图仍会给出其预测，
  但 `match=null` 并标注“遮挡”。

### 枚举算法（精确、无浮点）

对单个段与固定 `P`：

1. 把每条未遮挡行写入余数状态 `亮 / 暗 / 未观测`。若同一余数出现互相矛盾的
   明暗标签，则任何相位都无法解释该 `P`（周期波形在同一相位取值唯一），直接淘汰。
2. 对每个可能的窗口起点 `s`，计算：
   - `k_lo(s)`：覆盖全部亮余数所需的最短窗口长度
     `= 1 + max_{亮余数 b} (b - s) mod P`（无亮观测时为 1）；
   - `k_hi(s)`：窗口向前不遇到任何暗余数的最大长度
     `= min_{暗余数 d} (d - s) mod P`（无暗观测时为 `P`）。
   于是起点 `s` 可行的拍数恰为区间 `[k_lo(s), k_hi(s)]`（再与拍数配置取交）。
3. 对所有 `s` 的区间做差分数组并集，得到该段在 `P` 下的全部可行 `k`；
   对指定 `k`，全部可行相位即满足 `k_lo(s) ≤ k ≤ k_hi(s)` 的所有 `s`。
4. 跨段取 `k` 集合交集，得到联合候选 `(P,k)`；相位逐段独立收集。

该算法是题面模型的完备枚举：不存在“近似最优但漏掉候选”的问题；所有报告候选的
残差均为 0。

### 别名与判定策略

所有被枚举到的候选都在全部未遮挡行上精确复现观测，因此它们的逐行预测指纹相同，
会被归入同一个 `EquivalenceGroup`（组内列出全部周期、拍数与候选 id，并带指纹
SHA-256 留痕）。判定分三态：

| `verdict.status` | 含义 | `same_device_possible` |
| --- | --- | --- |
| `explained_unique` | 全案件只有唯一 `(P,k)` | `true`（可作为一致解释） |
| `explained_ambiguous` | 存在多个 `(P,k)`，在现有观测上等价/欠定 | `true`，但明确声明周期/拍数未被唯一识别 |
| `no_explanation` | 范围内无任何联合解释 | `false`（现有观测不支持同一设备） |

模块**没有**“取残差最小的一个周期作为结论”的路径——所有候选残差都是 0；
`best_phases()` 仅用于诊断最小残差并列情况。需要收敛周期时，报告建议增加更密、
跨更多周期的逐行采样或更长观测。

---

## 2. 目录结构

```text
projector_verify/
  __init__.py     # 公开 API 导出
  model.py        # Row / Segment / Case / PeriodRange / BeatBounds、JSON 载入与归一化
  engine.py       # 余数分析、全量枚举、等价分组、判定、候选复核视图
  synthetic.py    # 确定性本地合成数据生成器（仅测试/演示）
  cli.py          # `python3 -m projector_verify.cli` 命令行
verify.py         # 根目录便捷入口（等价于 -m projector_verify.cli）
tests/
  oracle.py                 # 独立暴力预言机（三层枚举 + 逐行判定）
  test_engine_oracle.py     # 随机/穷尽小案例与预言机逐项比对
  test_scenarios.py         # 同源恢复、跨零、遮挡、别名、反例、边界
  test_io_cli.py            # 输入归一化、JSON 往返、CLI 与演示子进程
examples/
  case_alias.json           # 手工可算的 P10/P20 周期别名交错案件（含遮挡行）
  case_same_device.json     # 稠密采样、唯一恢复 P=100,K=37 的合成案件
  case_real_scale.json      # 16667µs 真实量级、稀疏采样的多候选案件
scripts/
  run_demo.py               # 三个叙事场景的端到端演示（带断言）
  make_examples.py          # 重新生成 examples/ 下合成案件
docs/
  test_run_output.txt       # 最近一次验收命令的完整真实输出
  demo_output.txt           # 最近一次演示脚本的完整真实输出
README.md
```

---

## 3. 运行方法

环境：Python 3.11.6（仅标准库；开发机另有 numpy/pytest 但本项目不使用）。

```bash
# 题面指定的验收命令（在工作区根目录执行）
python3 -m unittest discover -s tests -v

# 端到端合成演示（正常同源 / 跨零别名 / 反例，内置断言）
python3 scripts/run_demo.py
# 或
python3 verify.py demo
python3 -m projector_verify.cli demo

# 重新生成 examples/ 合成案件
python3 scripts/make_examples.py
```

CLI 校验与复核：

```bash
# 全量候选 + 等价组 + 判定（文本）
python3 verify.py verify examples/case_alias.json

# 机器可读 JSON 报告
python3 verify.py verify examples/case_alias.json --json --out report.json

# 复核员点开候选：各段全部可行相位 + 逐行预测表
python3 verify.py inspect examples/case_alias.json --candidate P10-K3

# 指定某段选中的相位（必须属于可行相位集合，否则退出码 2）
python3 verify.py inspect examples/case_alias.json --candidate P10-K4 \
  --phase clip_a=7 --json
```

CLI 退出码：`0` 表示分析成功（无论判定是 explained 还是 no_explanation）；
`2` 表示输入文件/格式错误、未知候选或非法相位。

---

## 4. 输入格式

JSON 案件（也可用 Python 对象直接构造）：

```json
{
  "name": "case-001",
  "period_range": [16000, 17000],
  "beat_range": [1, 4200],
  "segments": [
    {
      "name": "clip_a",
      "role": "segment",
      "rows": [
        {"t": 123, "y": 1},
        {"time_us": 480, "bright": "暗", "occluded": false}
      ]
    },
    {
      "name": "clip_b",
      "role": "segment",
      "rows": [
        {"time_us": 0, "label": true},
        {"time_us": 137, "observation": 0, "occluded": true}
      ]
    }
  ],
  "calibration": {
    "name": "calibration",
    "role": "calibration",
    "rows": [
      {"time_us": 10, "bright": "亮"},
      {"time_us": 20, "bright": "暗"}
    ]
  }
}
```

兼容的键名与取值：

- 时刻：`time_us / timestamp_us / timestamp / time / t / ts`，整数或整值浮点/数字字符串；
- 明暗：`bright / is_bright / label / y / observation / value / stripe`；
  接受 `true/false`、`1/0`、`"bright"/"dark"/"b"/"d"/"亮"/"暗"/"明"/"黑"` 等；
- 遮挡：`occluded / is_occluded / blocked / masked / hidden / mask / occlusion / "遮挡"`；
- 拍数范围 `beat_range` 可选，`[lo, hi]` 中 `hi` 可为 `null`（表示 `P`）；
- 也支持 `datasets: [{...,"role":"calibration"}]` 统一列表，以及
  `segment_a/segment_b` 两个顶层字段、平行数组 `times+labels(+occluded)` 写法。

---

## 5. 公开 API

```python
from projector_verify import (
    Case, Segment, Row, PeriodRange, BeatBounds,   # 数据模型
    load_case, case_from_dict, dump_case,          # IO
    verify_case, inspect_candidate,               # 主流程
    predict_label, row_predictions, best_phases,   # 预测/残差诊断
    analyze_period, feasible_phases, phase_runs,   # 单段分析
    narrative_alias_case, narrative_same_device_case,
    narrative_mismatch_case, generate_case,        # 本地合成数据
)
```

### `verify_case(case, *, max_candidates=None, with_phases=False) -> VerificationReport`

枚举 `case.period_range` 闭区间内所有联合可行 `(P,k)`。报告关键字段：

- `candidates: list[Candidate]`，每个 `Candidate` 有
  `candidate_id`（如 `"P10-K3"`）、`period`、`beats`、`residual=0`；
  `with_phases=True` 时还带 `phases: {段名: [全部可行相位]}`；
- `equivalence_groups: list[EquivalenceGroup]`：`group_id / candidate_ids /
  periods / beats / signature_hash / note`；
- `verdict: Verdict`：`status / same_device_possible / unique_period /
  unique_beats / alias_periods / message / policy`；
- `periods_scanned / periods_with_conflict / periods_without_common_beats` 扫描统计；
- `report.to_dict()` / `report.to_json()` 序列化（CLI `--json` 即此结构）。

### `inspect_candidate(report, candidate_id, selected_phases=None) -> CandidateView`

复核员“点开候选”：对每个数据集返回

- `feasible_phases`：该候选在该段的**全部**可行起点相位（升序）；
- `phase_runs`：压缩后的连续相位区间，便于界面展示；
- `selected_phase`：默认最小可行相位，或由 `selected_phases={"段名": s}` 指定；
- `rows: list[RowPrediction]`：每行的 `time_us / residue / observed /
  predicted / match（遮挡行为 None）/ occluded`。

指定不在可行集合内的相位抛 `ValueError`；未知候选 id 抛 `KeyError`。

### 最小用法

```python
case = load_case("examples/case_alias.json")
report = verify_case(case)
print(report.verdict.status, len(report.candidates))
view = inspect_candidate(report, "P10-K3")
for seg in view.segments:
    print(seg.name, seg.feasible_phases)
    for row in seg.rows:
        print(row.row_index, row.time_us, row.observed, row.predicted, row.match)
```

直接构造案件：

```python
a = Segment.from_arrays("clip_a", times=[8, 9, 10, 11, 12],
                        labels=[1, 1, 1, 0, 0])
b = Segment.from_arrays("clip_b", ...)
cal = Segment.from_arrays("calibration", ..., role="calibration")
case = Case(period_range=PeriodRange(8, 24), segments=[a, b],
            calibration=cal, beat_bounds=BeatBounds(1, None))
```

### 预测与残差诊断

```python
predict_label(10, period=10, beats=3, phase=8)          # t=10 -> True（亮区跨零）
row_predictions(segment, 10, 3, 8)                        # 逐行预测
best_phases(segment, 10, 3)                               # -> (最小残差, 全部最优相位)
```

---

## 6. 验证范围与实测证据

验收命令 `python3 -m unittest discover -s tests -v` 在本机
（macOS Darwin，Python 3.11.6）实测：

```text
Ran 28 tests in 3.036s
OK
```

多次运行约 2.9–3.1 秒，退出码 0。完整逐用例输出见
`docs/test_run_output.txt`（最近一次运行的真实留存）；演示输出见
`docs/demo_output.txt` 与 `docs/cli_demo_output.txt`
（`scripts/run_demo.py` 与 `python3 -m projector_verify.cli demo`
三个场景全部 `[PASS]`，退出码 0）。

测试覆盖（全部为本地合成输入，无真实设备/网络）：

1. **独立预言机交叉核对**（`tests/test_engine_oracle.py`）：`tests/oracle.py`
   用最直白的 `P → k → s → 逐行` 三层暴力枚举作为独立基准，对
   - 40 组由真实 `(P∈[6,18], k, 随机/跨零相位)` 生成的三段随机案件
     （含随机行数、时间模式、抖动、遮挡率与遮挡行标签翻转、随机拍数范围）；
   - 25 组随机明暗标签案件（含矛盾与空解）；
   - 固定 5 个时间点上 **全部 2^5=32 种明暗序列**的穷尽案件；
   - 上述穷尽序列再加 2 个遮挡行（且遮挡标签取反）的 32 组案件；

   逐一断言引擎的候选 `(P,k)` 集合、每个候选每段的**全部可行相位**、以及
   `with_phases=True` 的相位字典与暴力结果**完全相等**。
2. **题面业务场景**（`tests/test_scenarios.py`）：
   - 稠密采样唯一恢复 `P=100,K=37` 与三段独立跨零相位（`89/95/87`），
     复核视图逐行全一致；
   - 真实 µs 量级（`P=16667,K=4200`）合成案件中真实候选与真实相位可被
     `inspect_candidate` 找回；
   - **跨零边界**：`P=10,K=3,s=8` 窗口 `{8,9,0}`，`t=10`（余数 0）预测亮；
   - **周期别名交错**：`t=[8,9,10,11,12]→亮亮亮暗暗` 同时被
     `P10-K3(s=8)`（窗口 `{8,9,0}`）与 `P20-K3(s=8)`（窗口 `{8,9,10}`）解释，
     断言二者在同一等价组、指纹相同、判定为 `explained_ambiguous` 且
     `unique_period=None`，并验证所有候选残差为 0、`best_phases` 并列；
   - **遮挡剔除**：向遮挡行追加与既有观测矛盾的标签，候选集合不变、
     不产生余数冲突、视图中遮挡行 `match=None`；
   - **反例**：A/标定片来自 `P=12`、B 来自 `P=13` 的稠密案件，引擎与暴力
     预言机均得空集，判定 `no_explanation`；
   - 余数同相位矛盾淘汰、全遮挡案件报错、周期区间端点闭区间、
     周期/拍数范围校验、拍数范围约束、未知候选/非法相位报错、负时刻环取模。
3. **IO 与 CLI**（`tests/test_io_cli.py`）：多种键名与中英文标签归一化、
   非法输入报错、JSON 往返（含默认 `beat_range=[1,null]`）、示例文件校验、
   `cli.main` 的 verify/inspect（文本与 JSON、`--out`、非法相位退出码 2）、
   `python -m projector_verify.cli` 子进程、`scripts/run_demo.py` 子进程断言。

### 性能说明（实测，供规模化参考）

- 算法对每个 `(段,P)` 为 `O(P + n + m log m)`（`m` 为有观测余数个数），
  复核相位计算为 `O(P)` 且按 `(段,P)` 缓存；枚举总成本随候选周期区间内
  `Σ P` 线性增长。
- 测试规模（`P≤~110`、每段 ≤700 行、数十个随机/穷尽案件）整套 28 测试约 3 秒。
- 压力参考：三段各 260 行、候选范围 `[16000,17000]`（1001 个周期）的稀疏
  合成案件，`verify_case` 在本机约 20 秒、产出 4558 个等价候选；聚焦到
  `[16640,16690]`（51 个周期）后演示与测试均为亚秒~秒级。候选极多属数据
  欠定的真实表现，模块按要求返回全部候选而非截断。

---

## 7. 边界、假设与后续可扩展点

- 题面观测按**精确二元明暗**处理，不建模采样噪声/曝光积分；因此“能解释”指
  零矛盾精确拟合。若真实数据存在误标，可用 `best_phases()`/`phase_mismatches()`
  做残差诊断，或在调用方先做清洗；模块不擅自引入容差以免漏掉题面要求的
  全量精确候选。
- 离散拍网格取 1 µs；若实验室的“拍”另有时钟粒度，可在构造案件时把时刻与周期
  统一换算到该粒度的整数格（API 只要求整数单位）。
- 结论强度：存在联合候选只说明“**不能排除**同一台定频投影机”；当等价组含多个
  周期时，现有观测不足以唯一认定周期，更不能仅凭最小残差确认设备一致——
  这正是本模块输出完整候选集与别名组的原因。
- 本仓库不含任何真实屏摄/账户/网络访问；`examples/` 与 `projector_verify/synthetic.py`
  的数据均由固定种子按题面模型生成，可离线复现。
