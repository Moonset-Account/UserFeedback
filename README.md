# release_gate —— 资料放行前的纯内存可见性判定

资料从隔离室放行前，访客终端只能显示**合同允许的进度**。本包在纯内存中对
一个合成状态机执行发布前验收：给定两种“受限初始分类”（终端可能所处的初始
状态集合）、一条已经批准的查询测试序列、可并发的内部事件，以及各终态允许
公开的结果，比较两种分类在**同一条测试序列**上的可见返回。

仅依赖 Python 3.11 标准库，无第三方依赖、无网络、无文件 I/O（除测试加载外）。

## 判定语义

1. **查询（query）**：访客终端驱动，标签取自批准集合；一次查询后可以有
   多个后继，全部展开。
2. **内部事件（internal event）**：终端不可见的并发事件。在第一次查询
   之前、每两次查询之间、最后一次查询之后，对所有可触发内部事件取闭包，
   覆盖每一种可能的交错顺序；内部事件不产生可见返回。事件按“可能发生”
   处理，因此闭包始终包含原状态。
3. **公开结果**：只有 `terminal_results` 中声明的终态公开一个可哈希值；
   其余状态返回单例哨兵 `HIDDEN`（序列化为 `null`）。
4. **整串返回沿同一条合法路径出现**：模拟以 `(当前状态, 已返回元组)` 为
   单位追踪每条具体路径。即使两条路径汇合到同一状态，只要历史返回不同，
   仍保留为不同的可行返回串；死路（当前状态对查询无后继）直接终止，不会
   编造返回。
5. **比对**：逐次查询比较两侧“该步可能的可见值集合”，报告**最早出现不
   一致的测试步骤**（1 起编号）及两侧公开进度；同时给出两侧按同一条合法
   路径出现的完整返回串集合是否一致。

规模限制按题面：状态不超过 20 个（`MAX_STATES`），查询不超过 12 次
（`MAX_QUERIES`），超限抛出 `GateValidationError`。

## 目录结构

```
release_gate/
  __init__.py        # 公开 API 汇总
  state_machine.py   # StateMachine、Classification、HIDDEN
  engine.py          # internal_closure、simulate、StepView、ProgressRecord
  compare.py         # compare_classifications、InconsistencyReport
  errors.py          # GateValidationError、GateSimError
tests/
  _machines.py       # 本地合成状态机构造器（测试夹具）
  test_acceptance.py # 验收主场景（含“第二次查询才出现差异”）
  test_semantics.py  # 非确定后继、死路、内部事件交错/环、路径历史
  test_boundaries.py # 20 状态/12 查询边界与输入校验
scripts/
  demo.py            # 端到端演示
  run_tests.py       # python3 -I 下可用的测试运行器
```

## 公开 API

| 名称 | 说明 |
| --- | --- |
| `StateMachine(states, initial_states, query_labels, internal_events, transitions, terminal_results)` | 不可变合成状态机；`transitions` 键为 `(源状态, 标签)`，值为非空后继元组 |
| `Classification(name, initial_belief)` | 一种受限初始分类；`initial_belief` 必须是机器初始状态的非空子集（在 `simulate` 时校验） |
| `HIDDEN` | 非终态的不可见哨兵，单例、布尔假、可哈希 |
| `simulate(machine, classification, query_sequence) -> ProgressRecord` | 执行一条批准序列，返回逐步可见值、可行整串返回、可能状态 |
| `internal_closure(machine, belief) -> frozenset[str]` | 内部事件交错闭包（含环终止性） |
| `compare_classifications(machine, left, right, query_sequence) -> InconsistencyReport` | 两种分类同序列比对 |
| `InconsistencyReport.first_divergent_step` / `query` / `left_visible_values` / `right_visible_values` | 最早不一致步骤与两侧公开进度；一致时为 `None` |
| `InconsistencyReport.consistent` | 整串可见返回是否完全一致 |
| `InconsistencyReport.to_dict()` / `format_text()` | JSON 友好字典（`HIDDEN`→`null`）/ 中文文本报告 |
| `ProgressRecord.steps`（`StepView`：`step, query, visible_values, feasible_returns, possible_states`）、`feasible_full_returns`、`possible_final_states` | 公开进度记录 |
| `GateValidationError` / `GateSimError` | 非法输入 / 序列含未批准查询标签 |

### 最小示例

```python
from release_gate import StateMachine, Classification, compare_classifications

machine = StateMachine(
    states={"s0", "s1", "u0", "u1", "tA", "tB"},
    initial_states={"s0", "s1"},
    query_labels={"q1", "q2"},
    internal_events=set(),
    transitions={
        ("s0", "q1"): ("u0",), ("s1", "q1"): ("u1",),
        ("u0", "q2"): ("tA",), ("u1", "q2"): ("tB",),
    },
    terminal_results={"tA": "A-ok", "tB": "B-ok"},
)
report = compare_classifications(
    machine,
    Classification("restricted", {"s0"}),
    Classification("wider", {"s0", "s1"}),
    ("q1", "q2"),
)
assert report.first_divergent_step == 2          # 第 1 次查询两侧都只有 HIDDEN
assert report.left_visible_values == {"A-ok"}
assert report.right_visible_values == {"A-ok", "B-ok"}
```

## 运行方法

标准测试命令（工作区根目录）：

```bash
python3 -m unittest discover -s tests -v
```

隔离模式（`-I` 不把当前目录加入 `sys.path`，使用显式运行器）：

```bash
python3 -I scripts/run_tests.py
```

端到端演示：

```bash
python3 -I scripts/demo.py
```

## 验证范围与实测结果

全部数据均为本地合成，未联网、未读取凭据、未安装依赖。最近一次实测：

```
$ python3 -m unittest discover -s tests
Ran 28 tests in 0.002s
OK

$ python3 -I scripts/run_tests.py
Ran 28 tests in 0.002s
OK
```

28 个用例覆盖：

- **题面主场景**：两种分类在第 1 次查询后可见集合相同（均为 `HIDDEN`），
  最早不一致精确落在**连续第二次查询**；逐步可见值、可行整串返回、可能
  状态均有断言；另含三查询版本，差异被推迟到第 3 次查询。
- **多后继/非确定性**：一次查询两个后继时全部展开，可行整串返回为
  `(HIDDEN, "A")` 与 `(HIDDEN, "B")`。
- **整串必须沿同一条合法路径**：两条路径汇合到同一状态但历史不同，
  `feasible_full_returns` 保留两个不同返回串，而 `possible_final_states`
  只有一个状态。
- **死路**：终态对后续查询无后继时，该步可见集合与可行返回为空，不编造值。
- **并发内部事件交错**：两个内部事件 + 一个环，闭包正确覆盖全部交错且
  环上终止；内部事件在查询前/查询间展开且不增加返回长度。
- **边界**：恰好 20 状态、12 次查询被接受；21 状态、第 13 次查询被拒；
  空查询序列返回空历史 `frozenset({()})`。
- **输入校验**：空状态集、未知初始状态、查询/内部标签重名、未知迁移源/
  目标/标签、空后继元组、未知终态、不可哈希公开结果、未批准查询标签、
  空分类名/空信念/越界信念，均按预期抛错；状态机与记录为冻结不可变。
- **报告**：`to_dict()` 可被 `json.dumps` 序列化，`format_text()` 含
  “最早不一致出现在第 2 次查询”等中文进度记录（已由 `scripts/demo.py`
  实跑核对）。
