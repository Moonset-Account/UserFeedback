# pipeorch — 发布流水线故障定位的试验编排与最优决策树库

用 Python 3.11（仅标准库）实现题面所述的试验编排问题：

> 发布流水线不能把每种工具链组合全跑一遍，又需要知道失败究竟由哪个配置交互引起。
> 输入允许的构建配置、禁止的组合、候选故障条件及镜像冷热启动时间。条件是最多三个
> 开关值的合取，假设至多一个条件生效，另有全正常的可能。一次构建返回成功或失败；
> 整个调查允许一份结果丢失，丢失可见但不揭示原结果；已经丢过一次的路径后续不得再
> 假设新结果丢失。下一组构建可以利用已回结果；两个槽同时开出的用例要在见到该组结果
> 前一起确定；同一槽连续使用同镜像可省预热。对最多六种配置、四个候选条件和三轮，
> 找能识别每种情形且最坏耗时最短的决策树。不可辨时指出在允许故障下仍分不开的条件，
> 复演每条叶路径核对。

`pipeorch` 把上述约束建成一个**精确的有限 horizon 极小极大（minimax）动态规划**
求解器：枚举每一轮的双槽批次与所有合法的（含一次丢失的）观测分支，最小化根到叶
所有实现路径中的最大耗时；并用独立的路径历史 oracle 交叉验证最优值，用全量叶路径
复演器核对每一条路径的诊断标签与耗时。

## 1. 建模约定（题面语义到代码的映射）

| 题面概念 | 代码表示 | 语义 |
|---|---|---|
| 允许的构建配置（≤6） | `BuildConfig(id, values, image, build_time=0)` | `values` 是开关名→取值的完整赋值；`image` 决定冷热启动画像 |
| 禁止的组合 | `ForbiddenPattern(pattern, id, reason)` | 开关值合取模式；构造 `Instance` 时校验允许配置不得命中；调度时 `assert_batch_allowed` 防御性拦截；并参与条件可观测性分析 |
| 候选故障条件（≤4） | `FaultCondition(id, literals)` | `literals` 为 1–3 个开关值；条件生效时，**所有字面量都命中的配置构建失败** |
| 全正常 | 内置场景 `NORMAL_ID = "normal"` | 所有配置均成功 |
| 镜像冷热启动时间 | `ImageStartTime(cold, hot)` 与 `Instance.image_times` | 某槽当前镜像与该槽上一次构建镜像相同 → `hot`，否则 `cold`（槽首次使用也算 cold；空转槽不改变画像状态） |
| 一次构建结果 | `BuildStatus.SUCCESS / FAILURE / LOST` | `LOST` 可见（作为树边符号）但对真实结果零信息 |
| 一轮 / 两个槽 | `Instance.max_rounds=3, slots=2`；批次 `batch=(cid0, cid1)`，`None` 表示空槽 | 一轮耗时 = 两槽时长的 **max**（并行）；批次在看到本组任何结果前固定 |
| 至多一份丢失 | 求解器观测展开 | 无丢失时展开真值观测 + 每个占用槽位各一条“仅此位 LOST”分支；`loss_used=True` 的子状态只展开真值分支 |
| 三轮预算 | DP 深度上限 | 到达 `max_rounds` 仍未收敛的信念状态记为不可行 |
| 最坏耗时最短 | `solve()` 的极小极大递推 | `V(s)=min_batch (round_cost(b)+max_obs V(child))` |

关于两个题面未完全限定、但实现中显式给出开关的选择：

1. **同一轮两个槽允许跑同一配置**（`solve(..., allow_duplicate_configs=True)` 默认）。
   这是“同配置双份 + 单点丢失”的冗余手段，在合成实例中被最优树实际使用（例如
   `tiny_two_config_instance` 用 `(x0,x0)` 一轮、10s 扛住任意一个结果丢失）。
   设为 `False` 时每轮两槽必须是不同配置（跨轮重复仍允许，用于丢失后重跑恢复）。
2. **不可辨条件的终止粒度**：默认 `identify="class"`，叶节点可以是“全输出向量相同的
   场景等价类”（例如某条件的唯一匹配组合被禁止、在允许配置上与 normal 完全同向量），
   求解器同时在 `SolveResult.inseparable_groups` 与 `ObservabilityReport` 中明确点名。
   `identify="scenario"` 要求每个叶都唯一指向单个场景；存在结构等价条件时返回
   `feasible=False`。

## 2. 目录结构

```
workspace/
├── pipeorch/                  # 库（仅依赖标准库）
│   ├── model.py               # 输入数据模型、边界校验、模式匹配
│   ├── matrix.py              # 场景×配置成败矩阵、等价类、可观测性/禁止组合分析
│   ├── cost.py                # 冷热启动/槽亲和/并行轮耗时、批次枚举
│   ├── solver.py              # 极小极大 DP 求解器、决策树节点、ASCII 渲染、JSON 字典
│   ├── verify.py              # 每条叶路径全量复演审计（场景 × 丢失位置）
│   ├── runtime.py             # 驱动决策树的编排器、合成 Runner、执行记录、并发执行
│   └── synthetic.py           # 本地合成实例（正常/最大边界/深度3交错/不可辨/欠预算）
├── tests/                     # 45 个 unittest 用例（见第 5 节）
│   ├── test_model_matrix.py
│   ├── test_cost.py
│   ├── test_optimality_oracle.py   # 独立路径历史 oracle + 固定种子随机交叉验证
│   ├── test_verify_runtime.py
│   └── test_boundaries.py
├── examples/
│   └── synthetic_demo.py      # 端到端演示（求解→渲染→复演→运行时注入丢失）
└── README.md
```

## 3. 环境与运行

- Python **3.11.6**（开发与实测版本；使用 3.11+ 语法，无第三方依赖、无网络访问）。
- 运行全部测试（题面指定命令）：

  ```bash
  cd <本工作区>
  python3 -m unittest discover -s tests -v
  ```

  实测结果：**Ran 45 tests … OK**（约 4.3 秒，含一个真实线程重叠用例）。

- 运行端到端合成演示：

  ```bash
  python3 examples/synthetic_demo.py
  ```

  演示会依次求解最大包络实例、不可辨实例，并在三轮深度路径上注入一次第 3 轮丢失，
  全部内置断言通过后打印 `DONE`。

- 字节码自检：`python3 -m compileall -q pipeorch tests examples`。

## 4. 公开 API 与最小用法

```python
from pipeorch import (
    BuildConfig, ImageStartTime, FaultCondition, ForbiddenPattern, Instance,
    solve, replay, Orchestrator, SyntheticRunner, run_synthetic,
)

inst = Instance(
    configs=[
        BuildConfig("c0", {"os": "linux", "cc": "gcc", "opt": "on"}, "img-gcc"),
        BuildConfig("c1", {"os": "linux", "cc": "clang", "opt": "off"}, "img-clang"),
        # ... 最多 6 个
    ],
    conditions=[
        FaultCondition("f_gcc_on", {"cc": "gcc", "opt": "on"}),  # ≤3 字面量、≤4 个
    ],
    image_times={
        "img-gcc": ImageStartTime(cold=100.0, hot=10.0),
        "img-clang": ImageStartTime(cold=80.0, hot=8.0),
    },
    forbidden=[
        ForbiddenPattern({"os": "linux", "cc": "gcc", "opt": "lto"},
                         id="fb-lto", reason="LTO 组合禁止"),
    ],
    max_rounds=3, slots=2,          # 题面默认值；strict_bounds=True 强制 6/4/3/2 包络
)

result = solve(inst)               # 精确最优决策树（默认 identify="class"）
print(result.optimal_worst_time)   # 最坏路径耗时（秒）
print(result.fully_identifiable)   # 所有场景是否都有唯一全向量
print(result.inseparable_groups)   # 仍分不开的条件组
print(result.render())             # ASCII 决策树
print(result.to_dict())           # 可 json.dumps 的树字典

report = replay(result)            # 复演每条叶路径
assert report.ok                   # 标签、边、丢失次数、耗时全部核对通过
print(report.summary())

# 用本地合成 Runner 按某个真实场景 + 指定丢失计划执行树（也可接入自己的 CI Runner）
record, runner = run_synthetic(result, scenario_id="f_gcc_on", loss=(0, 1))
print(record.total_time, record.diagnosis.label_id)
```

接入真实构建系统时实现 `BuildRunner` 协议即可（库本身不执行构建、不联网）：

```python
class MyCIRunner:
    def run(self, config: BuildConfig, ctx: BuildContext) -> BuildStatus:
        # ctx.round_index / ctx.slot / ctx.batch 可用于记录调度上下文
        ...  # 调用流水线，返回 BuildStatus.SUCCESS / FAILURE / LOST
record = Orchestrator(result, MyCIRunner(), concurrent=True).run()
```

关键 API 清单（均从 `pipeorch` 顶层导出）：

- 模型：`Instance, BuildConfig, FaultCondition, ForbiddenPattern, ImageStartTime,
  BuildStatus, Observation, NORMAL_ID, InstanceValidationError` 与常量
  `MAX_CONFIGS=6, MAX_CONDITIONS=4, MAX_ROUNDS=3, MAX_SLOTS=2, MAX_LITERALS=3`。
- 分析：`build_outcome_matrix, equivalence_classes, observability_report,
  condition_matches, pattern_matches, OutcomeMatrix, EquivalenceClass, ObservabilityReport`。
- 耗时/批次：`time_round, slot_duration, all_batches, RoundTiming, SlotTiming`。
- 求解：`solve, SolveResult, SolveStats, DecisionNode, LeafNode, Diagnosis,
  render_tree, tree_to_dict`。
- 复演：`replay, ReplayReport, LeafTrace, RoundTrace`（`ReplayReport.traces`
  含每条实现轨迹的批次、观测、逐轮耗时、丢失位置、叶标签与错误列表；
  `leaf_paths` 是去重后的叶路径清单）。
- 运行时：`Orchestrator, SyntheticRunner, BuildRunner, BuildContext,
  ExecutionRecord, RoundExecution, SlotExecution, run_synthetic`。

## 5. 求解算法与最优性保证

求解器 `pipeorch/solver.py` 是带备忘的递归极小极大搜索。决策状态为
`(belief, rounds_used, last_images, loss_used)`：

- `belief`：与所有**真值观测**一致的场景集合（`LOST` 不加约束）；
- `last_images`：每个槽最近一次使用的镜像，决定下一轮 cold/hot；
- `loss_used`：本路径是否已发生过一次丢失（决定子观测是否还含 `LOST`）。

递推：

```
V(s) = min_{batch b} [ cost(b; last_images_s) + max_{o ∈ Obs(s,b)} V(child(s,b,o)) ]
```

叶终止条件：信念已落入某个全向量等价类（class 模式）或只剩一个场景（scenario 模式），
`V=0`；超过三轮仍未收敛则 `V=∞`。批次按确定性规范顺序枚举，等代价时取枚举最前者，
因此同一实例多次求解得到相同最优值与根批次（有测试断言）。

规模实测（最大演示实例 6 配置/4 条件/3 轮/2 槽，默认允许同轮重复；观测边按
规范键排序，计数跨进程确定）：

```
states_visited=1206  states_memo_hit=51073  batches_evaluated=24768
observation_edges=65832  求解墙钟≈0.5s
```

最优值 `180s` 与根批次 `("c0","c4")` 在多次全新进程运行中保持一致，并有测试
显式断言；重复求解同一实例还会断言最优值与根批次完全相同。

**最优性的独立复核证据**：`tests/test_optimality_oracle.py` 另写了一个不压缩历史的
oracle——以完整 `(batch, observation)` 路径为备忘键、逐条重放矩阵恢复信念、独立枚举
同一极小极大递推。在以下实例上生产求解器与 oracle 的最优值逐位一致（容差 1e-8）：

- 手写 `tiny_two_config_instance`（并断言手工最优值 10s、根批次 `("x0","x0")`）；
- 5 个固定种子的 3 配置/2 条件/2 轮随机实例；
- 1 个 2 配置/2 条件/3 轮实例；
- 额外压力脚本（已执行后删除）中的 15 个随机实例：种子 20–29（3/2/2）、
  101–103（3/3/3）、201–202（4/3/3），全部匹配且复演通过。

此外 `replay()` 不信任求解器自报值：它对每个场景枚举“无丢失 + 每个可达占用槽位各
一次丢失”的全部实现轨迹，用 `cost.time_round` 独立重算每条路径耗时，并核对叶标签。
演示实例上复演最大耗时与求解器最优值相等（180s = 100s 首轮 + 80s 后续最坏轮）。

## 6. 本地合成验证范围（均有断言，非仅手工运行）

`pipeorch/synthetic.py` 提供四个可复现合成实例，测试覆盖：

1. **正常可辨的最大包络** `demo_instance()`（6 配置、4 条件、4 镜像、2 禁止模式）：
   五个场景的成败向量为手工核对值
   `normal=000000, f_gcc_on=100100, f_win=000110, f_clang_off=000011,
   f_linux_clang=001001`，两两不同；最优最坏耗时 **180s**，根批次
   `(c0,c4)`；复演 23 条轨迹（18 条含一次丢失）全部标签正确、耗时一致。
   最优树展示了题面要求的全部机制：首轮联合定批；`c0` 的 FAIL 单独锁定
   `f_gcc_on`（即使同组 `c4` 结果丢失）；丢失分支用后续轮自适应区分；
   `(c5,c5)`、`(c2,c2)` 等同配置双槽冗余保证单丢不影响判定；丢失后同槽重跑
   `c0` 命中 hot start（10s 而非 100s）。
2. **不可辨与禁止组合** `indistinguishable_instance()`：条件 `f_lto` 的合取
   `{os:linux, cc:gcc, opt:lto}` 正是禁止模式 `fb-linux-gcc-lto`，且无允许配置
   含 `opt=lto`，故其在允许配置上的向量与 normal 完全相同。库报告
   `inseparable_groups=(('normal','f_lto'),)`、可观测性报告标注
   `matched_config_ids=()` 与 `blocked_by_forbidden=('fb-linux-gcc-lto',)`；
   class 模式给出最坏 110s 的可验证树；scenario 模式如实返回不可行。
3. **三轮深度与丢失交错** `three_round_instance()`（4 配置/4 条件，cold=10/hot=1）：
   最优值 12s，复演轨迹深度分布含 1/2/3 轮，丢失位置覆盖 round 索引 0/1/2；
   每条丢失轨迹都用 `Orchestrator + SyntheticRunner` 按相同丢失计划真实执行一遍，
   批次序列、观测序列、总耗时、叶标签与静态复演**逐一相等**。
4. **边界**：零条件（仅 normal，根即叶、耗时 0）；单槽×3 轮对 4 个唯一场景预算
   不足（求解器 `feasible=False, tree=None`，`replay` 返回结构化失败而非崩溃，
   `Orchestrator` 抛出清晰 `RuntimeError`）；超过 6/4/3/2 包络的输入被
   `InstanceValidationError` 拒绝（`strict_bounds=False` 可放宽）；允许配置命中
   禁止模式被构造期拦截；坏标签会被复演器检出（篡改叶诊断的测试）；线程并发用例
   用两个 0.15s sleep 的 Runner 证明双槽真实重叠（墙钟 <0.28s，串行需 ≥0.30s）。

测试文件与用例数（`python3 -m unittest discover -s tests -v` 实测）：

| 测试模块 | 覆盖内容 |
|---|---|
| `tests/test_model_matrix.py` | 合取匹配、3 字面量上限、画像约束、ID 去重、包络校验、禁止冲突、矩阵手工向量、等价类、禁止导致的不可观测 |
| `tests/test_cost.py` | cold/hot 判定与数值、并行 max、跨轮同槽亲和、空槽保留画像、批次长度/枚举/去重模式/未知配置 |
| `tests/test_optimality_oracle.py` | 独立 oracle 最优值交叉验证（手写例 + 固定种子随机 + 3 轮）、重复调度开关的包含关系 |
| `tests/test_verify_runtime.py` | 全轨迹复演、不可辨类标签、篡改检出、丢失后无第二丢失边、批次联合固定结构、运行时与复演逐条一致、hot 恢复路径、真实线程重叠、缺边报错 |
| `tests/test_boundaries.py` | 最大包络性能/确定性/手算 180s、深度 3 与三轮丢失交错、零条件、欠预算不可行、公开 API、JSON 序列化 |

## 7. 如实记录的限制与取舍

- 题面没有给出具体实例数据（开关域、时间数值），因此仓库内的数值结论全部来自
  `pipeorch/synthetic.py` 的**本地合成数据**；接入真实数据时用同一套 API 构造
  `Instance` 即可，求解/复演逻辑与数据来源无关。
- 求解器面向题面包络做了穷举式 DP；`strict_bounds=False` 放宽上限后，状态数随
  配置数/轮数组合增长，未做更高级的剪枝或近似（题面规模下实测很快）。
- 时间模型只计入镜像冷热启动 + 可选的每配置固定 `build_time`，并以“一轮内两槽
  并行取 max”计算轮耗时；未建模排队、重试、网络传输等其他耗时。真实 Runner 的
  实际墙钟由执行环境决定，库的最优性是针对该规划时间模型的最坏耗时最优。
- “两份结果丢失”按题面规则不在假设范围内：任何根-叶路径最多注入一次 `LOST`。
- 库不包含、也不会生成任何针对真实系统的利用/攻击载荷；所有“故障”都是合成矩阵中
  的防御性诊断对象，禁止组合与输入校验属于题面要求的防御性判断。
