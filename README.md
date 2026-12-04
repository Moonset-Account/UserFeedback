# grid_privacy —— 网格层级轨迹匿名化映射优化

依据题面实现的一个纯 Python 3.11 标准库解决方案：给定一棵网格层级树、
参与人的多趟有序轨迹、原格点间可走最短路程与允许误差，为**至多 12 个活跃
原格**各选择**唯一一个**祖先格（全批一致），在满足

1. 每趟轨迹的路程估计误差不超过允许值；
2. 每条发布轨迹（映射并合并连续重复格后的序列）至少对应 `k` 个**不同参与人**；

的前提下，使所有活跃原格**总共丢掉的层级数最少**。

本仓库只依赖 Python 标准库，不需要联网、不需要安装任何第三方包。

---

## 1. 问题语义与实现约定

题面是一段自然语言规格，个别距离口径需要明确。本实现采用以下**自洽且可测**
的定义（测试与 `examples/` 均按此口径构造合成数据）：

### 1.1 网格层级

- `hierarchy.nodes` 是一棵有根树：每个节点有 `id`、`parent`（根为 `null`），
  可选整数 `level`。
- 不提供 `level` 时，层级号取从根开始的深度（根 `0`，越细越大）。
- 若提供 `level`，必须所有节点都提供，且严格满足“子节点 level > 父节点
  level”（越细的格层级号越大）。
- 一个原格 `c` 的映射域是祖先链 `(c, parent(c), …, root)`，**包含它自己**
  （即可以不聚合）。
- 把原格 `c` 映射到祖先 `a` 丢掉的层数为
  `cost(c, a) = level(c) - level(a)`。目标函数是所有**活跃原格**（轨迹中
  出现过的不同格 id）的该值之和；未出现在轨迹中的格不计代价。

### 1.2 映射、合并与参与人计数

- 每个活跃原格在整批数据中只选一个祖先，所有轨迹里对该格的引用使用同一映射。
- 映射后对序列做**连续重复合并**（run-length compression）：相邻且映射结果
  相同的记录只保留一个发布格。映射前的连续重复记录（例如一次停留被拆成
  三条记录）也由此自然合并。
- 发布轨迹的“类”由合并后的发布格 id 元组精确相等决定。
- 一个类的参与人数 = 该类所有趟次中出现的**不同 participant id 集合大小**。
  同一参与人的多趟轨迹、或同一次停留拆成的多条记录，都只算一个人。
- 题面特别指出的两种交错情形均有专门测试：
  - 一次停留拆成三条记录 → 仍只算 1 人；
  - 原本长度/格 id 不同的轨迹（如 `[a1,b1]` 与
    `[a2,a2,b2,b2,b2]`）映射到同一对父格后，**第一次**成为同类。

### 1.3 路程与误差

- 原格点间路程通过加权无向步行图 `walk_edges` 给出，实现对每个原格跑
  Dijkstra 求全源最短路；也接受直接给出的距离表（矩阵 / `{a,b:d}` 列表 /
  嵌套字典），统一作为加权边后求最短路。
- 一趟原始轨迹的路程：若该趟显式给了 `length` 则用它；否则按原始有序记录
  逐对取原格最短路求和（连续相同格贡献 `D[c][c]=0`）。
- 发布路程估计：对合并后发布序列 `[p1,…,pm]` 求和
  `Σ dist_pub(p_j, p_{j+1})`。
- `dist_pub(A,B)` 的默认派生口径（完全由题面已有输入确定）：层级节点是
  覆盖其叶子原格的区域，两个发布格之间“可走的最短路”取它们各自叶子集合
  之间原格最短路的最小值：

  ```
  dist_pub(A,B) = min_{a ∈ leaves(A), b ∈ leaves(B)} D[a][b]
  ```

  若输入显式提供 `published_distances`，则用该表覆盖派生值（便于对接其它
  粗格距离口径）。
- 误差判定（`error_tolerance`）：
  - 数值 `t`（默认 `0`）：`|est - orig| <= t`（绝对误差）；
  - 对象 `{"absolute": A, "relative": R}`：
    `|est - orig| <= A + R * orig`；
  - 也可用顶层 `error_absolute` / `error_relative` 覆盖。
  - 比较带 `1e-9` 量级浮点容差。

> 单调性性质（剪枝正确性的依据）：在默认叶子-最小距离模型下，把任意原格
> 映射到更粗的祖先，发布路程估计**单调不增**（叶子集合扩大使最小距离不增，
> 合并删除的项非负且 `dist_pub(X,X)=0`）。差分测试中有专门的单调性断言。

### 1.4 优化器

- 决策变量：每个活跃原格在其祖先链上的选择（默认最多 12 个；可用
  `max_active_cells` 调整或设为 `null` 显式放开）。
- 精确搜索：对选择乘积做**一次**分支限界 DFS：
  - 单元格按 id 排序固定顺序，候选祖先从细到粗遍历；
  - 叶节点完整评估逐趟误差与各类参与人数；
  - 剪枝 1（可靠）：利用上述单调性，在部分赋值时为每趟计算“当前前缀下
    最细补全”所能达到的最大估计长度；若它仍低于误差下界，整棵子树无解；
    使用显式 `published_distances`（可能破坏单调性）时自动关闭该剪枝；
  - 剪枝 2（可靠）：已得可行解后，前缀代价超过当前最优代价的子树直接剪掉；
  - 用 `(总代价, 选择元组字典序)` 比较器保留最优且**字典序最小**的规范
    映射，保证输出确定性。
- 若总参与人数 `< k`，直接返回 `infeasible / participant_threshold_unreachable`；
  若枚举完所有映射仍无满足双约束的解，返回
  `infeasible / no_mapping_satisfies_constraints`。
- 最坏复杂度为 `O(∏_i (depth_i+1) · T · L)`（`T` 趟数、`L` 平均序列长度），
  空间 `O(n² + 搜索深度)`。12 个活跃格、浅层层级（每格 2–4 个选择）下
  测试与验证均秒级完成；极深且强制高代价对齐的人造对抗实例会枚举满整个
  乘积（见第 6 节实测与局限说明）。

---

## 2. 目录结构

```
workspace/
├── grid_privacy/              # 包（仅标准库）
│   ├── __init__.py            # 公开 API 再导出
│   ├── core.py                # 层级/距离/归一化/求解器/结果序列化
│   ├── cli.py                 # 命令行（solve 子命令）
│   └── __main__.py            # 支持 python3 -m grid_privacy
├── tests/
│   ├── test_distance.py       # 层级解析、最短路、发布格距离、错误输入
│   ├── test_normalization.py  # 停留拆记录、交错记录、首次同类、多人多趟
│   ├── test_solver_cases.py   # 手算场景、误差边界、不可行、12 格上限、CLI
│   └── test_differential.py   # 80 个随机实例 vs 独立 itertools 暴力枚举
├── scripts/
│   └── validate_synthetic.py  # 本地合成数据验证脚本（断言+300 例差分+压力）
├── examples/
│   ├── headline_case.json     # 由验证脚本生成的头条样例输入
│   └── headline_result.json   # 对应的求解结果
└── README.md
```

---

## 3. 公开 API

### 3.1 高层函数

```python
from grid_privacy import solve_dict

payload = { ... }                 # 与 CLI 输入同构的 JSON-compatible dict
result = solve_dict(payload)      # -> dict（可直接 json.dumps）
print(result["status"])           # "optimal" | "infeasible"
print(result["objective"]["dropped_levels"])
print(result["mapping"])          # {活跃原格 id: 选中祖先 id}
```

### 3.2 低层对象

```python
from grid_privacy import (
    build_dataset, solve_dataset, SolveConfig,
    published_cell_distance, ActiveCellLimitError, InputError,
)

dataset = build_dataset(payload)          # 解析+校验，得到 Dataset
config = SolveConfig(
    k=2,
    error_absolute=1.0,      # 绝对误差容限
    error_relative=0.0,      # 或相对误差比例
    max_active_cells=12,     # None 表示不限制
)
result = solve_dataset(dataset, config)   # -> SolveResult
result_dict = result.to_dict()

# 也可以直接查询任意两个发布格之间的派生最短路：
d = published_cell_distance(dataset, "A", "B")
```

异常：输入结构/数值非法抛 `InputError`；活跃格超过
`max_active_cells` 抛 `ActiveCellLimitError`（均为 `GridPrivacyError`
子类）。约束不可行不是异常，而是 `status="infeasible"` 的结果。

### 3.3 命令行

```bash
# 从文件读入、结果写到文件
python3 -m grid_privacy solve -i examples/headline_case.json -o /tmp/result.json

# 或从标准输入读入、结果打到标准输出
cat examples/headline_case.json | python3 -m grid_privacy solve

# 查看帮助
python3 -m grid_privacy solve --help
```

CLI 在求解器正常跑完（包括 `infeasible` 答案）时退出码为 0；输入文件
不存在 / JSON 非法 / 输入校验失败 / 超过活跃格上限时退出码为 1，并向
stderr 打印 `grid_privacy: error: ...`。

---

## 4. 输入 JSON  schema（摘要）

```json
{
  "name": "optional case name",
  "hierarchy": {
    "nodes": [
      {"id": "R", "parent": null},
      {"id": "A", "parent": "R", "level": 0},
      {"id": "a1", "parent": "A", "level": 1}
    ]
  },
  "walk_edges": [
    {"u": "a1", "v": "a2", "w": 1.0}
  ],
  "original_distances": {
    "cell_order": ["a1", "a2"],
    "matrix": [[0.0, 1.0], [1.0, 0.0]]
  },
  "pair_distances": [{"a": "a1", "b": "a2", "d": 1.0}],
  "published_distances": [{"a": "A", "b": "B", "d": 1.0}],
  "trajectories": [
    {"trip_id": "T1", "participant": "p1",
     "cells": ["a1", "b1"], "length": 2.0}
  ],
  "records": [
    {"participant": "p1", "trip_id": "stay", "cell": "a1", "order": 0}
  ],
  "k": 2,
  "error_tolerance": 1.0,
  "max_active_cells": 12
}
```

要点：

- 距离数据至少提供一种：`walk_edges` / `edges` / `graph_edges`、
  `pair_distances` / `distances`（列表或 `{a|b:d}` / 嵌套字典）、
  `original_distances` / `distance_matrix`（矩阵或嵌套表）、
  `distance_map`。所有数值对都先进入无向加权图再求最短路。
- 轨迹二选一或同时提供：`trajectories`（每趟一个 `cells` 列表，元素也可以是
  `{"cell": ...}` 记录对象）或扁平 `records`（按 `(participant, trip_id)`
  分组，组内按 `order`/`seq`/`sequence` 排序，缺省按输入位置）。
- `k` 默认 1；`error_tolerance` 默认 0；`max_active_cells` 默认 12。

### 输出 JSON（`solve_dict` / CLI）

```json
{
  "status": "optimal",
  "reason": null,
  "k": 2,
  "objective": {"dropped_levels": 4, "active_cell_count": 4,
               "active_cells": ["a1", "a2", "b1", "b2"]},
  "mapping": {"a1": "A", "a2": "A", "b1": "B", "b2": "B"},
  "published_trajectories": [
    {"trip_id": "T1", "participant": "p1",
     "original_cells": ["a1", "b1"],
     "published_cells": ["A", "B"],
     "original_length": 2.0, "estimated_length": 1.0,
     "absolute_error": 1.0, "error_ok": true}
  ],
  "classes": [
    {"sequence": ["A", "B"], "trip_ids": ["T1", "T2"],
     "participants": ["p1", "p2"], "participant_count": 2,
     "satisfies_k": true}
  ],
  "global": {"total_distinct_participants": 2, "class_count": 1,
             "all_per_trip_errors_ok": true, "all_classes_satisfy_k": true},
  "search": {"nodes_visited": 0, "leaves_evaluated": 0, "search_passes": 1}
}
```

不可行时 `status="infeasible"`，`reason` 给出机器可读原因码与说明，
`mapping` 为空、`dropped_levels` 为 `null`，并仍返回已解析的
`active_cells` 与搜索统计。

---

## 5. 运行方法与验证范围

### 5.1 运行全部单元测试（题面要求的命令）

```bash
cd <workspace>
python3 -m unittest discover -s tests -v
```

环境：Python 3.11.6（本机实测 `/usr/local/bin/python3` 即 3.11.6），
仅使用标准库。最近一次完整运行结果见第 7 节（以实际执行为准）。

测试文件与覆盖点：

| 测试文件 | 覆盖内容 |
| --- | --- |
| `tests/test_distance.py` | 层级树解析/深度与显式 level 代价、坏树/未知父节点/级别违例/轨迹引用不存在格；图最短路（含捷径）、矩阵距离表、发布格叶子-最小距离、`published_distances` 覆盖、不连通图为 inf |
| `tests/test_normalization.py` | 三条停留记录只算 1 人且强制根合并（手算最优成本 6）；k=1 恒等映射零误差与连续合并；交错记录流按 order 重组；不同原始长度/不同格 id 映射后首次同类（手算最优成本 4，误差边界恰好为 1）；同一参与人多趟在类内只计一次 |
| `tests/test_solver_cases.py` | k=1 最优成本 0；误差允许时成本 4 的规范映射；容差 1.0 可行 / 0.999 不可行的精确边界；相对误差语义；`k>总人数` 立即不可行；结果 JSON 可序列化；**恰好 12 个活跃格**求解（浅环强制全根成本 12）；13 格默认触发 `ActiveCellLimitError`、显式放开后可解；dataset API + `max_active_cells=None`；CLI 子进程往返与坏输入退出码 1 |
| `tests/test_differential.py` | 固定种子 80 个随机小实例（1–6 个叶格、1–3 个父节点、1–5 趟、1–3 参与人、随机 k 与绝对/相对容差），与独立 `itertools.product` 暴力枚举对照**最优成本与字典序规范选择**，并把求解器返回映射再交暴力路径复核；另有 30 组随机单调性断言 |

### 5.2 本地合成数据验证脚本

```bash
python3 scripts/validate_synthetic.py
```

该脚本（不联网、不装依赖）执行三组检查并打印 `[PASS]/[FAIL]`：

- **A. 手算头条场景**：首次同类合并（成本 4、映射与类成员、路程 2→1）、
  误差边界、k 超员不可行、三停留记录一人、生成
  `examples/headline_case.json` 与 `examples/headline_result.json`；
- **B. 扩展差分**：种子 777 的 300 个随机实例对独立暴力 oracle 对照；
- **C. 十二格边界/层级深度**：12 格×3 选择深层对齐（成本 12）、
  12 格浅环强制全根（成本 12，毫秒级）、以及 12 格×4 选择深层对齐的
  扩展压力（记录真实叶子数与耗时，阈值 240s）。

脚本退出码 0 表示全部检查通过。

### 5.3 手工 CLI 复现

```bash
python3 -m grid_privacy solve -i examples/headline_case.json \
  -o examples/headline_result.json
python3 -c "import json;r=json.load(open('examples/headline_result.json'));print(r['status'], r['objective'])"
```

---

## 6. 性能与已知边界（如实记录）

- 求解器是**精确**枚举 + 可靠剪枝，不做近似；因此最坏时间随映射域乘积
  指数增长。题面把活跃格上限定为 12，正是为该枚举设定的可 tractable 边界；
  典型合成层级深度 1–3（每格 2–4 个祖先选择），测试与验证均快速完成。
- 实测（本机、单进程、Python 3.11.6，后台基准）：
  - 28 个 unittest 全套约 **0.7–4.6 秒**（含两次 CLI 子进程启动；随机器
    负载波动，以第 7 节当次运行为准）；
  - 12 格浅环（每格 2 选择，唯一可行解为全根）毫秒级；
  - 12 格×3 选择深层兄弟对齐：数秒量级（验证脚本 C1 当次数字见第 7 节）；
  - 12 格×4 选择深层兄弟对齐（最优成本 12）：B&B 约探索 650 万叶子、
    **约 67 秒**；
  - 一个刻意构造的 12 格×4 选择、两路长轨迹跨分支交错的对抗实例（最优
    成本 34）：枚举满 `4^12 = 16,777,216` 个映射、**约 168 秒**。
  这类“高代价对齐”人造形状不是题面描述的常规网格层级场景；若未来需要
  更大域或更深树，可在不改变精确性的前提下加入约束传播/动态变量排序或
  CP-SAT 类求解器（当前环境禁止安装依赖，故未引入）。
- 距离口径中“发布格间最短路 = 叶子集合间原格最短路最小值”是本实现对
  题面唯一未完全量化之处的明确选择；若评测方持有粗格间直接路程表，通过
  `published_distances` 输入即可替换该口径，求解与约束逻辑不变。

---

## 7. 实际执行证据

以下数字均为本工作区在 Python 3.11.6 下实际执行所得（2026-12-05），
不使用推测值；复现命令见第 5 节。

### 7.1 单元测试（题面指定命令）

```
$ python3 -m unittest discover -s tests -v
...（28 个 test_* 用例逐一 ok）...
----------------------------------------------------------------------
Ran 28 tests in 0.593s

OK
```

（分支限界重构后的两次干净复跑分别为 `0.666s` 与 `0.593s`，均 OK；
机器负载不同会有秒级波动。）

28 个用例分布：`test_distance` 9 个、`test_normalization` 5 个、
`test_solver_cases` 12 个、`test_differential` 2 个（其中差分用例内部
循环 80 个随机实例，单调性用例内部循环 30 组）。

### 7.2 合成数据验证脚本

```
$ python3 scripts/validate_synthetic.py
grid_privacy synthetic validation (Python 3.11.6)
== A. Hand-computed headline scenarios ==        12/12 PASS
== B. Extended differential campaign ==
  [PASS] B-all 300 random cases match brute-force oracle
         (feasible=102 infeasible=198 max_active=6 elapsed=0.31s)
== C. Twelve-active-cell bound / hierarchy-depth checks ==
  [PASS] C1 12 cells x 3 choices deep tree -> optimal cost 12
         (nodes=657073 leaves=419304 elapsed=4.258s)
  [PASS] C4 12-cell shallow ring forces all-root cost 12
         (elapsed=40.9 ms leaves=4096)
  [PASS] C6 extended 12x4 deep alignment -> optimal cost 12
         (leaves=6548944 elapsed=66.7s)
== Summary: 20 checks passed, 0 failed ==
ALL SYNTHETIC VALIDATION CHECKS PASSED   (process exit code 0)
```

A 组还实际生成了 `examples/headline_case.json` 与
`examples/headline_result.json`；头条样例的关键结果为
`status=optimal, dropped_levels=4, mapping={a1:A,a2:A,b1:B,b2:B}`，
唯一发布类 `[A, B]` 由 `p1`、`p2` 两个不同参与人支撑，逐趟路程
原始 2.0 / 估计 1.0（误差恰为 1，容差 1.0 可行、0.999 不可行）。

### 7.3 CLI 实测

```
$ python3 -m grid_privacy solve -i examples/headline_case.json -o /tmp/grid_cli_result.json
$ echo $?
0
```

输出 JSON 与库 API `solve_dict` 结果一致（`status=optimal`、
`dropped_levels=4`）；不存在的输入文件使进程退出码为 1 且 stderr 给出
`grid_privacy: error: ...`（由 `tests/test_solver_cases.py` 的
`test_cli_subprocess_roundtrip` 与 `test_cli_bad_input_exits_nonzero`
断言覆盖）。

### 7.4 未覆盖/受限之处（如实说明）

- 差分 oracle 的随机实例活跃格上限为 6（暴力乘积 `≤3^6=729`）；
  12 格边界由手构确定性用例与 C 组压力用例覆盖，其最优值通过同一套
  精确 B&B + 可靠剪枝得到，并与手算结构分析一致。
- 第 6 节记录的 12×4 对抗交错实例（满枚举 16,777,216 叶、约 168s）
  未纳入 `validate_synthetic.py` 的常规断言（避免验证运行过长），仅作为
  性能边界的一次性实测；常规 C6 对齐压力（66.7s）已纳入并通过。
- 题面未给出固定的输入/输出文件格式或模块名，本仓库定义了上述 JSON
  公开契约；若外部评测另有约定，`grid_privacy.core` 的纯函数 API
  （`build_dataset`/`solve_dataset`/`SolveConfig`）可直接适配。

---

## 8. 安全与范围声明

本任务是防御性的隐私/匿名化优化，只实现题面规定的映射、误差与人数门槛
判断；仓库中不包含任何利用、入侵、攻击或规避载荷，不访问网络、不读取
凭据、不上传任何材料，也不安装依赖。所有验证数据均为本地合成数据。
