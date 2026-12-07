# slo_judge：采样感知的 SLO 分位桶界判定库

`slo_judge` 是一个仅使用 Python 标准库的离线判定库。它处理以下数据形态：

- 多个按时段划分的时间窗口；
- 每个时段只保留部分请求的延迟桶（精确桶索引）；
- 每个时段的真实请求总数；
- 每个未保留请求可能落入的桶索引区间；
- 跨时段重传但具有相同 `request_id` 的观测约束。

库会先按请求编号去重，并把同一请求各次观测的桶约束取交集；然后计算指定分位数在所有可行桶分配中可能落入的最早桶和最晚桶；并为两个界分别生成一份满足全部约束的完整桶分配。最后依据 SLO 允许的最大桶索引，输出三种互斥结论：

- `guaranteed_meet` / `一定达标`；
- `guaranteed_breach` / `一定超标`；
- `insufficient_sampling` / `采样不足`。

运行环境为 Python 3.11.6，没有第三方依赖，不需要联网或安装包。

---

## 1. 判定模型

### 1.1 桶与约束

桶按延迟从小到大编号为 `0, 1, ..., B-1`。一个 `BucketRange(low, high)` 表示**闭区间的桶索引集合**：

```text
{low, low + 1, ..., high}
```

- 精确保留的延迟桶 `bucket=2` 等价于 `BucketRange(2, 2)`；
- 遗漏请求的可能范围 `[1, 3]` 表示它可能落在 `b1、b2、b3`；
- 相邻区间 `[0,1]` 与 `[1,2]` 的交集是 `[1,1]`，即共享边界桶 `b1`；
- 若两次重传约束的交集为空，库抛出 `InconsistentConstraintsError`，因为在给定约束下不存在可行分配。

### 1.2 去重与交集

相同 `request_id` 的所有记录（无论来自保留观测还是遗漏范围）会被合并为一个 `RequestDomain`：

```text
D_r = intersection(constraint_1, constraint_2, ...) = [low_r, high_r]
```

没有请求编号的遗漏记录会被赋予稳定的匿名 ID，每条记录视为一个独立去重请求。

### 1.3 分位数秩

默认采用离散 SLO 常用的 nearest-rank（最近秩）定义。对于 `n` 个去重请求和分位数 `q ∈ [0,1]`，一维编号秩为：

```text
k = ceil(q * n)
```

特殊边界：

- `q=0`：`k=1`，即最小值；
- `q=1`：`k=n`，即最大值；
- 也可以直接传入 `rank=k`，绕过 `q` 转换。

例如 `n=12, q=0.75` 时，`k=ceil(9)=9`，即排序后第 9 小的桶。

### 1.4 最早、最晚桶及见证分配

设每个去重请求 `i` 的可行域为 `[l_i, h_i]`。将所有下端点和上端点分别排序：

```text
L = sort(l_i)[k-1]   # 最早可能的第 k 小桶
U = sort(h_i)[k-1]   # 最晚可能的第 k 小桶
```

两个界都有可执行的见证分配：

- 最早界分配：每个请求取其 `low_bucket`，即 `x_i = l_i`。此时第 `k` 小桶恰好为 `L`；
- 最晚界分配：每个请求取其 `high_bucket`，即 `x_i = h_i`。此时第 `k` 小桶恰好为 `U`。

这两份分配都显然满足各自请求的域约束。测试还会逐一检查分配中的桶确实位于对应 `RequestDomain` 内，并用独立的顺序统计量重新计算分位桶。

### 1.5 SLO 三分类

设 SLO 允许的最大桶索引为 `T`，判定规则为：

| 条件 | 结论 | 含义 |
|---|---|---|
| `L > T` | `GUARANTEED_BREACH` / 一定超标 | 即使采用最优的全下界分配，分位桶仍高于 SLO |
| `U <= T` | `GUARANTEED_MEET` / 一定达标 | 即使采用最差的全上界分配，分位桶仍不高于 SLO |
| `L <= T < U` | `INSUFFICIENT_SAMPLING` / 采样不足 | 一份可行分配达标，另一份可行分配超标，现有约束无法定论 |

桶索引阈值按闭区间处理：`quantile_bucket == T` 算达标。

---

## 2. 运行测试与合成验证

在工作区根目录执行题面要求的命令：

```bash
python3 -m unittest discover -s tests -v
```

本次实现完成后的实际结果为：

```text
Ran 33 tests in 0.009s

OK
```

额外的本地合成场景脚本：

```bash
python3 examples/validate_synthetic.py
```

实际输出摘要：

```text
main interleaving scenario: OK
  q=0.75 rank=9 bounds=[b4, b5]
  SLO limit b4 -> 采样不足
  SLO limit b5 -> 一定达标
  SLO limit b3 -> 一定超标
exhaustive 3-request interleaving enumeration: OK
ALL SYNTHETIC VALIDATION CHECKS PASSED
```

也可以运行内置演示或示例 JSON：

```bash
python3 -m slo_judge --demo
python3 -m slo_judge --input examples/slo_input.json
```

示例 JSON 在 `max_allowed_bucket=4, quantile=0.75` 下输出：

```text
insufficient_sampling 4 5 12
```

即 12 个去重请求、第 9 秩分位桶的可行范围为 `[b4, b5]`，结论为采样不足。

---

## 3. 公开 API

### 3.1 高层端到端入口

```python
from slo_judge import (
    Observation,
    OmittedRequest,
    TimeWindow,
    solve_windows,
)

windows = [
    TimeWindow(
        period="2026-12-08T00:00Z",
        total_requests=3,
        sampled=[
            Observation(request_id="req-r1", bucket=2),
            Observation(request_id="req-r2", bucket=3),
        ],
        omitted=[
            OmittedRequest(bucket_range=[0, 1]),
        ],
    ),
    TimeWindow(
        period="2026-12-08T01:00Z",
        total_requests=2,
        sampled=[
            Observation(request_id="req-r3", bucket=4),
        ],
        omitted=[
            # req-r1 is a cross-period retransmission whose coarse range is
            # intersected with its exact b2 observation from the first window.
            OmittedRequest(request_id="req-r1", bucket_range=[1, 3]),
        ],
    ),
]

report = solve_windows(
    windows,
    max_allowed_bucket=4,
    quantile="0.75",   # 也可传 0.75；字符串用于明确十进制目标
    bucket_count=8,    # 可选：校验所有桶索引范围
    count_policy="error",
)

print(report.verdict)              # SLOVerdict.GUARANTEED_MEET
print(report.verdict.chinese_label)
bounds = report.bounds
print(bounds.rank, bounds.earliest_bucket, bounds.latest_bucket)
print(bounds.earliest_assignment.buckets)
print(bounds.latest_assignment.buckets)
print(report.to_dict())            # 可直接 json.dumps 的报告结构
```

这个最小示例共有 4 个去重请求；`req-r1` 的约束从 `b2` 与 `[1,3]` 交集收窄为 `b2`。`q=0.75` 的 nearest-rank 秩为 3，界为 `[b3,b3]`，在阈值 `b4` 下结论为“一定达标”。更完整的交错/采样不足场景见 [`examples/slo_input.json`](examples/slo_input.json) 和测试。

### 3.2 直接使用去重域

如果调用方已经完成去重和交集，可以直接计算：

```python
from slo_judge import RequestDomain, assess_domains

domains = [
    RequestDomain.merge("req-1", [(0, 2)]),
    RequestDomain.merge("req-2", [(1, 4)]),
    RequestDomain.merge("req-3", [(3, 5)]),
]

assessment = assess_domains(
    domains,
    max_allowed_bucket=3,
    quantile=0.95,
)

print(assessment.verdict.value)
print(assessment.bounds.earliest_assignment.to_dict())
print(assessment.bounds.latest_assignment.to_dict())
```

只需要界时可使用：

```python
from slo_judge import compute_quantile_bounds

bounds = compute_quantile_bounds(domains, rank=2)
print(bounds.earliest_bucket, bounds.latest_bucket)
```

### 3.3 JSON / CLI 输入

JSON 文件格式见 [`examples/slo_input.json`](examples/slo_input.json)。最小结构为：

```json
{
  "bucket_count": 8,
  "quantile": 0.75,
  "max_allowed_bucket": 4,
  "windows": [
    {
      "period": "p1",
      "total_requests": 2,
      "sampled": [
        {"request_id": "r1", "bucket": 2}
      ],
      "omitted": [
        {"bucket_range": [0, 1]}
      ]
    }
  ]
}
```

Python API 对应：

```python
import json
from slo_judge import solve_dict

payload = json.load(open("examples/slo_input.json", encoding="utf-8"))
report = solve_dict(payload)
```

CLI：

```bash
python3 -m slo_judge --input examples/slo_input.json
cat examples/slo_input.json | python3 -m slo_judge --input -
python3 -m slo_judge --demo
```

### 3.4 主要类型与函数

| API | 说明 |
|---|---|
| `BucketRange(low, high)` | 闭区间桶索引约束；支持 `.intersect()`、`.contains()`、`.parse()` |
| `BucketRange.exact(bucket)` | 创建单桶约束 |
| `BucketGrid(edges, labels)` | 可选的延迟边界到桶索引映射，仅用于辅助转换和展示 |
| `Observation` | 一条保留桶观测；必须且只能提供 `bucket` 或 `bucket_range` |
| `OmittedRequest` | 一条遗漏请求及其可能桶范围；`request_id` 可空 |
| `TimeWindow` | 一个时段、真实总数、`sampled` 和 `omitted` 记录 |
| `RequestDomain.merge(id, constraints, sources=None)` | 合并同一请求的多次约束并求交集 |
| `build_request_domains(...)` | 从窗口记录构建去重后的 `RequestDomain` 列表 |
| `compute_quantile_bounds(...)` | 返回 `QuantileBounds`，含两个见证分配 |
| `quantile_rank(n, q, rank=None)` | nearest-rank 秩计算 |
| `order_statistic(values, rank)` | 独立的第 `k` 小值计算 |
| `classify_bounds(bounds, max_allowed_bucket)` | 对已有界结果做三分类 |
| `assess_domains(...)` | 从域直接完成计算和分类 |
| `solve_windows(...)` | 题面原始数据形态的端到端入口 |
| `solve_dict(...)` / `windows_from_dict(...)` | JSON 友好映射解析 |
| `SLOVerdict` | 三种结论枚举，带中文标签 |
| `SLOAssessment.to_dict()` | 序列化完整结论、理由、界和分配 |

异常类型包括 `SLOJudgeError`、`InvalidInputError`、`EmptyPopulationError`、`CountMismatchError`、`InconsistentConstraintsError` 和 `InfeasibleAssignmentError`。

---

## 4. 时段总数与计数策略

默认 `count_policy="error"` 会校验：

```text
len(window.sampled) + len(window.omitted) == window.total_requests
```

这保证题面给出的真实总数与逐条遗漏范围相互对应。若记录数多于总数，也始终抛出 `CountMismatchError`。

其他策略：

- `count_policy="ignore"`：只使用提供的逐条记录，不校验总数；
- `count_policy="fill_universal"`：当逐条记录少于总数且提供了 `bucket_count` 时，为差额添加 `[0, bucket_count-1]` 的匿名全域请求。

跨时段相同 ID 会自动分组；若遗漏记录也带有相同 ID，其范围会参与同一交集。没有 ID 的遗漏记录不会被错误地跨记录合并。

---

## 5. 验证范围与测试覆盖

所有验证均使用本地合成数据和普通功能测试，不访问真实账户、设备或外部系统，也不包含攻击、漏洞利用或绕过测试。

`tests/` 下共 33 个 `unittest` 测试方法，覆盖：

1. **桶边界与交集**
   - 单桶、闭区间、相邻区间共享边界桶；
   - 多约束交集收窄；
   - 不相交约束和非法端点；
   - 延迟边界到桶索引的映射。

2. **去重、重传与时段计数**
   - 跨时段相同 `request_id` 的精确桶与范围交集；
   - 三次重叠约束的连续交集；
   - 空交集抛出冲突异常；
   - 窗口总数不一致、记录缺失、记录超额；
   - `ignore` 与 `fill_universal` 策略；
   - `bucket_count` 越界校验。

3. **分位数边界与交错域**
   - `q=0、0.1、0.5、0.75、0.9、0.95、1`；
   - `n=1`、`n=12`、`n=20`；
   - 显式 `rank` 越界；
   - 下端点和上端点顺序交叉的域；
   - 空总体和重复 ID 拒绝。

4. **SLO 三分类与阈值边界**
   - 全上界仍达标；
   - 全下界仍超标；
   - 区间跨越阈值导致采样不足；
   - `L == T`、`U == T`、`L == T+1` 等边界；
   - 每个见证分配都满足域约束，并复现对应分位桶。

5. **独立穷举复核**
   - `tests/test_bruteforce_bounds.py` 对小规模域枚举全部桶分配；
   - 固定交错场景的所有秩；
   - 40 个固定随机种子生成的小规模随机域及其全部秩；
   - 穷举得到的最小/最大分位桶与库公式完全一致。

6. **端到端合成场景与 CLI**
   - 两个时段、13 个记录槽位、12 个去重请求；
   - 重传 `req-r1` 从 `b2` 与 `[1,3]` 交集收窄为 `b2`；
   - `q=0.75` 第 9 秩得到 `[b4,b5]`；
   - 同一数据在阈值 `b4/b5/b3` 下分别得到采样不足、一定达标、一定超标；
   - JSON 解析、CLI `--demo`、文件输入和错误退出码。

### 复现实验命令

```bash
python3 --version
python3 -m unittest discover -s tests -v
python3 examples/validate_synthetic.py
python3 -m slo_judge --demo
```

---

## 6. 目录结构

```text
.
├── README.md
├── .gitignore
├── slo_judge/
│   ├── __init__.py
│   ├── __main__.py          # python -m slo_judge
│   ├── buckets.py            # BucketRange / BucketGrid
│   ├── errors.py            # 领域异常
│   ├── model.py              # 输入记录与结果对象
│   ├── domains.py           # 去重与约束交集
│   ├── quantile.py          # 秩、界和见证分配
│   ├── slo.py                # SLO 三分类
│   └── pipeline.py           # 窗口/JSON 端到端入口
├── examples/
│   ├── slo_input.json
│   └── validate_synthetic.py
└── tests/
    ├── __init__.py
    ├── test_bucket_ranges.py
    ├── test_domains_windows.py
    ├── test_quantile_bounds.py
    ├── test_slo_classification.py
    ├── test_end_to_end_synthetic.py
    └── test_bruteforce_bounds.py
```

## 7. 语义假设

- 桶索引是有序离散类别，索引越小延迟越低；
- 当前默认分位数定义为 nearest-rank，而不是线性插值百分位；若组织内部分位数采用其他插值约定，应在调用前明确转换为对应秩，或扩展 `quantile.py`；
- SLO 阈值直接使用“允许的最大桶索引”，桶边界处的归属由 `BucketGrid` 的区间约定显式管理；
- 题面没有提供采样概率或权重，因此本库不做概率抽样推断，也不输出统计置信区间；`total_requests` 用于校验时段记录完整性，“采样不足”表示现有桶约束允许的分位结果跨越 SLO 阈值；
- 库只实现题面要求的防御性约束求解和判定，不生成或执行任何攻击、利用、入侵或绕过载荷。
