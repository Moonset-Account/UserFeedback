# 交织排程库（interleave_scheduler）

回传设备把若干纠错码字的符号交织后依次发出，译码端按码字修复给定数量的
擦除。本库实现题面要求的**交织排程**：输入各码字符号数、最晚到齐时隙、
各时隙可用线路、线路上的连续擦除窗口以及“一次可同时发生”的窗口组，
在**符号总数 ≤ 14** 的范围内求满足全部窗口组仍可恢复的**最短日程**，
并列时**按码字编号字典序打破并列**，并打印逐码字的最坏擦除数与对应窗口
（重合窗口对同一符号只计一次）。

- 运行环境：Python 3.11（实测 3.11.6），**仅使用标准库**，无需安装依赖。
- 验证命令：`python3 -m unittest discover -s tests -v`（当前 34 个测试全部通过）。

---

## 1. 模型与语义约定

题面没有给出机器可读的字段签名，本库按如下确定性约定实现（与测试和
CLI 的 JSON schema 一致）：

1. **时隙坐标**：时隙为整数标签（0-based 或 1-based 均可），所有
   `deadline`、`availability` 的键、窗口 `start/end` 都使用同一套坐标。
   窗口区间为**闭区间** `[start, end]`；也可用 `start` + `length`
   （`end = start + length - 1`）。
2. **资源与并发**：资源是 `(时隙, 线路)` 对。每个资源至多承载一个符号；
   某时隙 `availability[slot]` 列出的每条线路都是独立资源，因此同一时隙
   的两条线路可以并发发送两个符号（题面“两个线路同拍可并发”）。
3. **码字内顺序**：每个码字的符号编号为 `0..n_i-1`，在日程的发送总序
   （按 `(时隙, 线路规范序)` 升序）中严格按编号出现。同一时隙两条线路
   并发时，线路按线路名字典序给出规范先后；并发事件本身无可观测先后，
   该序仅用于确定性地落实顺序约束与二级并列。
4. **截止时隙**：码字 `i` 的每个符号都必须放在 `slot <= deadline_i`
   的资源上（含端点）。
5. **擦除窗口与窗口组**：窗口 `w=(line,start,end)` 擦除落在其区间内、
   且线路相同的发送。窗口组是“一次同时发生”的窗口集合；调度必须对
   **每一个组**都满足：每个码字被擦除的不同符号数 ≤ `max_erasures_i`
   （译码端可修复的给定擦除数）。
6. **重合去重**：一个符号只发送一次；在某个窗口组内，即使两段（或多段）
   重合窗口同时覆盖它，也只计**一个**丢失符号。评估以“码字内符号下标
   集合”去重，而不是把各窗口命中次数相加。
7. **目标与并列**：
   - 第一目标：最短日程 = 最小的 `last_slot`（日程中最大的被占用时隙
     标签；等价于在同一坐标下最小化完成时刻）。结果同时给出 `first_slot`、
     `span = last_slot - first_slot + 1`、`used_slots`。
   - 第一并列规则（题面指定）：`last_slot` 相同时，取**码字编号序列
     （交织序列）字典序最小**的日程（编号按整数升序）。
   - 第二级确定性规则：码字序列也相同时，取 `(时隙, 线路)` 序列字典序
     最小的放置。该级不改变题面要求的码字编号并列结果。
8. **规模上限**：`Σ symbols <= 14`。超过 14 时 `Problem` 校验抛出
   `ProblemError`（搜索本身是精确指数搜索，上限是题面规定的适用范围）。

### 求解算法（精确，非启发式）

- 按“含可用线路的时隙”升序逐档迭代加深：第 `M` 档只使用 `slot <= M`
  的资源；第一个存在可行日程的 `M` 即最优 `last_slot`。
- 每档先用 `horizon_is_feasible` 做**记忆化布尔 DFS**（状态为
  `(各码字已放符号数, 上一资源下标, 各码字×各组擦除计数)`，带资源余量
  与逐码字截止资源数必要裁剪），整档不可行则直接跳过，避免对整档全
  不可行的交织序列做阶乘级枚举。
- 可行档上用 `iter_lex_words` 按码字编号升序**字典序枚举全部交织序列**
  （多重集排列，天然保持码字内顺序），对每个序列用 `assign_word` 在
  排序资源上做严格递增分配 DFS（资源升序回溯，首个完整解即该序列下
  字典序最小放置）；第一个成功的序列即最终答案。
- 放置时按窗口组增量计数并做容量剪枝；报告阶段再用独立的
  `evaluate_problem` 完整复核一遍。

对“网格资源分配 + 码字内顺序”模型该搜索是完备的：任何合法放置都可按
`(slot, line)` 规范序排序成严格递增资源序列，排序后每个码字的符号下标
仍按原顺序出现。

---

## 2. 快速开始（命令行）

准备一个 JSON 题目文件（完整示例见 [`examples/sample_problem.json`](examples/sample_problem.json)）：

```json
{
  "codewords": [
    {"id": 1, "symbols": 3, "deadline": 4, "max_erasures": 1},
    {"id": 2, "symbols": 2, "deadline": 4, "max_erasures": 1}
  ],
  "availability": {
    "0": ["A"], "1": ["A", "B"], "2": ["A", "B"],
    "3": ["A", "B"], "4": ["A"]
  },
  "windows": [
    {"id": "w1", "line": "A", "start": 1, "end": 2},
    {"id": "w2", "line": "B", "start": 2, "end": 3},
    {"id": "w3", "line": "A", "start": 2, "end": 3}
  ],
  "groups": [
    {"id": "g_overlap", "windows": ["w1", "w3"]},
    {"id": "g_lines", "windows": ["w1", "w2"]}
  ]
}
```

打印中文报告（日程明细 + 逐码字最坏擦除与对应窗口）：

```bash
python3 -m interleave_scheduler examples/sample_problem.json
```

输出要点（本仓库实测）：最优 `last_slot = 3`，交织序列
`[1, 1, 1, 2, 2]`；码字 1、2 的最坏擦除均为 1，报告分别列出达到最坏值
的窗口组与覆盖窗口（如码字 2 在 `g_lines` 下被 `w2@线路B[时隙2..3]`
擦除符号 `#0`）。

输出结构化 JSON（供其他程序集成）：

```bash
python3 -m interleave_scheduler examples/sample_problem.json --json
```

也支持从标准输入读取：

```bash
cat problem.json | python3 -m interleave_scheduler - --json
```

退出码：`0` 找到可恢复日程；`2` 题目合法但无可行日程（文本报告会打印
“未找到……”）；`1` 输入文件/JSON/字段错误（错误信息写到 stderr）。

---

## 3. 公开 API

包 `interleave_scheduler` 的主要公开对象/函数（见
[`interleave_scheduler/__init__.py`](interleave_scheduler/__init__.py)）：

| API | 说明 |
| --- | --- |
| `Codeword(id, symbols, deadline, max_erasures)` | 码字参数（编号、符号数、截止时隙、可修复擦除数）。 |
| `ErasureWindow(line, start, end, id=None)` | 线路上的闭区间连续擦除窗口；`.covers(slot, line)`。 |
| `WindowGroup(id, windows=(id, ...))` | 一次可同时发生的窗口组（成员为窗口 id）。 |
| `Problem(codewords, availability, windows=(), groups=())` | 完整题目；构造时自动校验，非法输入抛 `ProblemError`。 |
| `Placement(codeword_id, symbol_index, slot, line)` | 一个符号的放置。 |
| `Schedule(placements)` | 日程；`.word`（交织码字序列）、`.last_slot`、`.first_slot`、`.span`、`.used_slots`、`.placements_of(cid)`。 |
| `GroupHit` / `CodewordReport` / `Report` | 逐组擦除明细与逐码字最坏报告；`Report.all_recoverable`。 |
| `SolveResult` | `feasible`、`schedule`、`report`、`horizon_slots_tried`、`states_explored`；`require_schedule()`。 |
| `solve_problem(problem) -> SolveResult` | **主入口**：返回最优结果；无可行日程时 `feasible=False`。 |
| `solve_problem_strict(problem)` | 同上，无可行日程时抛 `NoFeasibleSchedule`。 |
| `evaluate_problem(problem, schedule) -> Report` | 独立评估任意日程在全部窗口组下的逐码字最坏擦除。 |
| `erasure_counts_for_group(problem, schedule, group_index)` | 单组下 `{码字id: 去重后擦除数}`。 |
| `render_report(result)` / `format_report(result)` / `print_report(result)` | 中文文本报告。 |
| `problem_from_dict(data)` / `load_problem(path)` / `result_to_dict(result)` | JSON 字典/文件读写与结果序列化。 |
| `iter_lex_words(ids, counts)` / `assign_word(problem, word, resources)` / `horizon_is_feasible(...)` / `build_resources(problem, horizon=None)` / `schedule_tie_key(schedule)` | 搜索工具函数，便于复用与独立对照。 |
| `MAX_TOTAL_SYMBOLS = 14` | 题面规模上限常量。 |
| `SchedulerError` / `ProblemError` / `NoFeasibleSchedule` | 异常类型（`ProblemError` 同时是 `ValueError`）。 |

### 库调用示例

```python
from interleave_scheduler import (
    Codeword, ErasureWindow, WindowGroup, Problem, solve_problem, render_report,
)

problem = Problem(
    codewords=(
        Codeword(id=1, symbols=3, deadline=4, max_erasures=1),
        Codeword(id=2, symbols=2, deadline=4, max_erasures=1),
    ),
    availability={0: ("A",), 1: ("A", "B"), 2: ("A", "B"),
                  3: ("A", "B"), 4: ("A",)},
    windows=(
        ErasureWindow(line="A", start=1, end=2, id="w1"),
        ErasureWindow(line="B", start=2, end=3, id="w2"),
    ),
    groups=(WindowGroup(id="g", windows=("w1", "w2")),),
)

result = solve_problem(problem)
assert result.feasible
print(render_report(result))

for rep in result.report.codeword_reports:
    print(rep.codeword_id, rep.worst_erasures,
          [h.group_id for h in rep.worst_hits])
```

### JSON 字段别名

加载器对常见命名做了兼容：码字 id 可用 `id/codeword_id/index/number`；
符号数可用 `symbols/symbol_count/n/length/size`；截止时隙可用
`deadline/latest_slot/latest_arrival/due/max_slot`；修复容量可用
`max_erasures/erasure_limit/erasures/capacity/correctable/repair_capacity/t`；
可用性可用 `availability/lines_per_slot/slot_lines/available_lines`
（键为时隙字符串，值为线路列表；也接受 `[{"slot":0,"lines":["A"]}]`）；
窗口端点可用 `start/from/begin/start_slot` 与 `end/stop/end_slot/to`
或 `length/len/duration`；组可用 `groups/window_groups/scenarios`，
组成员可为窗口 id 字符串、裸列表，或内联窗口对象。省略 `groups` 时，
每个窗口自动构成一个单窗口场景组。

---

## 4. 运行测试与验证范围

```bash
python3 -m unittest discover -s tests -v
```

本机（macOS / Python 3.11.6）实测：**34 个测试全部 OK，约 0.7 秒**。

| 测试文件 | 覆盖内容 |
| --- | --- |
| `tests/test_evaluate.py` | 重合窗口对同一符号只计一次（部分重合、完全重复、跨线路）；多组取最坏并只列出达到最坏的组与全部覆盖窗口。 |
| `tests/test_solve.py` | 正常紧凑调度；两线路同拍并发；单线路串行；紧截止时隙；截止含端点；输入码字顺序不影响并列；窗口绕路（cap=0 走干净线路）；全部窗口组都必须满足；重合去重使临界容量可行；样例同构双组场景；不可行判定与 `solve_problem_strict` 异常；N=14 双线路/单码字单线路边界；N=15 被拒；重复编号、悬空组引用、非法窗口区间校验。 |
| `tests/test_optimality_property.py` | **独立暴力交叉验证**：固定种子生成 24 个随机小题（总符号 2–6，随机时隙/线路/窗口/组/截止/容量），用独立的“全部交织序列 × 全部资源递增组合”枚举器求全局最优并列键，与 `solve_problem` 的结果逐一比较 `feasible` 与完整 `(last_slot, word, 资源序列)` 键；另含一个手工并列用例。 |
| `tests/test_io_cli.py` | JSON 全 schema 与别名、裸组/默认单窗口组、数字线路 id；CLI 文本报告关键行（含示例的窗口明细）、`--json`、同拍并发、不可行退出码 2、坏输入退出码 1、stdin 输入、示例文件加载。 |
| `tests/test_stress.py` | 缩放的对抗形状回归（8 个单符号码字被整线窗口封锁，要求快速且解析最优）与 10 符号混合窗口场景的结构/最短性旁证（均带 3 秒耗时上限）。 |

### 额外的 N=14 对抗探针（手工执行，非默认套件）

`scripts/stress_probe.py` 包含两个超出默认套件耗时预算的 N=14 极端形状，
已在本机实际运行（证据为本次执行输出）：

```bash
python3 scripts/stress_probe.py
```

- 形状 1（14 个单符号码字、A 线时隙 0–13 全程擦除、`max_erasures=0`）：
  逐档可行性证明在 M=6..12 上分别耗时约
  `0.000 / 0.011 / 0.122 / 0.492 / 1.060 / 1.803 / 2.684`s（状态数
  99→114675），M=13 立即可行；`solve_problem` 总耗时约 **6.3s**，
  返回 `last_slot=13`、交织序列 `(1..14)`、全部走 B 线、逐码字最坏
  擦除 0——与解析最优一致。
- 形状 2（7 码字 ×2 符号、9 时隙双线路、两组交错窗口、容量 1）：
  理论下界 M=6（14 资源恰好用满）且可行；字典序最优交织落在约
  **4314** 个词之后，`solve_problem` 总耗时约 **13.1s**，返回
  `last_slot=6` 及具体放置（探针打印了完整 placements，可逐符号复核
  每组擦除均 ≤1）。

这说明精确搜索在题面上限规模、紧约束极端形状下仍是秒级~十几秒的离线
计算；常规与题面要求的边界/交错场景（默认测试套件）均为毫秒级。库不
联网、不安装任何依赖、不读取工作区外凭据。

---

## 5. 目录结构

```
workspace/
├── interleave_scheduler/      # 库包
│   ├── __init__.py            # 公开 API 导出
│   ├── model.py              # 数据模型与校验
│   ├── evaluate.py            # 窗口组擦除评估与去重、最坏报告
│   ├── solve.py              # 资源构建、字典序交织枚举、assign_word、
│   │                          #   记忆化可行性闸门、solve_problem
│   ├── report.py             # 中文报告渲染/打印
│   ├── io.py                 # JSON 加载（别名/默认组）与结果序列化
│   ├── cli.py                # 命令行入口
│   └── __main__.py           # python -m interleave_scheduler
├── tests/                     # unittest 套件（test_*.py，34 个测试）
├── examples/sample_problem.json
├── scripts/stress_probe.py    # N=14 对抗形状手工探针
└── README.md
```

## 6. 设计说明与限制

- 最优性依据是对题面模型的**精确穷举/记忆化搜索**，并经独立暴力枚举在
  24 个随机小题上逐键核对；大尺寸对抗用例另以解析下界/逐组复核佐证。
- 搜索复杂度随符号数与资源数指数增长，因此题面把适用规模限定为总符号
  ≤14（库在校验层强制）。若未来需要更大规模，可在 `solve.py` 上替换为
  CP-SAT/动态规划后端，`Problem/Schedule/Report` 数据结构与报告层无需改动。
- 线路在同一时隙内的规范序使用线路名字典序；若上游对同拍两线路有明确
  先后语义，可在 `build_resources` 的排序键中接入该顺序。
- 本库只实现题面规定的防御性调度与擦除评估，不包含任何攻击/利用逻辑。
