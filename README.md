# indexguard

本地离线的“纸质档案电子索引”日期复核模块。用 Python 3.11.6 编写，**无第三方依赖**，不读时钟、不联网、不读写除输入场景文件以外的任何路径（CLI 只读取显式传入的 JSON 场景）。

## 它解决什么问题

封存期在电子索引上只能显示到**季度**，另有已刊出的日期范围、相对先后约束，以及“同一业务日”的跨表引用。每条约束单独看都很粗，但跨表联立在共同条件下可能把多个候选日压成**唯一一天**，从而暴露具体日期。

模块对同一套索引做两次评估：

1. **增加拟刊索引之前**——每个索引项各自还剩哪些候选业务日；
2. **增加拟刊索引之后**——候选日如何收缩。

然后给出：

- 被**首次**收缩成唯一业务日的档案列表（之前本来就已唯一的不会被误报）；
- 对每个新唯一项，给出一组**包含性最小**的支撑索引：已发 + 拟发中的若干条，**去掉其中任何一条**（目标项自身除外）就不再唯一；这一结论会逐条实测复核（`verified`）；
- **联立根本无解**的情况（同一业务日联立但候选日不相交、先后关系成环、先后关系要求同一天等），会显式报告，而不是静默返回空候选集。

## 公开 API（`indexguard` 包）

| 名称 | 作用 |
| --- | --- |
| `BusinessCalendar` | 调用方提供的**计算日历**（业务日的有序列表）。构造：`weekdays(start, end, *extra_working_days)`（周一至周五 + 调休工作日）、`all_days(start, end)`、`from_mapping({"regular": [...], "extra_working_days": [...]})`。查询：`days`、`span`、`index_of`、`next_business`、`in`。 |
| `Days(dates)` | 某个来源保留的显式日期集合。 |
| `Between(start, end)` | 已刊出的日期范围（两端含）。 |
| `Weekdays(*weekday_numbers)` | 仅声明星期几。0 = 周一。 |
| `Months(year, months)` / `Months.quarter(year, q)` | 只显示到月份的封存期窗口。 |
| `Item(item_id, sources)` | 一个索引项；其候选日 = 所有 `sources` 的**合取**。`Item.refine(other)` 合取同一项的第二次刊出。 |
| `Link(*item_ids)` | 若干索引项必须落在**同一业务日**。 |
| `Order(first, second)` | `first` 的业务日**严格早于** `second`。 |
| `Schema(name, items, links, orders)` | 一起联立评估的一组索引项。`subset(ids)` 取子集（悬空 link/order 自动忽略）。 |
| `evaluate(schema, calendar, roles=None)` | 评估单个 schema，返回 `Evaluation`。 |
| `review(published, proposed, calendar)` | 评估前后两种状态，返回 `ReviewReport`。 |
| `review(...).to_dict()` | 可 JSON 序列化的报告。 |
| `find_critical_set(schema, calendar, target_id, published_ids=())` | 对单个目标求包含性最小支撑集。 |
| `ReviewReport` | `before` / `after`（`Evaluation`）、`newly_unique`（`NewlyUnique` 元组）、`critical_sets`（`{id: CriticalSet}`）、`unsat_notes()`、`both_satisfiable`。 |
| `CriticalSet` | `item_ids`、`published_ids`、`proposed_ids`、`verified`、`removals`（逐条去除后的实测结果）。 |
| `Evaluation` | `satisfiable`、`reason`、`items`（`{id: ItemEvaluation}`，含 `candidates` / `unique` / `count` / `role`）、`groups`。 |

异常：`IndexGuardError`（基类）、`CalendarError`（日历不可用）、`BadConstraintError`（约束不合法）。

### 语义要点

- 候选日是**业务日**（计算日历的成员），不是自然日。
- `Link` 在联立图里做等价类合并，域取交集；`Order` 是严格先后，在业务日序号上求解。
- 某索引项的候选日定义为“**存在某个整体可行解**时它可取的值”（投影），不是贪心见证值。这一点由 `tests/test_solver_bruteforce.py` 与暴力枚举逐一比对（420 组随机系统）。
- 同一 item id 在已发与拟发中出现时按合取（`refine`）处理，因为两次刊出都在约束同一条目。

## 运行方法

```bash
# 全部测试（题面要求的形式）
python3 -m unittest discover -s tests -v

# 命令行复核一个 JSON 场景
python3 -m indexguard.cli examples/two_sources_rest_day.json
python3 -m indexguard.cli examples/two_sources_rest_day.json --json
```

CLI 退出码：`0` 表示增加拟刊索引后仍可满足；`1` 表示联立无解；`2` 表示用法错误。

### 场景 JSON 格式

```json
{
  "calendar": {
    "regular": ["2026-10-01", "..."],
    "extra_working_days": ["2026-10-10"]
  },
  "published": {
    "name": "published",
    "items": [
      {"id": "table1.slot", "sources": [
        {"kind": "days", "dates": ["2026-10-09", "2026-10-10"]},
        {"kind": "quarter", "year": 2026, "quarter": 4}
      ]},
      {"id": "table2.slot", "sources": [{"kind": "between", "start": "2026-10-10", "end": "2026-10-16"}]}
    ],
    "links": [],
    "orders": []
  },
  "proposed": {
    "name": "proposed",
    "items": [],
    "links": [["table1.slot", "table2.slot"]]
  }
}
```

`source.kind` 可选：`days`、`between`、`weekdays`（`"days": ["Sat"]`）、`quarter`、`months`。

## 验证范围

全部用**本地合成日历与合成数据**验证，未接触任何真实档案、凭据或网络目标。

- `tests/test_core.py` — 计算日历（含调休周六 2026-10-10）、日期来源、星期/季度边界、合取域、构造参数校验。
- `tests/test_evaluation.py` — 同一业务日联立（2 项与 3 项）、严格先后、业务日序而非自然日序、成环、link 与 order 冲突、子集丢弃悬空约束。
- `tests/test_review.py` — 题面要求的核心场景（两个来源各留多天、相交后只余调休工作日）；前后候选对比；首次唯一识别（已唯一不误报、无拟发时为空）；关键集逐条必要性；无解情形（环、不相交联立、拟发导致无解）；报告 JSON 可序列化。
- `tests/test_edge_cases.py` — 季度边界（9 月底 / 10 月初、跨年）、调休日与长周末交错、关键集最小性（含暴力枚举确认不存在更小支撑集）、无解不应表现为空候选。
- `tests/test_solver_bruteforce.py` — 420 组随机系统（含 link、order、链式 order）与全枚举逐项比对候选集与可满足性。

最后一次完整运行：**57 tests OK**（见下方“实测记录”）。

## 实测记录

```text
$ python3 -m unittest discover -s tests -v
...
Ran 57 tests in 0.065s
OK
```

题面指定的双来源示例（`examples/two_sources_rest_day.json`）实际输出：

```text
[before] published: satisfiable
  table1.slot    [published]   3  2026-10-09, 2026-10-10, 2026-11-20
  table2.slot    [published]   6  2026-10-10, 2026-10-12, ... , 2026-10-16

[after] published+proposed: satisfiable
  table1.slot    [published]   1  2026-10-10
  table2.slot    [published]   1  2026-10-10

newly unique to a single business day:
  table1.slot -> 2026-10-10  (was 3 candidate(s))
  table2.slot -> 2026-10-10  (was 6 candidate(s))

critical (inclusion-minimal) supports:
  table1.slot: verified; keep ['table1.slot', 'table2.slot']
    drop table2.slot: 3 candidate(s)
  table2.slot: verified; keep ['table1.slot', 'table2.slot']
    drop table1.slot: 6 candidate(s)
```

即：两个来源各自保留多个候选日，联立后唯一剩下 2026-10-10（一个**调休工作日**，周六）；该日的确定依赖两表缺一不可。

## 不做什么

- 不做任何抓取、扫描、破解或规避：只实现题面要求的**防御性**判断，即“哪些已刊/拟刊索引组合会泄露唯一日期”。
- 不自行推断节假日：计算日历完全由调用方给出，模块只按它编号。
- 不读取环境凭据，不访问真实目标，不安装依赖。
