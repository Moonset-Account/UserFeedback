# 复印件周期浅痕 · 设备归属核验库

针对“一批待鉴定复印件上的周期性浅痕”，在给定**演练设备参数**（滚筒周长、
每圈固定痕迹位置、进纸方向、相邻走纸距离的有限候选）与**两叠纸的页级观测**
（每页可观测纵向区间、带误差的痕迹位置）时，检验两叠纸能否来自
**同一连续作业**，并返回可复算的 `设备 / 走纸方向 / 间隔 / 初相位`；
若不能，则逐设备列出共同归属被排除的证据。

- 语言：Python 3.11.6（开发与实测版本；仅使用标准库，无第三方依赖）
- 数据：全部验证数据由库内 `attribution.synthetic` 在本地按同一几何模型合成
- 网络/凭据/安装：不联网、不读取任何凭据、不安装依赖；库只实现题面规定的
  防御性归属判断，不含任何利用或攻击载荷

---

## 1. 运行方法

在仓库根目录（本 README 所在目录）执行：

```bash
# 运行全部单元/场景测试（题面要求的命令）
python3 -m unittest discover -s tests -v

# 运行五个端到端合成场景并打印中文核验报告（脚本内含断言）
python3 scripts/demo_scenarios.py

# 语法编译检查（可选）
python3 -m compileall -q attribution tests scripts
```

实测结果（本机 macOS / Python 3.11.6）：

- `python3 -m unittest discover -s tests -v`：**Ran 53 tests … OK**，约 0.8–1.0 秒；
  其中 `tests/test_demo_script.py` 会以子进程方式再次运行演示脚本并校验其输出。
- `python3 scripts/demo_scenarios.py`：退出码 0，末尾打印 `DEMO OK`，
  五个场景的内置断言全部通过。

---

## 2. 核心模型与坐标约定（可复算基础）

全库（求解器与合成数据生成器）共用同一套约定，因此返回的参数可以用
`predict_positions` 逐页重算并与报告中的匹配明细逐项对照。

- `y`：页内纵向坐标（mm 或任意统一长度单位），从页面进纸参考边（前缘）
  沿走纸正方向量起。
- `X`：作业走纸坐标。作业首页参考边在 `X = 0`；第 `k` 个整数页步的页面
  参考边在 `X = k*d`，`d` 为相邻走纸距离候选。
- `u ∈ [0, C)`：滚筒相位坐标，`C` 为滚筒周长；设备每圈固定痕迹位于
  `φ_m`（`0 ≤ φ_m < C`）。
- `s ∈ {+1, -1}`：进纸方向符号，表示滚筒相位坐标与页内纵向坐标同向/反向。
- `θ`：初相位，即 `X = 0` 处与纸张接触的滚筒相位。

连续转动关系：

```
θ + s * (k*d + y) ≡ φ_m (mod C)
```

第 `k` 页上该痕迹在第 `n` 圈的预测位置：

```
y = s * (φ_m + n*C - θ) - k*d,   n ∈ Z
```

由此落实题面的关键约束：

1. **同一作业只有一组全局 `(设备, s, d, θ)`**；所有页面按连续页序号 `k`
   预测，分页或缺页处**不允许为每页/每叠另选初相位**。
2. **观测窗语义**：只枚举落在每页闭区间 `[lo, hi]` 内的预测；窗外痕迹
   不可见，既不计漏记也不参与匹配；窗口端点按包含处理。
3. **误差闭区间**：观测痕迹带误差半径 `e`，匹配条件为
   `|y_obs − y_pred| ≤ e`（另加 `1e-9` 量级浮点余量）；误差边界上的
   偏差按“匹配”处理。
4. **作业合计计数**：窗内“预测但未记录”的漏记数与“记录但无预测对应”的
   多记数，在两叠全部页面上**合计**，与调用方给定的
   `max_missing / max_extra` 预算比较（预算不是每页配额）。

匹配使用补齐方阵的 Hungarian 最小权分配：先最大化可行匹配基数，再最小化
残差和；`tests/test_matching.py` 用 120 组随机小例与暴力枚举对照验证了
基数与最小残差。

---

## 3. 目录结构

```
workspace/
├── attribution/                 # 核验库（纯标准库）
│   ├── __init__.py               # 公开 API 出口
│   ├── model.py                  # Mark / PageObservation / Stack / DeviceSpec
│   ├── geometry.py               # 连续转动公式、圆周运算、预测枚举
│   ├── matching.py               # Hungarian 最优二分匹配
│   ├── engine.py                 # 候选搜索、两叠核验、结果与中文报告
│   └── synthetic.py             # 本地合成数据与预设设备目录
├── scripts/
│   └── demo_scenarios.py         # 5 个端到端场景（正常/噪声预算/歧义/重置反例/缺页）
├── tests/                        # 8 个 test_*.py，共 53 个用例
├── README.md
├── requirements.txt              # 仅注释：无第三方依赖
└── .gitignore
```

---

## 4. 公开 API

### 4.1 输入数据模型

```python
from attribution import DeviceSpec, Mark, PageObservation, Stack

device = DeviceSpec(
    device_id="DEV-A",
    drum_circumference=200.0,          # 滚筒周长 C > 0
    mark_positions=(35.0, 120.0),      # 每圈固定痕迹相位 φ_m ∈ [0, C)
    feed_spacings=(297.0, 300.0, 210.0),  # 相邻走纸距离 d 的有限候选（非空、>0）
    feed_direction=1,                  # 设备声明进纸方向：+1 / -1；也可给 (1, -1)
                                       # 表示两种方向都纳入搜索
    note="可选说明",
)

page = PageObservation(
    page_id="job-page-00",
    interval=(0.0, 297.0),             # 本页可观测纵向闭区间 [lo, hi]
    marks=(
        Mark(position=22.5, error=0.2), # 带误差半径的观测痕迹
        Mark(position=107.5, error=0.2, label="M2"),  # label 仅用于报告
    ),
    job_index=0,                       # 可选：该页在作业连续页步轴上的真实序号
)

stack_a = Stack("STACK-A", (page0, page1, page2))
stack_b = Stack("STACK-B", (page3, page4, page5))
```

构造时会校验：`C>0`、相位在 `[0,C)`、间隔候选非空且为正、区间 `lo≤hi`、
误差非负、`Stack` 非空且页 ID 不重复、设备 ID 不重复等，违规抛出
`ValueError/TypeError`（中文信息）。

### 4.2 两叠共同作业核验（主入口）

```python
from attribution import verify_common_job

result = verify_common_job(
    stack_a,
    stack_b,
    devices=[device_a, device_b, ...],
    max_missing=2,        # 两叠合计允许的窗内漏记次数（默认 0）
    max_extra=1,           # 两叠合计允许的窗内多记次数（默认 0）
    gap_candidates=None,   # 叠间页步 G 的有限候选；None = 严格首尾相接（见 §5）
    refine=True,           # 是否对初相位做圆周均值迭代精修（默认开启，确定性）
    top_k=20,              # to_dict 中保留的全局候选数
)

if result.accepted:
    h = result.best.hypothesis
    print(h.device_id, h.direction, h.spacing, h.phase, h.gap)
    print(result.conclusion)
else:
    print(result.report_text())       # 中文排除证据报告
    for ev in result.device_evidence:
        print(ev.device_id, ev.combinations_tried, ev.reasons)

# 机器可读（可直接 json.dumps，全部为基础类型）
payload = result.to_dict()
```

`VerificationResult` 主要字段：

| 字段 | 含义 |
| --- | --- |
| `accepted` | 是否存在满足作业合计预算的全局假设 |
| `conclusion` | 一句话中文结论 |
| `best` | 排序第一的 `CandidateReport`（含完整逐页明细） |
| `ranked` | 全部 `(设备×方向×间隔×定位)` 组合各自最佳 θ 的排序结果 |
| `device_evidence` | 逐设备的最佳候选、尝试组合数与排除理由 |
| `stack_a_ranked / stack_b_ranked` | 分别对两叠单独做归属分析的 Top 候选（歧义对照） |
| `budgets / search_info` | 预算与搜索范围（设备数、评估组合数、页数、痕迹数、使用的 G 候选） |

`CandidateReport` 提供 `matched_count / missing_count / extra_count /
max_residual / discrepancy(=漏+多)`、`meets_budget(...)`、`pages`
（每页的预测位置、匹配对残差与容差、漏记位置、多记观测）与 `to_dict()`。

### 4.3 可复算：用返回参数重算

```python
from attribution import predict_positions

h = result.best.hypothesis
device = next(d for d in devices if d.device_id == h.device_id)

preds = h.recompute(device, page_index=3, interval=(0.0, 297.0))
# 等价于直接调用：
preds = predict_positions(
    circumference=device.drum_circumference,
    mark_phases=device.mark_positions,
    direction=h.direction,
    spacing=h.spacing,
    phase=h.phase,
    page_index=3,
    interval=(0.0, 297.0),
)
for p in preds:
    print(p.position, p.phase, p.revolution, p.global_x)
```

报告中每条匹配都给出 `观测位置 ↔ 预测位置 (φ, n) 残差 ≤ 误差`，
任何人都可按上述公式独立复算。

### 4.4 单叠/任意页序列分析

```python
from attribution import analyze_stack, analyze_pages

ranked = analyze_stack(stack_a, devices)          # 栈内按页序连续编号，原点 k=0
ranked = analyze_pages([
    (page0, 0),                 # (PageObservation, job_index)
    (page1, 1),
    ("STACK-B", page2, 5),      # (stack_id, PageObservation, job_index)
], devices)
```

`analyze_stack` 用于展示“单看一叠/一张纸可匹配多台设备”的歧义面；
两叠联合核验 `verify_common_job` 才施加跨叠的单一初相位约束。

### 4.5 本地合成数据（测试与演示用）

```python
from attribution import (
    preset_catalog, generate_job, simulate_page,
    split_two_stacks, strip_job_index,
)

catalog = preset_catalog()   # 4 台带歧义设计的演练设备
job = generate_job(
    catalog[0], direction=1, spacing=300.0, phase=12.5,
    page_count=6, noise=0.2, error=0.35, seed=20261202,
    miss_probability=0.15, extra_count=1, extra_error=0.2,
)
stack_a, stack_b = split_two_stacks(job, first_count=3)
```

`simulate_page` 支持按预测序号指定漏记、注入指定/随机多记与逐痕误差；
`split_two_stacks(..., drop_page_indexes={2,3,4})` 可制造缺页；
`strip_job_index` 去掉真实页序号，模拟“只给两叠与栈内顺序”的证据形态。

---

## 5. 分页、缺页与叠间定位语义（重要）

库不会在分页或缺页处重置初相位；页序号轴 `k` 的来源有三种，按优先级：

1. **默认首尾相接**（`gap_candidates=None` 且 B 叠页未显式编号）：
   A 叠第 `i` 页 `k=i`；B 叠第 `j` 页 `k=len(A)+j`。即把指定的两叠按
   给定顺序视为同一连续分页序列——这是题面“从分页处不能任意另选起始
   相位”的严格执行方式。演示场景 1 即此路径，恢复 `G=3`。
2. **已知缺页/真实页序**：在 `PageObservation(job_index=...)` 上给出真实
   页步序号（例如保留页为 `k=0,1,5,6`，中间缺 `2,3,4`），引擎直接按该
   连续轴计算，`hypothesis.gap=None`。
3. **叠间缺页数量未知**：传 `gap_candidates=(4,5,6)`，对每个候选 `G`，
   B 叠未显式编号页按 `k=G+j` 参与搜索；结果返回使全部证据最优的 `G`。
   演示场景 5 用 `d=297, C=200`（互素）恢复真实 `G=5`；若候选区间不含
   真实 `G`，零预算核验被排除。

> 可辨识性边界（如实说明）：当 `d` 与 `C` 可公度时，不同 `G` 可能给出
> 完全相同的页图案。例如 `d=300, C=200` 时 `2d=3C`，`G=3` 与 `G=5`
> 的预测集合逐页相同；此时返回的 `G` 是与观测一致的一个定位，假设仍
> 可零残差复算。若需要字面缺页数，应提供显式 `job_index` 或选用与 `C`
> 互素的间隔候选。类似地，单相位或具有镜像/旋转对称的少量相位模板存在
> `(s, θ)` 规范冗余：方向以设备声明为准（库只在声明方向内搜索；声明为
> `(1,-1)` 时排名列表会保留等价方向候选）；三相位非对称（手性）模板则
> 可由痕迹链唯一分辨方向（见 `test_reverse_direction_recovered_from_chiral_template`）。

---

## 6. 搜索算法与排除证据

对每个 `设备 × 声明方向 s × 间隔候选 d × 叠间 G` 组合：

1. 由每条观测痕迹与每个设备相位反推初相位投票
   `θ̂ = (φ − s·(y + k·d)) mod C`；
2. 投票数 ≤ 64 时逐一评估所有不同 θ（小规模穷举，保证真实 θ 候选在列）；
   更大规模时做确定性圆周 leader 聚类，只评估高共识簇的圆周均值与
   medoid（每簇两个代表）；
3. 每个 θ 调用 `evaluate_hypothesis`：枚举窗口内全部预测、Hungarian
   匹配、统计作业合计漏记/多记与最大残差；
4. 对排名靠前的候选做圆周均值相位精修与迭代重匹配（确定性，无随机数）；
5. 全部组合按
   `(差异合计, 漏记, 多记, 最大残差, 设备ID, 方向, 间隔, G, θ)`
   排序；全局最佳满足预算即 `accepted=True`，否则
   `device_evidence` 逐设备给出最佳参数、计数与中文排除理由，并定位
   差异最集中的页面。

排除报告示例（演示场景 4：两叠同设备同间隔但 B 叠相位被独立重置）：

```
结论：【共同归属被排除】
共同归属被排除：在 1 台设备、3 个组合上，最佳假设仍有合计差异 12 次，
超过作业合计预算（漏≤0、多≤0）……
● 设备 DEV-A：评估 3 个组合
    最佳：设备=DEV-A | 方向 s=+1 | 间隔 d=300 mm | 初相位 θ=10.0000/200 mm | G=2
    计数：匹配 6，漏记 6，多记 6，最大残差 0.0000
    证据：……仍有 6 个预测痕迹未被记录，超过……漏记预算 0
    证据：……仍有 6 条观测痕迹找不到预测对应，超过……多记预算 0
  问题页 job-page-02 (k=2)：漏记 [25.0, 110.0, 225.0]，多记 [7.0, 122.0, 207.0]
单叠归属：A 叠 Top: DEV-A(θ=10.00, 差异0)；B 叠 Top: DEV-A(θ=113.00, 差异0)
```

两叠各自都能零差异对齐（典型的“分页处另选相位”陷阱），但单一连续作业
假设被排除——这正是本库要防止的误判。

---

## 7. 验证范围（本地合成数据，含边界与交错）

测试全部使用固定种子的本地合成数据或手工构造的边界用例，不依赖任何
外部材料。文件与覆盖：

| 测试文件 | 覆盖内容 |
| --- | --- |
| `tests/test_geometry.py` | 圆周取模/距离/均值、公式相位不变量（正/反方向）、窗口端点包含、窗外省略、反向镜像、非法参数 |
| `tests/test_matching.py` | 一一匹配、误差半径闭区间边界、交叉分配、空侧；120 组随机例与暴力枚举对照最大基数与最小残差 |
| `tests/test_model_validation.py` | Mark/Page/Stack/DeviceSpec 的全部校验与方向归一化 |
| `tests/test_roundtrip.py` | 6 组设备/方向/间隔/相位网格的“生成→核验→恢复”；噪声+保守误差半径；JSON 序列化与两次运行确定性；`Hypothesis.recompute` 复算一致 |
| `tests/test_verify_scenarios.py` | 两叠正常同作业；单页多设备歧义与跨页链消解；作业合计漏/多预算（含跨叠分布）；异设备排除证据；相位重置陷阱（默认布局与 gap 搜索）；缺页显式序号与 `gap_candidates` 恢复/错误区间拒绝；手性模板方向恢复、声明方向约束、单相位方向规范冗余；间隔有限候选；空痕迹与非法预算 |
| `tests/test_boundaries.py` | 窗口双端点恰好命中、窗外近邻不计漏、短窗单圈、空页计数；误差恰好等于半径匹配/超出拒绝、逐痕独立误差；跨页位移与全局坐标连续性；零预算完美解释 |
| `tests/test_interleaving.py` | 4 相位多圈交错恢复（含噪声/漏/多）；相位交错编入的不连贯页序列被排除；可公度间隔下 4 页 12 痕；报告 JSON 与中文文本；排除报告逐设备证据 |
| `tests/test_demo_script.py` | 子进程运行 `scripts/demo_scenarios.py`，断言退出码 0 且五个场景关键结论出现 |

关键实测证据（本工作区实际执行）：

- `python3 -m unittest discover -s tests -v` → `Ran 53 tests in 1.026s — OK`；
  不带 `-v` 同样 `Ran 53 tests … OK`（约 0.84s）。
- `python3 scripts/demo_scenarios.py` → 退出码 0；场景 1 精确恢复
  `DEV-A / s=+1 / d=300 / θ=12.5 / G=3` 且 18 条匹配零差异；场景 5
  恢复缺页边界 `G=5, θ=37`；场景 4 正确输出排除报告。
- `python3 -m compileall -q attribution tests scripts` → 通过。
- 性能旁证：常规规模（4 台设备、两叠各 2–3 页、每页数条痕迹）单次
  `verify_common_job` 约 0.05–0.15 秒；另做过极端压力合成
  （6 设备×2 方向×4 间隔、16 页、177 条痕迹、5 相位），聚类路径下
  约 18 秒完成且正确恢复 `BIG-2 / -1 / d=297 / θ≈52.99`，说明聚类
  降级路径在超大规模下仍给出正确结论（该规模远超题面演练场景）。

---

## 8. 局限与使用建议

- 库实现的是题面规定的**几何/约束核验**：位置误差按给定半径的闭区间
  处理，未建模滑移、非线性畸变或痕迹强度；这些应由上游观测环节保证
  输入的 `error` 与窗口可信。
- `max_missing/max_extra` 是调用方根据鉴定策略给定的作业合计预算；
  库始终返回最小差异候选与全量计数，预算之外的候选仍在 `ranked`/
  `device_evidence` 中可供人工复核。
- 若证据的分页结构本身未知且允许任意大的 `gap_candidates`，则同设备、
  同参数的两个独立作业在数学上可能被某个 `G` 桥接（见 §5 可辨识性
  说明）；此时库会如实返回“存在一个可复算的连续作业解释及其 G”，
  是否采信该定位需要结合纸张实物分页/缺页证据。默认严格首尾相接与
  显式 `job_index` 路径不做这种自由桥接。
- 本库不涉及任何真实设备或网络目标；所有示例数据均为程序合成。
