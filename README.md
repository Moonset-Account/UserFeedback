# batchmerge：重叠窗口组批、重试与归并模块

把长序列切成相互重叠的窗口、在物理批次中混装多个客户端与模型版本，
并把异步返回的窗口分数按声明依赖拼回请求位置的纯标准库实现
（Python 3.11.6，无第三方依赖、无网络访问）。

## 解决的问题

推理服务把长序列切成相互重叠的窗口，一批里混装多个客户端和模型版本，
窗口结果异步返回。本模块保证：

1. **窗口切分**：按版本的 `window_size` / `stride` 切分，首尾窗口裁剪到
   有效范围，每个请求位置至少被一个窗口覆盖。
2. **组批与填充**：按容量 FIFO 装入物理批次；非尾部批次的填充位不超过
   `max_padding`，尾部批次允许填充，但**填充位永远不产生分数**。
3. **依赖齐备后按序流出**：每个位置记录声明覆盖它的窗口数，只有全部依赖
   窗口分数到齐才具备流出资格，并严格按位置原顺序流出（前面未就绪时，
   后面即使就绪也必须等待）。
4. **重叠聚合**：重叠位置按版本声明的规则合并——`first` / `last` /
   `mean` / `max` / `sum`。
5. **重试与前缀重用**：失败/超时窗口按版本 `max_attempts` 重试；重试可重用
   已算前缀摘要，但**模型版本、前缀内容指纹、有效范围三者同时一致**才成立，
   任一不匹配都不得重用。
6. **超时**：边界窗口（贴序列头或覆盖到序列尾）使用 `boundary_timeout`，
   内部窗口使用 `default_timeout`；超时按失败处理并进入重试。
7. **取消与迟到结果**：取消时撤回排队中或开放批次中的窗口；已在途窗口的
   迟到结果被标记为 `StaleResult` 并丢弃，取消请求零分数流出。
8. **跨版本滚动更新**：版本规格在部署事件时刻才生效；每个请求固化提交时刻
   的规格快照，后续同 `version_id` 的滚动部署不影响在途请求。

## 目录结构

```
batchmerge/
  __init__.py    公共 API 导出
  specs.py       VersionSpec / Request / Window / PrefixSummary / 聚合枚举
  windowing.py   plan_windows：重叠窗口切分与全覆盖校验
  batcher.py     Batcher / PhysicalBatch：组批、容量与尾部填充约束
  merger.py      Merger 与五种 Aggregator：依赖闸门、按序流出、重叠聚合
  events.py      轨迹事件、AttemptRecord、RunResult
  engine.py      SimulationEngine：离散事件驱动的组批/重试/归并引擎
tests/           4 个测试文件、51 个用例，全部使用本地合成数据
examples/demo.py 端到端特性演示
```

## 公开 API

### 规格与请求（`batchmerge.specs`）

- `VersionSpec(version_id, window_size, stride, overlap_rule,
  boundary_timeout=None, default_timeout=None, max_attempts=3,
  valid_after=-inf, valid_before=None)`
  - `stride` 必须满足 `0 < stride <= window_size`；
  - `active_at(when)` 判断版本在某时刻是否处于有效区间。
- `Request(request_id, client_id, version_id, token_count,
  submit_time=0.0, cancel_time=None)`
- `OverlapRule`：`FIRST` / `LAST` / `MEAN` / `MAX` / `SUM`。
- `RequestState`：`PENDING` / `COMPLETED` / `CANCELED` / `FAILED`。
- `Window`、`PrefixSummary`、`ScoreChunk` 为不可变数据类型；
  `Window.prefix_summary()` 生成含 SHA-256 指纹的前缀摘要。

### 窗口切分（`batchmerge.windowing`）

- `plan_windows(request, spec) -> list[Window]`
  - 空序列返回空列表；序列短于窗口时产生单个边界窗口；
  - 内置全覆盖断言，任何位置漏覆盖会立即抛出 `AssertionError`。

### 组批（`batchmerge.batcher`）

- `Batcher(capacity, max_padding)`，要求 `0 <= max_padding < capacity`。
  - `add(window)`：装入窗口，装满时返回封口的 `PhysicalBatch`。
  - `flush(is_tail, now)`：封口开放批次；非尾批填充越界抛
    `BatchPaddingError`，尾批允许超量填充。
  - `remove(window_id)`：从开放批次撤回未封口窗口（取消路径）。
- `PhysicalBatch`：`used_slots`、`padding_slots`、`window_ids`、`is_tail`。

### 归并（`batchmerge.merger`）

- `Merger(request_id, token_count, windows, rule)`
  - `receive(ScoreChunk)`：接收窗口分数，拒绝重复窗口与越界位置；
  - `drain() -> list[(position, score)]`：从下一个待流出位置起，按原顺序
    流出所有连续就绪位置；`complete` 表示全部位置流出。

### 引擎（`batchmerge.engine`）

- `SimulationEngine(capacity, max_padding, attempt_plan=None,
  score_fn=None, max_events=100000)`
  - `deploy(spec, when=None)`：登记版本部署/滚动更新；
  - `submit(request)`：登记请求，窗口切分在提交事件中完成；
  - `cancel(request_id, when)`：登记取消时刻；
  - `run() -> RunResult`：推进虚拟时钟直到事件耗尽。
- `AttemptOutcome(success, duration, reason=None, prefix=None,
  prefix_override=None)`：测试注入的单次尝试计划；`prefix_override`
  用于构造版本/指纹/有效范围不一致，验证前缀重用的否定路径。
- 注入签名：
  - `attempt_plan(window, attempt, now, prefix_reused) -> AttemptOutcome`
  - `score_fn(window, position, attempt) -> float`
- `RunResult`：
  - `emissions`：每个请求按序的 `(位置, 分数)` 列表；
  - `states`：请求终态；
  - `batches`：全部物理批次（含占位与尾批标记）；
  - `attempts`：每次窗口尝试的完整账本 `AttemptRecord`；
  - `trace`：按时间排序的全部轨迹事件；
  - `cache`：最终前缀摘要缓存；
  - `events(EventClass)` / `attempts_of(window_id)` /
    `scores_of(request_id)` 查询辅助方法。

### 轨迹事件（`batchmerge.events`）

`Submitted`、`Deployed`、`BatchSealed`、`AttemptStarted`、
`AttemptSucceeded`、`AttemptFailed`、`WindowRetried`、`PrefixCached`、
`Emitted`、`Canceled`、`StaleResult`、`RequestFinished`。

## 运行方法

```bash
# 运行全部单元测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 端到端合成数据演示
python3 examples/demo.py
```

仅使用 Python 标准库（`dataclasses`、`enum`、`hashlib`、`heapq`、
`collections`、`typing`），无需安装任何依赖。

## 验证范围

所有验证均基于本地合成数据与实际执行断言，无真实网络、无外部目标。

| 主题 | 覆盖内容 |
| --- | --- |
| 窗口切分 | 无重叠/重叠全覆盖、序列短于窗口、空序列、窗口 ID 稳定性、版本不匹配、非法规格、版本有效区间 |
| 组批 | 恰好装满零填充、尾批超量填充允许、非尾批越界抛错、批次 ID 递增、开放批次撤回、超容量窗口拒绝、混合 slot |
| 归并 | 五种聚合规则的重叠位置结果、依赖未齐备零流出、严格按序闸门、重复窗口/越界/异请求拒绝、空归并器 |
| 正常组批 | 多客户端多版本混装、尾批填充不产生分数、版本各自聚合规则、空请求零批次、未知版本拒绝 |
| 重试 | 失败后重试成功、重试用尽标记 FAILED 且零流出、重试窗口与其它请求混装 |
| 前缀重用 | 三重一致时重用；前缀指纹/版本/有效范围任一不一致时禁止重用；摘要缓存轨迹 |
| 超时 | 边界窗口走 `boundary_timeout` 并重试、内部窗口走 `default_timeout`、`None` 表示不设死线 |
| 取消 | 排队/开放批次撤回、在途取消后迟到结果标记 stale 且无成功事件、被撤窗口不进任何物理批次、完成后取消被忽略、FAILED 后兄弟窗口迟到结果全部 stale 且零流出 |
| 滚动更新 | 在途请求固化提交时规格（旧 `max_attempts` 仍生效）、新请求采用新部署规格、版本有效窗口 |
| 轨迹不变量 | 时间单调不减、每个批次占位自洽且非尾批不越填充上限、完成请求位置连续按序、重试必命中前缀重用、成功事件均有对应开始事件 |

测试结果：`Ran 51 tests ... OK`，并连续多次运行结果一致（确定性虚拟时钟）。

## 设计要点与边界说明

- **离散事件模拟**：所有尝试成败与耗时由注入的 `attempt_plan` 决定，引擎不做
  真实 I/O；虚拟时钟通过最小堆推进，同刻事件按入堆序号确定次序。
- **尾批判定**：只有当队列空、无在途窗口、无待处理提交，且堆中不存在更晚的
  组批相关事件（纯部署事件不阻塞）时，开放批次才封尾批，避免把未来取消/提交
  误判成流结束。
- **失败终止的迟到结果**：某窗口重试用尽导致请求 `FAILED` 后，同请求其它在途
  窗口的晚到结果同样按 stale 丢弃，不允许流出任何分数。
- **取消幂等**：对已终止请求或未知请求的取消事件直接忽略。
