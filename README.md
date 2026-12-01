# forensic_ts — 电子证物时间戳“同一次复制”检验库

一个**纯 Python 标准库**（Python 3.11.6）实现的取证约束求解库：在只留下若干文件
在三张介质上的创建/修改时间戳（含缺失项）时，检验“这些文件是否都能由同一次复制
会话产生”，并返回：

1. **可共同解释整批观测的工具**（以及通道介质对）；
2. **会话起止范围**（会话开始 `min s_f` 与结束 `max e_f` 的精确整数秒可行区间）；
3. **一个整数秒见证**（一组满足全部约束的具体整数赋值：各介质固定时钟偏移、
   每个文件独立的传输起止时刻、各字段真实时间锚点）；
4. 当“每个文件单独都能解释、合起来无解”时，给出**不可同时成立的最小观测集合**，
   并**精确区分**矛盾来自“分辨率舍入/时钟偏移对齐”还是“真实时间倒序”，附带
   强制倒序的最小秒数证据。

## 运行方法

```bash
# 运行全部测试（任务指定命令）
python3 -m unittest discover -s tests -v

# 运行内置本地合成演示（文本报告；冲突场景退出码为 2）
python3 -m forensic_ts demo

# JSON 输出（单场景为对象，多场景为数组）
python3 -m forensic_ts demo --json
python3 -m forensic_ts demo --scenario reversal-order-conflict --json
```

无需安装任何依赖、不联网、不读取工作区外的材料。

## 快速开始

```python
from forensic_ts import (
    Batch, MediumProfile, Observation, RoundingSpec, RoundingMode,
    Field, Interval, CopyTool, RuleKind, solve_batch, diagnose,
)

media = [
    MediumProfile("M1-SRC",
                  RoundingSpec(RoundingMode.FLOOR, 1),    # 创建：1 秒取整
                  RoundingSpec(RoundingMode.FLOOR, 2),    # 修改：2 秒桶（FAT 风格）
                  Interval(-2, 2)),                        # 当地时钟偏移区间（秒，含端点）
    MediumProfile("M2-DST",
                  RoundingSpec(RoundingMode.FLOOR, 1),
                  RoundingSpec(RoundingMode.FLOOR, 2),
                  Interval(-5, 5)),
]
files = ["a.pdf", "b.jpg"]                       # 移交清单顺序 = 完成顺序
obs = [
    # 源介质：保留字段的原始修改时间（偶数网格，与 2 秒 floor 兼容）
    Observation("a.pdf", "M1-SRC", Field.MODIFIED, 1700000000),
    Observation("b.jpg", "M1-SRC", Field.MODIFIED, 1700001000),
    # 目标介质修改字段由 cp-p 保留源值；真值偏移 +3 后经 2 秒 floor 落桶
    Observation("a.pdf", "M2-DST", Field.MODIFIED, 1700000002),
    Observation("b.jpg", "M2-DST", Field.MODIFIED, 1700001002),
    # 目标介质创建字段取传输开始时刻（1 秒 floor），含 +3 偏移
    Observation("a.pdf", "M2-DST", Field.CREATED,  1700000103),
    Observation("b.jpg", "M2-DST", Field.CREATED,  1700000123),
    # 显式缺失字段：该条目录项的创建时刻没有读到值（不产生约束）
    Observation("a.pdf", "M1-SRC", Field.CREATED, None),
]
tool = CopyTool("cp-p-demo",
                RuleKind.TRANSFER_START,   # 创建字段：取传输开始时刻
                RuleKind.PRESERVE)         # 修改字段：保留源字段时间

batch = Batch(media=media, files=files, observations=obs,
              tools=[tool], channel=("M1-SRC", "M2-DST"))

result = solve_batch(batch)
print(result.consistent, result.feasible_tool_ids())
if result.consistent:
    for expl in result.explanations:
        print(expl.tool_id, expl.session_start, expl.session_end)
        print(expl.witness.to_dict())     # 整数秒见证
        assert expl.verified              # 库内独立复核已通过
else:
    report = diagnose(batch, batch.channel, tool.id)
    print(report.render())                 # 最小冲突观测 + rounding/reversal 分类
```

上面这段示例可直接运行；其合成真值对应偏移 `d(M1)=0、d(M2)=+3`，求解器返回的
见证未必等于真值（整数秒域内存在多个等价赋值），但每个返回见证都通过
`verify_explanation` 对全部观测的独立重放。

也可以用 `Batch.from_listings(media, files, [DirectoryListing(...)])` 从目录观测
构造输入；某介质上完全没有某个文件的条目，直接表现为“没有对应 `Observation` 行”。

## 公开 API

### 输入模型（`forensic_ts.model` / 顶层导出）

| 名称 | 说明 |
| --- | --- |
| `RoundingSpec(mode, granularity=1)` | 单字段取整规则；`mode` 为 `RoundingMode.EXACT/FLOOR/CEIL/ROUND`（`ROUND` 为半数向上）。`granularity` 为正整数秒。 |
| `Interval(lo, hi)` | 含端点的整数秒区间；`.contains(v)`、`.intersect(other)`。 |
| `MediumProfile(id, created, modified, offset)` | 一张介质：创建/修改各自的 `RoundingSpec` 与固定时钟偏移区间（约定 `offset = 本地时钟 − 参考时间`）。 |
| `Observation(file, medium, field, value)` | 一条目录观测；`value=None` 表示该字段缺失；`field` 可取 `Field.CREATED/"created"`、`Field.MODIFIED/"modified"`。重复 `(file, medium, field)` 会在 `Batch` 构造时报错。 |
| `CopyTool(id, created, modified, description="")` | 复制工具对两个字段的保留规则，取值 `RuleKind.PRESERVE / TRANSFER_START / TRANSFER_END`。 |
| `BUILTIN_TOOLS` | 内置策略目录：`cp-default`（created=start, modified=end）、`cp-p` 与 `rsync-a`（created=start, modified=preserve，规则等价）、`robocopy-dat`（两字段均 preserve）、`archive-extract`（created=end, modified=preserve）。`Batch.tools=None` 时枚举整个目录。 |
| `Batch(...)` | 完整批次：`media`、`files`（移交清单顺序）、`observations`、`tools`、`channel=(源, 目标)`（`None` 则枚举所有有序介质对）、`extra_links`（第三介质锚点）、`require_completion_order`（默认 True，加 `e_i ≤ e_{i+1}`）、`strict_completion_order`（改为 `e_i+1 ≤ e_{i+1}`）、`sequential_channel`（再加 `e_i ≤ s_{i+1}`）、`horizon` 与 `horizon_margin=86400`。 |

### 求解与诊断（`forensic_ts.api` / 顶层导出）

- `solve_batch(batch, *, diagnose_infeasible=True, check_files=True, verify_witnesses=True) -> BatchResult`
  枚举全部 `(channel, tool)` 候选；对每个可行候选计算紧区间、会话范围与整数见证，
  并用独立的 `verify_explanation` 复核每条观测。整批无解时为每个不可行候选生成
  `ConflictReport`；同时给出每个文件的单独可解释性 `FileReport`。
- `diagnose(batch, channel=None, tool=None) -> ConflictReport | None`：诊断指定
  候选；可行返回 `None`。
- `check_file(batch, file_id, *, channel=None, tool=None) -> FileReport`：
  单文件检验（去掉跨文件清单顺序，偏移可按文件独立选取），用于验证“各文件单独有解释”。
- `evaluate_candidate(batch, channel, tool, *, obs_list=None, files=None)`：
  低层单候选求值，返回 `(Explanation | None, InfeasibleCandidate | None)`；
  核心抽取与自定义子集复用同一编译路径。
- `verify_explanation(batch, explanation) -> list[str]`：用见证**独立重放**全部
  观测（取整 + 偏移 + 工具锚点 + 顺序约束），返回违例字符串列表，空列表即全部成立。

### 返回结构

- `BatchResult`：`.consistent`、`.explanations: list[Explanation]`、
  `.diagnoses: list[ConflictReport]`、`.file_reports`、`.best`、
  `.feasible_tool_ids()`、`.to_dict()`（JSON 可序列化）、`.summary()`（中文文本）。
- `Explanation`：`.channel`、`.tool_id`/`.tool`、
  `.session_start: Interval`（`B=min s_f` 的精确可行范围）、
  `.session_end: Interval`（`X=max e_f`）、`.outer_range`、
  `.witness: Witness`、`.variable_bounds`、`.verified`、`.to_dict()`。
- `Witness`：`.offsets{medium: d}`、`.starts{file: s}`、`.ends{file: e}`、
  `.anchor_values{变量名: 真值}`，全部为 Python `int`。
- `ConflictReport`：`.kind`（`"reversal"` / `"rounding"` / `"mixed"`）、
  `.core: list[Observation]`（极小不可同时成立观测集）、`.core_ids`、
  `.findings: list[ConflictFinding]`（含 `kind`、中文 `message`、
  `constraint_id`、`forced_gap_seconds`、结构化 `evidence`）、
  `.relaxation`、`.render()`、`.to_dict()`。

## 求解原理（精确而非启发式）

1. **取整逆窗口**：对策略 `R` 与观测值 `o`，求出所有能产生 `o` 的整数真实读数
   区间 `W(R,o)=[L,U]`。例如 `FLOOR@2` 观测 `100 → [100,101]`（桶上界含）；
   `CEIL@10` 观测 `100 → [91,100]`；`ROUND@4` 观测 `0 → [-2,1]`。观测值不在
   网格上时窗口为空，直接判为取整类冲突。
2. **消除固定介质偏移**：同一介质的全部观测共享 `d∈[p,q]`。对观测 `i,j`
   （锚点变量 `a_i,a_j`，窗口 `[L_i,U_i]`），公共偏移存在当且仅当
   `L_i-a_i ≤ U_j-a_j`（对所有 `i,j`）以及 `L_j-q ≤ a_j ≤ U_j-p`。
   这些全部是整数**差分约束** `x-y ≤ c`，构成 Simple Temporal Problem。
3. **结构约束**：每文件 `s_f ≤ e_f`；清单顺序 `e_i ≤ e_{i+1}`（或严格
   `e_i+1 ≤ e_{i+1}`）；可选串行通道 `e_i ≤ s_{i+1}`。工具保留规则把目标介质
   字段锚点接到源字段变量 `x|f|field`、`s|f` 或 `e|f`（保留即与源字段同一变量，
   从而把三张介质的约束连到同一网络）。
4. **精确判定与范围**：Floyd–Warshall 全源最短路；负环即无解（整数域与实数域
   判定一致，权重均为整数）。无负环时 `[-D[i][Z], D[Z][i]]` 是每个变量的紧
   整数界；会话起止 `min s_f / max e_f` 的可行端点通过在网络上追加一元约束并
   二分查询得到。见证取紧下界势 `x_i=-D[i][Z]`（满足全部边、固定零节点为 0），
   再由窗口交集反解每个介质的具体整数偏移；最后由 `verify_explanation` 独立重放。
5. **有限见证域 `horizon`**：未被任何观测直接锚定的变量（例如仅保留 mtime 的
   工具下的 `e_f`）在纯证据网络中可能无上界。编译器默认用“全部观测窗口与偏移
   区间导出的包络 ± `horizon_margin`（默认 86400 秒）”作为全局整数域；也可在
   `Batch.horizon` 显式指定。该域只限定见证取值范围，不放松任何证据约束；
   `variable_bounds` 与 JSON 中可看到界是否来自该域。

## 冲突分类：分辨率舍入 vs 真实时间倒序

对不可行候选，先做**删除法极小核提取**（逐条移除观测并重新精确求解，得到
inclusion-minimal 的冲突观测集；测试中逐条移除核内观测均恢复可行）。然后在
核网络上做闭包分析：

- 若**证据网络自身**（仅取整窗口/偏移消元/工具等同连接，不含顺序边）含负环，
  分类为 `rounding`：矛盾是量化桶、固定偏移区间或保留等同关系在整数秒域内无法
  同时满足（报告给出负环边与各观测的取整策略/偏移区间）。
- 若证据网络可行，而某条结构顺序边 `Y→X`（权 `c`，编码 `X-Y≤c`）与证据网络中
  `X→Y` 的最短路 `D[X][Y]` 构成负环 `D[X][Y]+c<0`，则分类为 `reversal`，并给出
  `forced_gap_seconds = -(D[X][Y]+c)`：这是**已经计入全部舍入余量与偏移区间后
  仍被强制的最小倒序秒数**。例如 2 秒 floor 桶下 `e0∈[R+102,R+103]`、
  `e1∈[R+100,R+101]`，清单要求 `e0≤e1`，报告强制差距恰为 1 秒——不是取整
  假象；而两个文件落入同一桶（观测值相同）时网络仍可行，库不会误报倒序。
- 两类同时存在为 `mixed`。

## 三张介质的建模约定

题面场景给出三张介质与各自的取整/偏移。一次会话固定一个有序通道对
`(source, destination)`：源介质的两个字段锚定源文件原始时间 `x|f|field`；
目标介质的字段按所选工具规则锚定 `x`（保留）、`s_f`（传输开始）或 `e_f`
（传输结束）。第三张（及任何额外）介质通过 `Batch.extra_links` 声明锚点；
缺省按“源字段时间的独立观测/镜像”处理（例如对源盘的取证镜像目录），其自身的
取整与偏移同样进入共享偏移消元。若第三介质在你的案情中扮演别的角色（如另一跳
落盘），可显式传 `extra_links={mid: {Field.MODIFIED: Anchor.TRANSFER_END, ...}}`；
底层 `compile_model` 对锚点图是通用的。

## 本地合成验证范围（均为实际执行与断言）

测试位于 `tests/`，全部使用库内 `forensic_ts.synthetic` 生成的**本地确定性合成
数据**（固定基准秒 `1_700_000_000`，由已知真值经同一取整/偏移管线生成），
不访问网络或真实证据。运行 `python3 -m unittest discover -s tests -v` 的实测
结果：**73 个测试方法全部通过（OK，约 1.4–1.6 秒；其中随机性质测试以 `subTest`
覆盖 60 个固定种子的随机三介质批次）**。

| 测试模块 | 覆盖内容 |
| --- | --- |
| `tests/test_rounding.py` | 四种取整在正/负时间、网格边界、半数向上、非法粒度；逆窗口与正向取整对窗口内每个整数互逆；非网格观测无窗口。 |
| `tests/test_stp.py` | 差分约束可行性、负环检测、紧界、上下界见证满足所有边、额外一元查询、删边可行性。 |
| `tests/test_model.py` | 三介质批次构造、重复介质/文件/观测/工具校验、通道校验、区间相交、`DirectoryListing.from_listings` 与缺失条目。 |
| `tests/test_solver_consistent.py` | 三介质四文件缺项正常场景：生成真值自身可被 `verify_explanation` 复核；`cp-p`/`rsync-a` 等可行工具返回且每个见证独立复核通过；偏移在区间内、时间为整数；会话范围覆盖真值；缺失行语义；JSON 序列化；通道枚举（`channel=None` 枚举有序对）；交错精确场景见证与真值逐秒一致。 |
| `tests/test_boundaries.py` | floor 桶上界含桶内边缘秒仍可复现、桶内同值吸收表面倒置、超桶间隙的真实倒序；偏移区间 ±端点包含与越界报错；`value=None` 不产生约束；离网格观测判为 rounding；严格顺序下相等被拒（gap=1）；可行候选 `diagnose` 返回 `None`。 |
| `tests/test_conflicts.py` | 倒序冲突：联合无解、分类 `reversal`、核恰为两条决定性观测、核极小性（逐条移除恢复可行）、两个文件单独 `check_file` 均可解释且见证复核通过、`solve_batch` 携带诊断与逐文件结论；舍入/偏移冲突：分类 `rounding`、证据网络自身负环、核极小、逐文件可解释；串行交错冲突：`channel_interleaving_reversal` 且 gap=10、核为决定性 `f1/f2` 观测；无串行约束时同数据一致。 |
| `tests/test_property_random.py` | 60 个固定种子的随机三介质批次（随机取整模式/粒度、含真值的偏移区间、随机工具字段规则、随机缺失）：生成真值与求解器返回见证都必须通过独立 `verify_explanation`；并验证同种子生成确定。开发中该测试曾捕获测试生成器自身破坏清单顺序的问题（库的独立复核正确报错），修正生成器后全绿。 |
| `tests/test_api_cli.py` | 顶层公开名完整性；内置目录规则；五个合成场景全部经公开 API 跑通且结论/诊断自洽；CLI 文本退出码（一致 0 / 冲突 2 / 未知场景 1）与 `--json`（单对象/多数组）可解析；README 存在并记录命令与 API。 |

五个可复现场景（`python3 -m forensic_ts demo`）：

- `consistent-three-media`：三介质四文件、缺字段/缺条目，真值 `cp-p`；求解返回
  规则等价的 `cp-p`、`rsync-a` 以及在抽象规则下同样可满足的 `archive-extract`
  （时间戳只能区分“字段规则对”，规则完全相同的工具不可由时间戳区分——这是
  信息论上的预期，库返回**全部**可行工具而非强行指定）。
- `reversal-order-conflict`：单文件均可解释，清单完成顺序被强制倒序 ≥1 秒。
- `rounding-offset-conflict`：两文件各自可选择偏移 `d∈[0,9]` 与 `d∈[20,29]`，
  会话固定同一偏移后无解（rounding/时钟对齐类极小核）。
- `interleaved-consistent`：三段传输区间交错重叠但完成顺序递增，精确还原真值。
- `interleaved-sequential-conflict`：同一数据在串行通道约束下产生 10 秒交错倒序。

## 局限与使用注意

- 库实现的是**题面规定的防御性时间戳一致性判断**，不包含、也不生成任何攻击或
  规避载荷；所有“取证”结论仅针对输入数据与显式建模假设。
- 时间域为整数秒；若真实文件系统给出亚秒时间，应先按介质实际分辨率量化为整数
  秒观测并在 `RoundingSpec` 中声明取整方式。
- 工具规则是题面抽象的“两字段锚点映射”；真实工具还可能受文件系统出生时间支持、
  时区、夏令时、元数据拷贝选项等影响，接入真实案例时应扩展规则而非假定目录一致。
- 默认 `horizon` 是证据包络外扩 1 天的见证域；若案情有明确调查时间窗，请显式传入
  `Batch(horizon=Interval(...))`。会话范围的上界在变量无证据上界时会落到该域
  边界，JSON/报告中可结合 `variable_bounds` 识别。
- 本仓库仅用本地合成数据验证；未对任何真实电子证据或外部服务执行读取/联网操作。
