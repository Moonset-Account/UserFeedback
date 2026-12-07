# external_plan — 外排序归并树执行计划库

给定 **最多 10 个初始有序段** 的逐键计数（`{key: count}`）、**扇入上限**
`fan_in` 与 **临时盘峰值** `temp_peak_bytes`，库在所有合法归并树与具体执行
顺序中，求出**总读写字节最少且逐步临时空间不超峰值**的计划，并返回逐步临时
空间与最终逐键数量，附带独立回算/审计器。

纯 Python 3.11 标准库实现，无第三方依赖、不联网、不接触真实数据；所有验证
均使用本地合成数据。

## 1. 题面建模与计费约定

### 1.1 段与编码

每个初始段是一个按 key 有序的段，输入以逐键计数描述。默认编码器
`VarintRLECodec` 把一个 RLE 段编码为若干条按 key 升序排列的记录：

```
record = encode_key(key) + uvarint(count)
encode_key(int) = 0x00 + uvarint(zigzag(key))
encode_key(str) = 0x01 + uvarint(utf8_byte_len) + utf8_bytes
count           = unsigned LEB128
```

段的字节数就是 `len(encode_rle(counts))`，即**编码后的实际字节**；测试中
`{1:1}` 精确编码为 `00 02 01`（3 字节）。也可传入自定义 codec
（只需实现 `encoded_size(counts)` / `encode(counts)`）。

初始段大小默认取其计数的 RLE 编码长度；若有实测盘上字节数，可用
`InitialRun(..., size_bytes=...)` 显式覆盖（读取代价按覆盖值，合并产物仍按
codec 实际编码计）。所有初始段必须使用同一种可比较 key 类型（int 或 str）。

### 1.2 合并、相交与代价恒等式

一次合并把若干输入段的逐键计数**相加**（相等 key 合并为一个游程，count
相加），产物大小 `size(S) = codec.encoded_size(合并计数)`。因此不同输入的
key 相交程度会真实改变下一层段的字节数：相交越多，不同 key 记录越少
（count 的 varint 可能略增，但记录头/key 只保留一份）。

设初始段大小为 `a_i`，全集产物大小 `S_all = size(full)`。任意归并树的总
读写字节满足恒等式：

```
total_bytes = Σ a_i + S_all + 2 · Σ_{非根内部节点 v} size(leaf_set(v))
```

原因：每个初始段恰好被读一次（`Σ a_i`）；每个非根中间段被写一次、又被父
合并读一次（系数 2）；根合并的产物是最终输出，只写一次（`S_all`）。该恒
等式也是搜索目标的依据。

### 1.3 磁盘峰值（按题面保守规则）

- 初始时全部初始段都在临时盘上：`initial_temp = Σ a_i`，必须 ≤ 峰值。
- 中间合并 `v`：**产物完成前输入仍占盘，产物完成时已占满**。设该步开始前
  所有存活段总字节为 `L`，产物大小为 `out`，则该步临时盘峰值为
  `L + out`（包含被合并的输入与其他等待中的兄弟段）；完成后删除输入、发布
  产物，`after = L − read + out`。
- 最后一级**边归并边输出、不写临时段**：根合并的产物不进临时盘，其临时峰
  值只有 `L`（根的输入仍占盘直到合并结束）。最终输出字节仍计入总写。
- 计划的 `peak_temp_bytes = max(initial_temp, 各步峰值)`。

因此执行顺序会影响峰值：两个独立的兄弟合并谁先做，决定了先释放哪些输入、
哪个大产物先堆积。库把“选树”和“排顺序”放在同一个状态图里联合搜索。

### 1.4 搜索算法

状态是当前盘上段的一个**划分** `(mask_1, …, mask_m)`（每个 block 是若干
初始段合并出的存活段，mask 为叶子位集，规范排序）。初始状态是单例划分，
目标是 `(full,)`。

一条转移选取当前 `k` 个 block（`2 ≤ k ≤ fan_in`）合并为 `union`：

- 读字节 `read = Σ size(block)`，写字节 `write = size(union)`；
- 按 1.3 做峰值可行性过滤；
- 搜索权重用恒等式中的可变部分：非最终转移记 `2·write`，最终转移记 `0`。

在划分图上运行 **Dijkstra**（权重非负），目标状态首次出堆即得到全局最优
（同一划分只保留最小累计代价，后续转移只依赖划分本身，Markov 性保证剪枝
无损），再沿前驱链重建逐步顺序、段 id 与归并树。n ≤ 10 时划分总数
`B_10 = 115975`，转移规模可控；宽扇入（`fan_in ≥ n`）且初始占用不超限时，
起点可直接走单级最终合并，约百次转移即返回。

若不存在满足扇入与峰值的计划，抛 `InfeasiblePlanError`（带诊断），或用
`on_infeasible="none"` 返回 `None`。

## 2. 公开 API

```python
from external_plan import (
    InitialRun, plan_merges, recompute_plan,
    VarintRLECodec, InfeasiblePlanError,
)

runs = [
    InitialRun(counts={1: 12, 2: 3, 7: 1}, run_id="r0"),
    {"id": "r1", "counts": {2: 9, 3: 4, 7: 2}},   # 也接受 dict
    # ... 最多 10 个
]

plan = plan_merges(
    runs,
    fan_in=4,                       # 每次合并的最大输入数，>=2
    temp_peak_bytes=4096,           # None 表示不限
    codec=VarintRLECodec(),         # 可选自定义 codec
    on_infeasible="raise",          # 或 "none" -> 返回 None
)

plan.total_bytes          # 最优计划总读写字节
plan.total_read_bytes     # 总读
plan.total_write_bytes    # 总写（含最终输出）
plan.peak_temp_bytes      # 逐步临时空间峰值
plan.initial_temp_bytes   # 初始段占用
plan.final_counts         # dict[key, 总计数]，即最终逐键数量
plan.steps                # tuple[MergeStep]，按实际执行顺序
plan.tree                 # TreeNode 归并树（含 mask/size/children）
plan.to_dict()            # 可 JSON 序列化的完整计划

for s in plan.steps:
    s.seq, s.kind            # "intermediate" | "final"
    s.input_ids, s.output_id
    s.fan_in_used
    s.read_bytes, s.write_bytes
    s.live_before_bytes      # 该步开始前盘上存活总量
    s.temp_peak_bytes        # 该步临时盘峰值
    s.space_after_bytes      # 该步完成后盘上总量

report = recompute_plan(plan)   # 独立重放：重建计数/字节/峰值/总额
assert report.ok, report.errors
```

`recompute_plan` 独立于搜索过程重放每一步：校验输入段存活、合并计数、codec
实际字节、峰值公式、`after` 恒等式、扇入、总额与最终计数，并返回
`AuditReport(ok, errors, checks)`。篡改任意记录都会被检出（见测试）。

命令行：

```bash
python3 -m external_plan.cli plan examples/spec_intersection.json \
    --out examples/plan_example_output.json
```

JSON spec 的整数样 key 会自动转成 int；输出含逐步表格与 `audit=OK`。

合成演示（正常规模 / 相交反例 / 峰值边界，全部离线）：

```bash
python3 examples/synthetic_demo.py
```

## 3. 运行测试

```bash
python3 -m unittest discover -s tests -v
```

实测环境 Python 3.11.6（macOS），**53 个测试全部通过**，整套约 8 秒
（含 n=10 二进制全链与暴力交叉验证）。测试文件：

| 文件 | 覆盖范围 |
|---|---|
| `tests/test_codec.py` | LEB128 已知字节、zigzag、int/str/unicode key、排序、往返、非法输入 |
| `tests/test_accounting_boundaries.py` | 两手算字节场景、重叠压缩、n=1、>10 段、非法扇入/峰值、混型 key、size 覆盖、扇入层级、自定义 codec、JSON 往返 |
| `tests/test_disk_peak_interleaving.py` | n=3 精确峰值 9/15/14 边界；四运行双分支交错顺序由峰值 120 强制；119 不可行；相交陷阱的第一步选择 |
| `tests/test_intersection_greedy.py` | 冻结的合成反例：大小优先贪心 234 B，全局最优 198 B（省 36 B），最优第一步不是最短两段 `{r3,r0}` 而是高相交的 `{r0,r1}` |
| `tests/test_optimality_bruteforce.py` | 独立暴力枚举 n≤5 的**所有归并树 × 所有拓扑执行顺序**，与规划器成本/可行性逐项对比；含随机 n=4/5、紧峰值与 `CountingCodec` |
| `tests/test_recompute_stress_cli.py` | 24 组随机合成计划（n≤8）的审计、确定性、代价恒等式、计数完备；n=10 三档规模；审计篡改检出；CLI 子进程端到端 |

`tests/_support.py` 提供测试专用 `CountingCodec`（字节数 = 10 × 不同 key 数，
使交错峰值可手算）、合成数据构造器与独立暴力参考实现。

## 4. 验证证据（实际执行摘录）

- `python3 -m unittest discover -s tests -v` → `Ran 53 tests in ~8s` / `OK`。
- 手算边界：三个 `{key:1}` 单记录段各 3 B、两两合并产物 6 B、全集 9 B：
  F=3、P=9 时单级最终合并 `total=18, peak=9`；F=2、P=15 时两级
  `total=30, 各步峰值 [15, 9]`；P=14 与 F=2 判定不可行，与暴力枚举一致。
- 交错案例（`CountingCodec`）：两对高重叠运行 AB(20/20→20)、CD(30/30→30)，
  P=120 时规划器选择先合 AB，逐步峰值 `[120, 110, 50]`，总额 250；P=119
  所有首步均超限 → 不可行；P=None 时最优成本仍为 250 且审计通过。
- 相交反例（真实 RLE codec，4 段）：贪心大小优先 = 234 B，规划器 = 198 B；
  最优步骤峰值 `[90, 75, 42]`，审计 `OK`，最终 13 个 key 的计数等于四段
  直接求和；该案例同时被 n≤5 暴力枚举确认为全局最优。
- n=10：F=10、P=初始占用时返回单级计划且 `total = T0 + S_all`（约 0.1 s）；
  F=2 返回恰好 9 步的二叉链并通过审计；F=3、`P = T0+250 = 879 B` 的紧峰值
  配置返回 5 步计划，实测峰值 806 B ≤ 879 B、审计通过（随机性质测试另覆盖
  确实无解时抛 `InfeasiblePlanError` / 返回 `None` 的分支）。
- CLI 对 `examples/spec_intersection.json` 输出
  `total_bytes=93 peak=57 audit=OK`，并写出 `examples/plan_example_output.json`。

## 5. 范围与限制

- 输入规模按题面限定 `1 ≤ n ≤ 10`；搜索是精确最优而非启发式。
- 执行模型为**顺序步骤**（一次一个合并）；未建模多合并并行、I/O 调度延迟、
  页缓存与设备带宽——目标函数只计读写字节与临时盘峰值。
- 磁盘峰值采用题面指定的保守共存规则（输出完成前输入不释放、产物按完整
  字节计）；若实际系统按读取进度提前释放输入，可在 codec/计费层之外另行
  建模，但本库与审计器一致采用该保守口径。
- 默认 codec 为确定性 varint RLE；key 仅支持同质 int/str。需要固定宽度
  key、带表头/校验等编码时，实现 `SegmentCodec` 协议即可替换。
- 仅使用 Python 标准库；未安装任何依赖，未访问网络或真实账户/设备。
