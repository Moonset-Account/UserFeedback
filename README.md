# 航班库本地时间查询的扫描规划与复核模块

航班库统一保存 **naive UTC** 时间，排班后台按机场**本地挂钟时间**查询
“数小时内的所有记录”。本模块把本地半开查询区间换算成可用于分区剪枝的
UTC 区间，处理夏令时春跳缺口与秋折重复时刻，并对元数据不精确的宽边界
分区做保守扫描；最后用一条独立的“逐条 UTC→本地反查”路径复核规划结果。

仅依赖 Python 3.11 标准库（`datetime`、`dataclasses`、`enum`、`bisect`、
`unittest`），不读取系统时区数据库、不联网、不安装第三方依赖。

## 目录结构

```
flight_scan/
  model.py    偏移规则 Transition/OffsetSchedule，本地↔UTC 双向换算与区间映射
  planner.py  分区边界、剪枝规划、跳过原因解释
  verify.py   合成航班行、规划取行、逐条反查参照、行集合比对
tests/
  synthdata.py        两个机场的合成偏移规则、分区与航班行夹具
  test_model.py       换算/折返/缺口/半开边界单测
  test_planner.py     精确与宽边界剪枝、空洞、跳过解释单测
  test_reconcile.py   两机场×三策略的端到端行集合复核
examples/demo.py      打印真实规划与复核结果的演示脚本
```

## 核心语义

时间全部为 naive `datetime`：UTC 语义用于存储与分区，本地挂钟语义用于
查询，由 API 命名区分，不混用。

* **秋令时折返（fold）**：偏移变小，同一段本地挂钟出现两次。
  `fold=0` 是第一次、`fold=1` 是第二次。重复时刻选择策略 `FoldPolicy`：
  - `FIRST`：只取第一次，排除 `fold=1` 段，UTC 上留下空洞；
  - `SECOND`：取第二次；`fold=0` 段在其自身 UTC 瞬间对应的本地时刻是
    唯一的（`is_ambiguous_utc=False`），不属于“被取舍的重复时刻”，仍保留；
  - `BOTH`：两次都要，两个片段各自携带 `fold` 标记。
* **春令时缺口（gap）**：偏移变大，一段本地挂钟被跳过、根本不存在。
  映射产生 `GAP` 片段，其 UTC 区间为空，因此该时段没有任何记录；
  查询整体落在缺口内时 UTC 区间列表为空。
* **半开区间 `[start, end)`**：包含左边界、不包含右边界。两段在端点
  相接（`a.end == b.start`）不算相交，`merge_intervals` 不会把它们合并。
* **宽边界分区**：边界只是真实范围的外层包络。只做“完全不相交才跳过”
  的保守剪枝——只要包络与查询 UTC 区间相接或相交就必须整区扫描
  （`WIDE_OVERLAP`）；全缺口查询没有 UTC 区间时也保留（`WIDE_FULL`）。
  精确分区则可在落入映射空洞时安全跳过（`IN_HOLE`）。

## 公开 API

### model.py

| 名称 | 说明 |
| --- | --- |
| `Transition(at_utc, offset_before, offset_after)` | 一次偏移跳变；`is_fold`/`is_gap` 判别形态 |
| `OffsetSchedule(transitions, initial_offset)` | 机场偏移规则，构造时校验窗口不重叠 |
| `OffsetSchedule.utc_to_local(instant)` | UTC→本地挂钟 |
| `OffsetSchedule.local_to_utc(wall, fold=None)` | 本地→UTC；缺口抛 `NonexistentLocalTime`，重复时刻未给 `fold` 抛 `AmbiguousLocalTime` |
| `OffsetSchedule.is_ambiguous_utc(instant)` | 该 UTC 瞬间是否处于折返第二次窗口 |
| `OffsetSchedule.map_interval(s, e, policy)` | 本地半开区间→带标记的 `UtcPiece` 列表 |
| `OffsetSchedule.merged_utc_intervals(s, e, policy)` | 合并后的 UTC 半开区间列表 |
| `merge_intervals(intervals)` | 半开区间合并（相接不合并） |
| 枚举/数据类 | `FoldPolicy`、`PieceKind`、`UtcPiece`、异常 `AmbiguousLocalTime`/`NonexistentLocalTime` |

### planner.py

| 名称 | 说明 |
| --- | --- |
| `Bounds(start, end)` / `Partition(id, bounds, kind)` | 半开 UTC 边界与分区，`PartitionKind.PRECISE/WIDE` |
| `plan_scan(schedule, local_start, local_end, policy, partitions)` | 生成 `ScanPlan` |
| `ScanPlan.pieces / utc_intervals / scans / skipped` | 映射片段、剪枝区间、扫描清单、跳过清单 |
| `intervals_overlap(a, b)` | 两半开区间是否有公共内部点（相接不算） |
| `partition_touches_intervals(bound, intervals)` | 分区是否可能持有区间内的行（相接即命中） |
| `instant_in_intervals(instant, intervals)` | UTC 瞬间是否落在任一区间（含左边界） |
| `explain_skips(plan)` | 每个跳过分区的人类可读解释 |
| 枚举 | `ScanReason`、`SkipCode`（`BEFORE_QUERY/AFTER_QUERY/IN_HOLE/DISJOINT_WIDE`） |

### verify.py

| 名称 | 说明 |
| --- | --- |
| `FlightRow(row_id, utc_time)` | 一条 UTC 存储的航班记录 |
| `assign_row_to_partition(row, partitions)` | 按 UTC 时刻归入包含它的分区 |
| `reference_row_ids(...)` | 参照路径：逐条 UTC→本地反查命中的行 |
| `plan_row_ids(rows, plan, partitions)` | 规划路径：只扫保留分区再按 UTC 区间过滤 |
| `reconcile(...)` | 两路径比对，返回 `ReconcileReport`（`matched/missing_ids/extra_ids`） |

## 运行方法

工作区根目录下：

```bash
python3 -m unittest discover -s tests -v
```

演示脚本（打印真实规划与逐条复核结果）：

```bash
python3 -m examples.demo
```

## 验证范围（基于实际执行与断言）

测试共 32 个，全部通过。覆盖题面要求的正常、边界与交错情形：

1. **两个跨夏令时折返的机场**
   - XNY（类纽约，UTC-5/UTC-4）与 XLN（类伦敦，UTC+0/UTC+1），
     各含一次春跳缺口与一次秋折。
   - XLN 查询本地 `[00:30, 03:30)`，UTC 区间跨当日午夜边界。
2. **三种重复时刻策略的行集合复核**：对每个机场分别用 FIRST/SECOND/BOTH
   规划，再与逐条 `utc_to_local` 反查结果比对，`ReconcileReport.matched`
   全部为真，且参照集合非空。断言了策略差异恰好等于 `fold=1` 行集合。
3. **部分仅提供宽边界的分区**
   - 包络与查询相交/相接时强制整区扫描（`WIDE_OVERLAP`），区间外的行
     在取行阶段被 UTC 区间过滤，不会混入结果；
   - 包络完全不相交时才保守剪枝（`DISJOINT_WIDE`）；
   - 全缺口查询下宽分区保留（`WIDE_FULL`），精确分区跳过（`IN_HOLE`）。
4. **折返空洞与春跳缺口**
   - FIRST 策略下精确分区落入 `fold=1` 空洞被跳过并给出解释；
   - 缺口内本地时间换算抛 `NonexistentLocalTime`，缺口查询 UTC 区间为空、
     参照行集合为空且与规划一致。
5. **半开边界**：左边界时刻纳入、右边界时刻排除；分区与查询在端点
   相接时仍正确持有边界行（专门的 `partition_touches_intervals` 谓词）。
6. **双向自洽**：逐分钟扫过折返前后 6 小时，UTC→本地→UTC 往返一致。
7. **每个分区都被决策一次**，跳过分区均带 `SkipCode` 与非空中文解释。

## 实测的跳过分区解释（XNY，本地查询 [01:00,03:00)）

`examples/demo.py` 实跑输出，FIRST 策略下：

- `p06 [06:00,07:00)` —— `in_hole`：精确分区落在 FIRST 排除的
  `fold=1` 第二次 UTC 空洞内，没有属于本查询的记录；
- `p04 [04:00,05:00)`、`p08 [08:00,09:00)` —— `in_hole`：精确分区与
  查询区间在端点相接或被夹在区间外侧，不持有任何查询行；
- `p-wide [09:00,17:00)`、`p-prev-wide [...,11-01 00:00)` ——
  `disjoint_wide`：宽包络与查询 UTC 区间完全不相交，可保守剪枝；
- `p17/p18/p-next` —— `after_query`：整体晚于查询 UTC 区间。

SECOND/BOTH 下空洞被第二次片段填平，`p05/p06/p07` 三个精确分区全部
扫描，规划行数（19）与逐条反查参照行数（19）一致；FIRST 为 13 行。

## 安全说明

本模块只实现题面规定的防御性时间换算与剪枝判断，不含任何利用、入侵、
攻击或规避载荷；不读取凭据、不访问网络、不上传材料、不安装依赖。
所有数据均为 `tests/synthdata.py` 中的本地合成数据。
