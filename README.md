# 取证相机对焦马达步数 · 原图顺序复核模块（`focus_review`）

本模块实现题面要求的**原图顺序复核**：输入带时序的正/反步进记录、少量照片由标尺得到的焦面区间、每张照片可能落入的快门记录、以及间隙宽度候选值与起始镜头位置范围；整卷照片**共用一个间隙宽度**，在所有合法解释中枚举每张照片可能来自的快门；归属唯一时附上可复算的镜头位置轨迹。

- 语言：Python 3.11.6（仅标准库，无第三方依赖、无网络访问）
- 运行测试：`python3 -m unittest discover -s tests -v`
- 合成数据验证：`python3 scripts/validate_synthetic.py`

---

## 1. 机械模型：跨反转持续的间隙相位

相机保存的是对焦马达的整数步数。镜头换向后，最初若干步只消除机械间隙（backlash），镜头不动。模块用一个**跨方向变化持续保留**的间隙相位 `g ∈ [0, w]` 描述齿轮/丝杠间隙（`w` 为整卷共用的候选宽度，整数步）：

- `g == 0`：处于向后驱动齿侧接触；
- `g == w`：处于向前驱动齿侧接触；
- `0 < g < w`：丝杠停在间隙内部，前一次反转只消除了部分间隙。

对每个有符号脉冲 `s ∈ {+1, -1}`（`x` 为镜头整数位置，`m` 为累计马达步数）：

| 脉冲 | 条件 | 镜头 | 相位更新 | 阶段标记 |
|---|---|---|---|---|
| `+1` 前进 | `g == w` | `x += 1` | `g = w` | `forward_drive` |
| `+1` 前进 | `g < w` | 不变 | `g = min(w, g+1)` | `forward_takeup` |
| `-1` 后退 | `g == 0` | `x -= 1` | `g = 0` | `backward_drive` |
| `-1` 后退 | `g > 0` | 不变 | `g = max(0, g-1)` | `backward_takeup` |

不变量：`x - x0 = m - (g - g0)`。

**题面关键边界（连续两次短距离反转都没走完间隙）**：取 `w=5, x0=100, g0=0`，记录 `F+3` 后接 `B-4`：

```
脉冲后 (m, x, g):
起点        ( 0,100,0)
F+3 依次 -> ( 1,100,1) ( 2,100,2) ( 3,100,3)   # 只部分打开间隙
B-4 前3步-> ( 2,100,2) ( 1,100,1) ( 0,100,0)   # 先把已打开的 3 步局部间隙合回
B-4 第4步 -> (-1, 99,0)                         # 第 4 步才真正驱动镜头
```

若按“每次反转都重新扣满 `w` 步死行程”的朴素模型，`B-4 < w=5` 会被整段判为空程、镜头停在 100，从而误归属。本模块的相位状态在反转间不重置，正确得到 99（该算例有单测与验证脚本双重断言，并在测试内保留了朴素模型的对照结果）。

## 2. 全局求解语义（不逐帧选校准值）

一次**合法解释**由以下全局变量共同确定：

1. 共用宽度 `w ∈ gap_candidates`（去重、非负整数）；
2. 卷首间隙相位 `g0 ∈ [0, w]`（输入未固定 `initial_gap` 时枚举全部机械可能相位；已知上电接触状态时可固定）；
3. 起始镜头位置 `x0 ∈ [start_low, start_high]`（闭区间整数）；
4. 照片→快门匹配：每张照片只能选 `candidate_shutters` 内的快门；默认**一个快门只能对应一张照片**（一次快门动作产生一张原图），可选 `cover_all_shutters` 要求用尽全部快门、`enforce_input_order` 要求分配后的快门时序与照片输入顺序一致。

对每个 `(w, g0)`，先以 `x0=0` 重放轨迹得到每个快门时刻的相对位移 `y_S`。对带标尺区间 `[lo, hi]` 的照片 `p`，边 `p→S` 对 `x0` 的可行区间为

```
[ max(start_low, lo - y_S), min(start_high, hi - y_S) ]
```

随后用带回溯的 DFS 枚举全部匹配，维护各锚点联合的 `x0` 区间交集（剪枝空区间）与快门互斥。每个完整叶子是一个合法形状 `(w, g0, assignment, [x0_low, x0_high])`；模块对**全部**叶子聚合每张照片被分配到的快门集合 `possible_shutters`（按快门时间排序）。

- `len(possible_shutters) == 1` → `unique=True`，在该 `PhotoAttribution.trajectory` 上附上**规范见证解释**的完整 `LensTrajectory`（含每个脉冲的 `seq/time/event_index/direction/motor_position/lens_position/gap_phase/phase` 与各快门状态），并给出 `width/start_position/initial_gap`，可用 `recompute_lens_trajectory(...)` 逐点复算（测试断言完全相等）。
- 仍有多个可能快门 → `trajectory=None`，并在 `elimination_reasons` 中给出每个候选被排除的类别（标尺/起始范围排除，或全局匹配/联合区间冲突）。
- 无任何合法解释时 `result.feasible=False`，`diagnostics` 给出原因（无候选、锚点全部被物理约束排除、匹配争用等），CLI 以退出码 2 表示。

时序合并：步记录与快门记录按 `(time, order, kind_rank, index)` 排序，同 `(time, order)` 时步节点（kind=0）先于快门节点（kind=1）；需要相反顺序时给快门设更小的 `order`。

## 3. 目录结构

```
workspace/
├── focus_review/
│   ├── __init__.py        # 公开 API 汇总
│   ├── model.py           # StepRecord / ShutterRecord / PhotoRecord / ReviewInput
│   │                      # ReviewResult / PhotoAttribution / LensTrajectory 等
│   ├── backlash.py        # 持续间隙积分器 + 时间线重放 + recompute_lens_trajectory
│   ├── solver.py          # 全局枚举、匹配、聚合、顺序复核、time_window_candidates
│   ├── scenarios.py       # 本地合成卷（主场景 / 双短反转判定卷 / 弱约束歧义卷）
│   ├── cli.py             # `python3 -m focus_review review <json>`
│   └── __main__.py
├── tests/
│   ├── test_backlash.py   # 间隙力学、边界、交错时序、复算一致性（8 个用例）
│   ├── test_solver.py     # 端到端归属、全局宽度、边界、歧义、校验（19 个用例）
│   └── test_cli.py        # CLI 子进程与 JSON 报告（3 个用例）
├── scripts/
│   └── validate_synthetic.py  # 35 项合成数据断言 + 生成 examples/sample_roll.json
├── examples/
│   └── sample_roll.json      # 由合成主场景导出的 CLI 输入样例
└── README.md
```

## 4. 公开 API

```python
from focus_review import (
    ReviewInput, StepRecord, ShutterRecord, PhotoRecord,
    review, recompute_lens_trajectory, time_window_candidates,
)

inp = ReviewInput(
    steps=[
        StepRecord(time=1.0, direction=+1, steps=3),   # 一条同向运行记录
        StepRecord(time=2.0, direction=-1, steps=4),
    ],
    shutters=[
        ShutterRecord(shutter_id="S_A", time=1.5),
        ShutterRecord(shutter_id="S_B", time=2.5),
    ],
    photos=[
        PhotoRecord("P_A", candidate_shutters=("S_A", "S_B"),
                    scale_interval=(100, 100)),          # 标尺焦面区间（整数步坐标，闭区间）
        PhotoRecord("P_B", candidate_shutters=("S_A", "S_B"),
                    scale_interval=(99, 99)),
    ],
    gap_candidates=(3, 4, 5),          # 整卷共用的宽度候选
    start_position_range=(95, 105),    # 起始镜头位置闭区间
    initial_gap=None,                  # None => 枚举 g0 in [0, w]；也可固定整数
    unique_shutter_per_photo=True,     # 默认一快门一照片
    cover_all_shutters=False,
    enforce_input_order=False,
)

result = review(inp)
result.feasible                # True
result.feasible_widths         # (5,)  —— 本判定卷固定 g0 时；枚举相位时为 (3,4,5)
result.solution_shape_count    # 合法 (w,g0,匹配) 形状数
result.interpretation_count    # 计入每个整数 x0 后的解释总数
result.possible_map            # {"P_A": ("S_A",), "P_B": ("S_B",)}（按快门时序排序）
result.order_review            # 规范见证的时间顺序、输入顺序是否一致、逆序对
result.canonical_trajectory    # 规范见证 LensTrajectory（含全部脉冲点与快门状态）

attr = result.attribution("P_A")
attr.unique                    # True
attr.possible_shutters         # ("S_A",)
attr.trajectory                # LensTrajectory：width/start_position/initial_gap/points/shutter_states
attr.elimination_reasons       # 被排除候选 -> 原因

# 用附着轨迹自带参数独立复算，必须逐点相等：
traj = attr.trajectory
again = recompute_lens_trajectory(
    inp.steps, traj.width, traj.start_position, traj.initial_gap, inp.shutters
)
assert again == traj
assert traj.shutter_position("S_B") == 99
```

结果对象均为不可变 dataclass，`result.to_dict()` / `attr.trajectory.to_dict()` 可直接 `json.dumps`。输入也支持 `ReviewInput.from_dict(mapping)`，对应 JSON 字段与上述构造参数同名（`scale_interval` 为 `[low, high]` 或 `null`）。

上游若只有照片时间戳与快门时间戳、需要生成候选表，可用：

```python
from focus_review import time_window_candidates
cands = time_window_candidates(photo_time=2.1, shutters=shutters, window=0.15)
```

### 命令行

```bash
# 人类可读摘要（可行退出码 0；无合法解释退出码 2）
python3 -m focus_review review examples/sample_roll.json --summary

# 完整 JSON 报告到标准输出，或写入文件
python3 -m focus_review review examples/sample_roll.json
python3 -m focus_review review roll.json --output report.json
```

## 5. 运行方法

```bash
# 1) 题面要求的测试命令（工作区根目录，Python 3.11.6）
python3 -m unittest discover -s tests -v

# 2) 本地合成数据验证（含手算轨迹对照，退出码非 0 表示有断言失败）
python3 scripts/validate_synthetic.py

# 3) 生成/刷新 examples/sample_roll.json
python3 scripts/validate_synthetic.py --write-example examples/sample_roll.json

# 4) 用 CLI 复核样例卷
python3 -m focus_review review examples/sample_roll.json --summary
```

测试文件开头会把仓库根目录加入 `sys.path`，因此从其他目录调用 `unittest` 也能导入包；CLI 子进程测试以仓库根为 `cwd`。

## 6. 验证范围与实测证据

以下结果均为本会话在本机（Darwin，Python 3.11.6，`/usr/local/bin/python3`）**实际执行**所得；全部数据为仓内本地合成数据，未读取任何凭据、未联网、未安装依赖。

### 6.1 单元/集成测试：`python3 -m unittest discover -s tests -v`

```
Ran 30 tests in ~0.37s
OK
```

30 个用例全部通过，覆盖：

- **间隙力学边界**：`w=0` 直接 1:1；整反转恰好消耗 `w` 个死步（`w=4` 的 F×5/B×5 手算全轨迹）；题面核心的 `F+3 → B-4, w=5` 双短反转部分间隙复用（断言完整 `(m,x,g)` 序列且与朴素重置模型对照）；三次短运行后间隙才走完；每点满足不变量 `x = x0 + m - g + g0`；阶段标记 `takeup/drive`；轨迹复算相等且可 JSON 序列化。
- **时序交错**：快门落在步记录之前/之后、同一时间戳的默认先后与 `order=-1` 覆盖。
- **端到端复核**：双短反转判定卷固定解释下唯一归属 `P_A→S_A(100)`、`P_B→S_B(99)` 且轨迹可复算；相位/宽度枚举下 6 个合法形状而归属仍唯一；7 照片主卷全局仅 `w=5` 可行、4 个合法形状、真值位置全部命中；`P1/P2/P7` 唯一并附轨迹，`P3/P4∈{S3,S4}`、`P5/P6∈{S5,S6}` 如实歧义且无轨迹；顺序复核恢复 `S1..S7/P1..P7` 无逆序；报告 JSON 可序列化且 `possible_shutters` 为 id 字符串。
- **全局共享 vs 逐帧校准**：断言单锚点 `P1→S1` 局部可容宽度为 `{3,4,5,6}`，而整卷联合约束收窄为 `{5}`。
- **边界与异常**：起始范围端点与标尺区间闭区间（`[5,5]`、`[5,6]` 产生 2 个 x0 解释、规范见证取下界 5）；矛盾锚点→不可行且诊断点名；两照片争用同一快门→匹配不可行；空候选；未知快门 id、重复快门 id、非法方向/步数/时间、`low>high`、负宽度、`initial_gap` 越界均抛 `ReviewError`；`from_dict` 往返一致。
- **选项与 CLI**：`enforce_input_order=True` 将 16 形状剪到 8 并强制 `Q1→A/Q2→B`；弱约束卷 16 形状/336 个具体起点解释、两照片均双可能；CLI 摘要、JSON 输出文件、不可行输入退出码 2 的子进程测试。

### 6.2 合成验证脚本：`python3 scripts/validate_synthetic.py`

```
SUMMARY: 35 passed, 0 failed
```

35 项断言全部 `[PASS]`，关键实测输出摘录：

```
[PASS] double short reversals reuse partial gap (F+3, B-4, w=5) -- final (m,x,g)=(-1, 99, 0) expected (-1,99,0)
[PASS] naive reset-per-reversal model is demonstrably wrong here -- naive x=100 vs persistent-gap x=99
[PASS] all candidate widths (3,4,5,6) joint constraints leave only w=5 -- (5,)
[PASS] four legal shapes (truth + independent S3/S4 and S5/S6 swaps) -- shapes=4
[PASS] P1 uniquely attributed to S1 with trajectory -- ('S1',)
[PASS] P3 honestly ambiguous among ('S3', 'S4') and has no trajectory -- ('S3', 'S4')
[PASS] a single anchor alone admits several widths (per-frame calibration unsafe) -- P1/S1 local widths=[3, 4, 5, 6] vs joint widths=[5]
[PASS] enumeration counts 16 shapes / 336 concrete start interpretations -- shapes=16 interp=336
```

CLI 对 `examples/sample_roll.json` 的摘要输出与上述结论一致（`feasible gap widths: [5]`，时间线 `S1..S7` 对应镜头位置 `100,99,100,100,96,96,98`）。

### 6.3 未覆盖 / 如实说明

- 题面未给出真实数据的具体字段格式与标尺→步数换算系数；本模块以**整数电机步等价坐标**为统一位置坐标，标尺物理区间（毫米等）需由调用方按已知标定换算为 `(low, high)` 后传入；`ReviewInput.from_dict` 只定义了本仓 JSON  schema。
- 初始间隙相位 `g0` 是题面未显式给出的卷级潜变量；默认枚举 `0..w` 是“所有合法解释”的保守读法，若现场已知卷首啮合侧，传 `initial_gap` 即可收窄（固定相位对不含该相位的更窄候选宽度自动跳过，若超过最大候选宽度则构造报错）。
- 求解器为精确穷举，面向题面“少量照片”的规模；`witness_limit` 仅限制结果中留存的见证解条数，**不影响** `possible_shutters` 的全量聚合与计数。
- 本仓只实现题面规定的防御性复核与状态重建逻辑，不含任何采集、入侵、攻击或规避载荷；所有验证数据均为脚本内本地合成。
