# cardjoin —— 离线三列等值联接基数校验库

查询优化器只有两张小表的边际统计（总行数、列取值域、选定的单列/双列精确
频数），没有逐行明细。本库在题面给定的**允许整行组合**上装配带重数的具体
表实例，精确计算指定三列等值联接（含双侧过滤与逐列 NULL 规则）的**最小 /
最大结果行数**，并在两个端点各产出一对可复核的带重数样表；若某侧统计在
同一张表上无可行实例，明确指出是哪一侧。

- 语言：Python 3.11.6（开发与实测版本；仅使用标准库，无第三方依赖）
- 规模轮廓：每侧 `total_rows ≤ 9`、每列取值 ≤ 3、每表 `allowed_rows ≤ 6`
- 方法：非负整数重数向量的精确枚举（轮廓内每侧最多 C(14,5)=2002 个向量），
  不是近似估算，也不依赖联网或真实数据

## 运行方法

```bash
# 运行全部测试（题面要求的命令）
python3 -m unittest discover -s tests -v

# 内置合成演示：完整场景（三列联接 + 双侧过滤 + 显式零），输出 min=8 max=14
python3 -m cardjoin

# NULL 语义对比：普通规则 min=max=1；三列均声明 NULL 可相等 min=max=2
python3 -m cardjoin null

# 机器可读 JSON（含两端四张带重数样表与联接组明细）
python3 -m cardjoin --json

# README 快速上手示例
python3 examples/quickstart.py
```

实测日志保存在 `verification/`：`test_run.log`（43 个测试全部 OK）、
`demo_bounds.txt`、`demo_null.txt`、`quickstart_output.txt`。

## 核心语义契约

### 1. 一张表的统计画像 `TableStats`

| 字段 | 含义 |
| --- | --- |
| `name` | 表名（仅用于报告） |
| `total_rows` | 表总行数 `N`（样表重数之和必须等于它） |
| `columns` | `Column(name, values)` 序列；`values` 是该列**非 NULL** 的有限取值域（≤3 种） |
| `allowed_rows` | 至多 6 种**允许出现的整行组合**，每个元组与 `columns` 对齐；坐标用 `None` 表示 NULL |
| `marginals` | 选定的 `Marginal(columns, key, count)`：单列（1 列）或双列（2 个不同列）精确频数 |

要点：

- 每条频数是一条**硬等式**：所有与 `key` 匹配的允许组合，其重数之和必须恰为
  `count`。`count=0` 即**显式零**，对应组合的重数必须为 0。
- 没有列出的频数组合不受约束（“未列出的组合可以未知”），其计数可在可行
  范围内自由取值。
- NULL 不放进 `Column.values`；它通过 `allowed_rows` 中的 `None` 坐标或
  `Marginal.key` 中的 `None`（NULL 桶）参与。
- 库只在 `allowed_rows` 定义的组装宇宙内拼表；这是题面“每张表另给至多六种
  允许出现的整行组合”所规定的范围。

### 2. 可行实例与极值

一个表实例是重数向量 `m=(m₀,…,m_{K-1})`，其中 `K=len(allowed_rows)`，
`mᵢ≥0` 为整数且 `Σmᵢ=N`，并满足全部频数等式。枚举全部向量即可得到全部
可行实例（结构非法的输入抛 `SpecError`；规格合法但无向量满足时该侧不可行）。

对联接请求 `JoinRequest`：

1. 每个实例先应用该侧过滤条件（多个 `Predicate` 按 AND）；
2. 投影到联接列，按 `JoinSpec.null_equal` 逐列处理 NULL，得到
   “联接键 → 行数”签名；
3. 两个签名的等值联接行数为 `Σ_k L[k]·R[k]`；
4. `min/max` 是**两侧全部可行签名两两配对**上的严格极值；达到极值的签名
   所对应的实例就是端点样表。因为极值在“整张表的重数分配”层面求解，
   列间相关性（同一批行同时影响多个边际）被完整保留，不会被边际统计的
   独立假设破坏。

### 3. NULL 联接规则

- `null_equal` 缺省全 `False`：**普通等值联接**——任一联接坐标为 NULL 的
  行直接跳过（NULL≠NULL，NULL≠非 NULL）。
- 第 `j` 个标志为 `True` 时，第 `j` 对联接列上的 NULL 与 NULL 按相等处理；
  标志是**逐列、按位置**生效的：某列声明可相等不影响其他列；一侧 NULL、
  另一侧非 NULL 仍永不匹配。

### 4. 过滤谓词 `Predicate`

支持算子：`eq, ne, lt, le, gt, ge, in, not_in, is_null, is_not_null`。
语义为库内定义的纯布尔判定（非完整 SQL 三值逻辑）：排序算子遇到 NULL
返回 False 而不抛异常；`eq` 的值为 `None` 时等价于匹配 NULL（明确过滤
NULL 请用 `is_null/is_not_null`）。过滤在联接之前作用于完整表实例；
返回的端点样表仍是**满足统计的完整表**（含被过滤掉的行及其重数），
过滤只影响联接基数与 `join_groups` 明细。

### 5. 不可行判定

`analyze_join` 先校验结构，再分别 `check_table`。任一侧无可行实例时抛
`InfeasibleStatsError`：

- `exc.side` 为 `"left"` 或 `"right"`，直接指明哪侧统计无可行实例；
- `exc.report.feasible is False`，`exc.report.unsat_core` 是删除式极小
  不可满足频数核（MUS 的包含极小子集），`exc.report.messages` 给出中文
  诊断（如某频数在允许组合中无匹配、`count>N`、冲突约束清单）。

## 快速上手

```python
from cardjoin import (
    Column, Marginal, TableStats, Predicate,
    JoinSpec, JoinRequest, analyze_join, InfeasibleStatsError,
)

cols = (Column("k1", ("X", "Y")), Column("k2", ("p", "q")), Column("k3", (0, 1)))
allowed = (("X", "p", 0), ("X", "q", 1))
marginals = (
    Marginal(("k1",), ("X",), 4),   # 与总行数一致的边际
    Marginal(("k1",), ("Y",), 0),   # 显式零
)
left  = TableStats("L", 4, cols, allowed, marginals)
right = TableStats("R", 4, cols, allowed, marginals)

req = JoinRequest(
    left=left,
    right=right,
    join=JoinSpec(("k1", "k2", "k3"), ("k1", "k2", "k3")),
    left_filters=(Predicate("k3", "ge", 0),),   # 可选双侧过滤
    right_filters=(),
)
result = analyze_join(req)

print(result.min_rows, result.max_rows)        # 0 16
print(result.minimum.left_sample.rows)          # 达到最小的左表带重数行
print(result.maximum.right_sample.to_dict())   # 端点右样表（可 JSON 化）
print(result.json())                           # 完整结果 JSON 字符串
```

也可以直接传 JSON 风格字典（格式与 `JoinRequest.to_dict()` 一致）：

```python
result = analyze_join({
    "left": {"name": "L", "total_rows": 4,
             "columns": [{"name": "k1", "values": ["X", "Y"]}, ...],
             "allowed_rows": [["X", "p", 0], ["X", "q", 1]],
             "marginals": [{"columns": ["k1"], "key": ["Y"], "count": 0}]},
    "right": { ... },
    "join": {"left_columns": ["k1", "k2", "k3"],
             "right_columns": ["k1", "k2", "k3"],
             "null_equal": [False, False, False]},
    "left_filters": [],
    "right_filters": [],
})
```

## 公开 API 参考

### 规格模型（`cardjoin.model`，由 `cardjoin` 顶层导出）

- `Column(name: str, values: Sequence[Scalar])`
- `Marginal(columns: Sequence[str], key: Sequence[Scalar], count: int)`
- `TableStats(name, total_rows, columns: Sequence[Column],
             allowed_rows: Sequence[tuple[Scalar, ...]],
             marginals: Sequence[Marginal] = ())`
  - `.column_names`、`.column_map()`、`.row_dicts()`
  - `TableStats.from_dict(d)` / `.to_dict()`
- `Predicate(column, op, value=None)`：`.matches(row_dict)`、`from_dict/to_dict`
- `JoinSpec(left_columns, right_columns, null_equal=())`：`null_equal`
  缺省按联接列数补全为全 `False`
- `JoinRequest(left, right, join, left_filters=(), right_filters=())`
  （`from_dict/to_dict`）

### 分析入口（`cardjoin.engine`，由顶层导出）

- `analyze_join(request: JoinRequest | dict) -> JoinResult`
- `analyze(left, right, left_join_columns, right_join_columns=None,
          null_equal=None, left_filters=(), right_filters=()) -> JoinResult`
  便捷关键字入口（左右联接列默认同名）
- `check_table(stats) -> FeasibilityReport`：
  `feasible / solution_count / instances / unsat_core / messages`
- `enumerate_instances(stats) -> list[TableInstance]`：全部可行重数向量
- `find_unsat_core(stats) -> tuple[Marginal, ...]`
- 低层件：`iter_compositions(total, k)`、`composition_count(total, k)`、
  `make_join_key(...)`、`build_signature(...)`、`join_cardinality(...)`

### 结果类型

- `JoinResult`：`min_rows, max_rows, minimum: Endpoint, maximum: Endpoint,
  left_solution_count, right_solution_count, left_signature_count,
  right_signature_count, evaluated_signature_pairs`；`.to_dict()` / `.json()`
- `Endpoint`：`kind("min"/"max"), join_rows, left_sample, right_sample,
  groups: tuple[JoinGroup, ...]`
- `SampleTable`：`side, table_name, columns, rows: tuple[SampleRow,...],
  total_rows`；`SampleRow(values, multiplicity)`；
  `.row_dicts()`（展开为逐行字典，长度=总行数）、`.expanded_rows()`、
  `.to_dict()`
- `JoinGroup`：`key, left_count, right_count, result_count`

### 错误

- `CardJoinError`：基类
- `SpecError`：规格结构不合法（未知列、键值越域、arity 错误、重复组合、
  非法算子等）
- `ScaleLimitError`：重数向量数超过 200_000 安全上限（题面轮廓内最多 2002，
  不会触发）
- `InfeasibleStatsError`：`.side`（`"left"/"right"`）、`.report`

### 内置演示

- `build_demo_request() -> JoinRequest`：手工可推导的主演示
  （左 3 个可行向量、右 2 个；双侧过滤 + 显式零；区间 8..14）
- `build_null_demo_request(null_equal=(False,False,False))`
- `render_report(result, request=None) -> str`、`main(argv=None)`（CLI）

## 算法与复杂度

设第 `s` 侧允许组合数为 `K_s ≤ 6`、行数 `N_s ≤ 9`：

- 重数向量数 `V_s = C(N_s+K_s−1, K_s−1) ≤ C(14,5) = 2002`；
- 枚举 + 频数核对为 `O(V_s · M_s · K_s)`（`M_s` 为频数条数，匹配集预算）；
- 签名去重后配对扫描 `O(V_L'·V_R'·K)`，`V_s' ≤ V_s`，最坏
  `2002² = 4,008,004` 对，每对只遍历至多 `K` 个键组。

实测（本机 macOS Darwin 27 / Python 3.11.6，最大轮廓、无约束最坏情形）：
枚举两侧 2002 向量约 0.006s；400 万签名对极值扫描约 2.1s；整个测试套件
（含独立预言机的另一次 400 万对暴力配对，约 3.4s）约 6s。时间随机器
变化，测试不断言耗时阈值。

## 验证范围与实测证据

测试位于 `tests/`，共 **43 个用例**，`python3 -m unittest discover -s tests -v`
实测结果 `Ran 43 tests ... OK`（见 `verification/test_run.log`）：

| 测试文件 | 覆盖内容 |
| --- | --- |
| `test_01_model_validation.py` | 模型 coercion、字典往返、JSON 序列化（含 NULL 键）、各类 `SpecError`、谓词语义 |
| `test_02_feasibility.py` | 唯一钉死实例、组合数计数、显式零强制 `mᵢ=0`、空匹配零、三角线性矛盾与 MUS 核、左右两侧不可行命名、`count>N` 诊断 |
| `test_03_join_bounds.py` | 三列精确联接 min=max=1；镜像歧义 min=0/max=n²；手工推导 demo 的 8..14 与端点样表；端点样表独立复核满足频数且朴素双层循环联接一致 |
| `test_04_null_and_filters.py` | 普通规则跳过 NULL、全列/逐列声明 NULL 相等、NULL↔非 NULL 不匹配；单侧/双侧过滤精确答案（6→3→2）；过滤+显式零+NULL 交错场景 8 与全普通规则 4 |
| `test_05_property_crosscheck.py` | 40 个任意随机种子（随机频数，大量故意矛盾）与 30 个“隐藏实例反推频数”的一致随机种子，全部与 `tests/oracle.py` 独立预言机比对可行性、实例数、min/max，并复核端点样表；最大轮廓 N=9/K=6 与预言机 400 万对全配对一致（0..81） |
| `test_06_cli.py` | 子进程实际运行 `python3 -m cardjoin`、`cardjoin null`、`--json`，断言退出码与关键输出 |

`tests/oracle.py` 是**独立实现的参照预言机**：用组合切点另写 stars-and-bars
枚举、把重数展开成逐行表后独立计数频数、独立实现过滤/联接键/Counter 求值，
并提供最朴素的逐行双层循环 `nested_loop_join_count` 作为最终语义基准；
`tests/fixtures.py` 提供全部本地合成场景与随机生成器。

随机交叉校验的实际触达统计（来自测试日志）：

- 30 个一致随机种子：26 个带过滤、22 个含逐列 NULL 相等标志、28 个含
  `count=0` 显式零频数；
- 40 个任意随机种子主要用于可行性/不可行判定与 `side` 命名的交叉验证；
- 最大轮廓用例同时被库与独立预言机完整枚举 2002×2002 实例对。

## 边界与诚实说明

- 所有验证数据均为本地合成，未读取任何凭据、未访问网络或真实目标、未安装
  依赖；`verification/` 中是实际运行产物。
- 库给出的极值是**在题面规定的 `allowed_rows` 组装宇宙与所给精确频数约束下**
  的严格整数极值；若真实表还允许 `allowed_rows` 之外的整行组合，则超出本题
  输入契约，需要先扩充允许组合。
- 过滤 DSL 采用文档化的简单布尔语义；题面唯一明确规定的 NULL 特殊语义
  （联接键跳过 / 逐列声明相等）已按规格实现并有专门测试。
- 本库只实现题面要求的离线基数校验与样表生成，不包含任何攻击、利用或
  规避逻辑。
