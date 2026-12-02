# 隐私准入模块（privacy_admission）

对分段匿名接驳行程做发布前的重新识别风险复核。每换一班车就换一个临时代号，
模块根据本期草稿、已公开旧批次、车站步行时间窗和每个换乘口的确切人数，
判断首段和末段会不会在某个“完整解释”中被重新连成同一个人，并在给定匿名
人数下限下决定本期是否准许发布。

## 建模概述

一次**完整解释**要求：每个确实换乘的人前后各接一次，同时每个换乘口的
配对数与给定确切人数完全一致。模块把它建模为带下界的整数单商品流：

- 每个行程段拆成登车侧 `L(a)` 与下车侧 `R(a)`，恒等弧 `L(a)→R(a)` 为
  `[1,1]`，保证每段恰好承载一人；
- 旅程起点 `S→L(a)`（仅首段/中途进站）、终点 `R(a)→T`（仅末段/中途出站）
  均为 `[1,1]`，中途进出站由输入角色单列；
- 每个换乘口拆成 `G1(g)`、`G2(g)`，中间单弧 `G1→G2` 为 `[h,h]`
  （`h` = 该口确切人数），任何该口换乘流都必须穿过；
- 步行时间窗内的可行换乘给出 `R(a)→G1(g)`（按 `(a,g)` 共享，容量 1）
  与 `G2(g)→L(b)`（按 `(g,b)` 共享，容量 1）；
- 已公开旧批次配对通过把对应换乘弧下界置 1 强制保留。

节点守恒保证一段至多接出/接入一次。流只在段度与口人数层面成立，口内
“哪个换出段配哪个换入段”再用时间窗二部图的完美匹配（Kuhn 增广路）落实；
若某口不存在这样的匹配（例如局部选了一条会让别人无车可接的路），该流
不构成完整解释，判为不可行。

对指定首段，模块先用残量图强连通分量（SCC）找出可能入流的换乘弧，在
时间序 DAG 上枚举该首段出发的所有路径，再对每条路径加下界强制、重新求
可行流并复算口内匹配，取通过复测者作为可达末段，并为每个候选返回一份
可核对的全员配对见证。

## 公开 API

```python
from privacy_admission import (
    AdmissionProblem,   # 输入：行程段、换乘口、旧批次、匿名下限
    Leg, Gate, KnownPairing,
    FIRST, LAST, MIDDLE, MID_ENTRY, MID_EXIT,  # 行程段角色
    evaluate_admission,            # 主入口，返回 AdmissionReport
    find_connected_last_legs,      # 仅查指定首段的可达末段与见证
    transfer_is_feasible,          # 单条换乘是否满足同站+步行时间窗
)
from privacy_admission.verifier import verify_explanation, assert_valid
```

### 数据类型

- `Leg(leg_id, role, board_station, board_time, alight_station, alight_time)`
  - `role` 取 `FIRST` / `LAST` / `MIDDLE` / `MID_ENTRY` / `MID_EXIT`；
  - 首段、中途进站给出登车站点/时间；末段、中途出站给出下车站点/时间；
    中段四者都给。
- `Gate(gate_id, station, min_walk, max_walk, headcount)`
  - `headcount` 是该口的确切换乘人数。
- `KnownPairing(outgoing_leg, gate_id, incoming_leg)`：旧批次已公开配对。
- `AdmissionProblem(legs, gates, known_pairings=(), anonymity_threshold=1,
  path_cap=2000)`。

### 返回类型

- `evaluate_admission` 返回 `AdmissionReport`：
  - `feasible`：是否存在至少一个完整解释；
  - `releasable`：可行且每个首段的匿名集都不小于阈值，且路径枚举未触顶；
  - `min_anonymity`：所有首段匿名集大小的最小值；
  - `reports`：每个首段一份 `FirstLegReport`，其 `candidates` 是
    `末段 id -> CandidateWitness`，见证含完整 `Explanation`
    （`pairings` 全员配对与 `journeys` 完整旅程链）；
  - `base_explanation`：一个基准完整解释。
- `find_connected_last_legs(problem, first_leg_id)` 返回单个
  `FirstLegReport`。
- `verify_explanation(problem, explanation)` 独立于求解器，仅依据输入与
  配对列表复核，返回问题描述字符串列表，空列表代表完全合法。

## 运行方法

仅依赖 Python 3.11 标准库，无需安装任何依赖。

```bash
python3 -m unittest discover -s tests -v
```

## 验证范围

`tests/` 下全部为本地合成数据，共 20 个用例：

- `test_basic.py`
  - 2×2 全匿名场景：每个首段可达全部末段，阈值 2 下准许发布；
  - 步行时间窗上/下界闭区间、异站阻断；
  - `find_connected_last_legs` 公开 API；
  - **题面关键示例**：局部两条去路、其中一条会让另一个人无车可接——
    首段 A 在口内可接 B 或 C，但 D 唯一能接的是 B；A 选 B 会让 D 无车
    可接，因此 A 的可达末段只有 C；直接强制 A→B 被判定不可行。
- `test_boundaries.py`
  - 中途进站/出站交错链、无首段时的发布结论；
  - 零人口、人数超过可行换乘数、每个见证的口人数精确吻合；
  - 旧批次配对强制保留、冲突旧批次被校验拒绝；
  - 三口多段链、同站并行不同时间窗口；
  - 匿名阈值阻止唯一再识别、阈值满足时放行；
  - 重复 id、负人数等输入校验。
- `test_randomized.py`
  - 固定种子的 150 个随机实例，可行/不可行两类都实际出现；
  - 每份见证均由独立 `verify_explanation` 复核，口人数精确吻合，
    见证旅程链首尾与候选末段一致。

开发期另用暴力枚举（排列所有口内配对）作为独立预言机，对 300 个随机
单口实例核对主算法给出的可达末段集合，结果零偏差；该临时脚本验证后已
删除，结论以仓库内单元测试的实际断言为准。
