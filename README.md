# replay_invites — 按封存/接收时点回放会议邀请与撤回

调查员持有同一邮箱多次封存（归档导出）的会议邀请与撤回邮件，需要核实：在某一天打开邮件时，日历上**具体会显示哪些场次**，每场的显示时间、状态（正常 / 取消 / 未定）和原邮件编号是什么；并能解释“后来才收到的旧撤回”为什么没有改变当天视图。

本包用 Python 3.11 标准库实现该回放模块，附带本地合成数据集与完整 `unittest` 测试。**不联网、不读取凭据、不解析真实邮箱**；所有验证均使用 `data/synthetic_case.json` 中的虚构数据。

## 1. 实现的题面规则

| 题面要求 | 实现位置 / 行为 |
| --- | --- |
| 主邀请按固定日间隔从本地起始时刻生成若干次 | `ReplayEngine.occurrences()`：朴素本地墙钟 + `timedelta(days=k*interval_days)`，保持同一本地时刻；绝对瞬间经时区偏移表解析 |
| 单次改期/取消引用原定本地时刻，挪过日期后仍沿用原身份 | 场次身份键 `series_id\|tz\|原定本地墙钟`（`Occurrence.identity_key`）；`MailMessage.target_original_local` 只引用原时刻；改期只改显示槽位，身份不变 |
| 按实际收到邮件的时间重建当时可见版本 | 每个回放时点 `as_of` 只纳入 `received_at <= as_of` 的邮件；封存点 `SealPoint` 只是回放检查点，可见性一律以**实际收到时间**为准 |
| 序号较旧的更新不覆盖较新版本 | 可见版本按 `seq` 取最高序号组；低序号邮件事件裁决为 `stale_lower_sequence`，即使它收到得更晚也只作审计记录 |
| 序号相同而正文不同就保留歧义 | 最高序号组内按正文指纹分组；多于一种正文时场次状态为 `undetermined`，保留全部候选时间与邮件编号（`IdentityTrace.resolution="ambiguous_same_seq"`） |
| 输入附每个时区的偏移转换表和重叠时段早/晚标志 | `TimezoneRegistry` / `ZoneTable`：UTC 过渡行 `at_utc + offset_minutes`；秋令回拨重叠的两个候选按 `overlap_policy="early"|"late"` 选择；春令缺口抛出 `LocalTimeGapError` |
| 对指定日期逐场给出显示时间、取消/未定状态及原邮件编号 | `ReplayEngine.day_view(date, as_of, display_tz)` 返回 `DayView.sessions`（`SessionView`：`status`、`display`、`mail_id`/`mail_ids`、`candidates`、`trace`） |
| 说明后来收到的旧撤回为何没改变当日视图 | 每个身份产出 `IdentityTrace` 与逐条 `DecisionEvent`；中文报告“三、为什么…”专节；CLI `why --mail <编号>` 输出完整裁决 |

日期归属按**显示时区的墙钟日期**计算；取消场次显示其原定槽位，改期场次显示新槽位；与查询日原定槽位相关但已挪走的身份放入 `DayView.reviews`，仍可查看完整裁决。

## 2. 目录结构

```
workspace/
├── README.md						# 本文件
├── .gitignore
├── data/
│   └── synthetic_case.json			# 综合合成案例（4 个系列、5 封更新/撤回、3 个封存点、3 个时区表）
├── examples/
│   └── quickstart.py				# 可直接运行的公开 API 演示
├── replay_invites/
│   ├── __init__.py				# 公开 API 导出
│   ├── __main__.py / cli.py		# `python3 -m replay_invites` 命令行
│   ├── timezones.py				# 偏移转换表、重叠早/晚解析、时间戳归一化
│   ├── model.py					# 输入 DTO、输出视图、裁决常量、正文指纹
│   ├── engine.py					# 生成 / 可见性门槛 / 序号裁决 / 日期视图 / 封存时间线
│   ├── io.py						# JSON 与 dict 加载
│   ├── serialize.py				# 视图对象 → JSON
│   └── report.py					# 中文报告渲染
└── tests/
    ├── test_timezones.py			# 偏移表、重叠 early/late、缺口、跨区换算
    ├── test_replay_rules.py		# 生成节奏、交错、序号、歧义、去重、可见性边界（内联数据）
    ├── test_synthetic_fixture.py	# 对合成 JSON 的端到端断言（题面全部场景）
    ├── test_cli.py				# 子进程 + in-process CLI 测试
    └── test_readme_and_api.py		# 公开 API 与文档守卫
```

## 3. 运行方法

环境：Python 3.11.6（开发与验证所用版本），仅使用标准库，无需安装依赖。

```bash
# 运行全部测试（题面要求的命令）
python3 -m unittest discover -s tests -v

# 运行 API 演示
python3 examples/quickstart.py

# 命令行：查询 2026-10-19（旧撤回 MAIL-1004 的目标原定槽位日）
python3 -m replay_invites day --date 2026-10-19 \
    --at 2026-10-19T12:00:00Z --display-tz TZ/East

# 查询改期后的显示日 2026-10-20
python3 -m replay_invites day --date 2026-10-20 \
    --at 2026-10-20T12:00:00Z --display-tz TZ/East

# 取消场次日 / 同序号歧义日 / DST 重叠 + 上海显示
python3 -m replay_invites day --date 2026-10-12 --at 2026-10-12T15:00:00Z
python3 -m replay_invites day --date 2026-10-26 --at 2026-10-26T12:00:00Z
python3 -m replay_invites day --date 2026-11-01 \
    --at 2026-11-01T12:00:00Z --display-tz TZ/Shanghai

# 按三个封存时点回放版本演变；解释某封邮件的裁决；JSON 输出
python3 -m replay_invites seals
python3 -m replay_invites why --mail MAIL-1004 --at 2026-10-19T12:00:00Z
python3 -m replay_invites day --date 2026-10-26 --at 2026-10-26T12:00:00Z --json
```

`--data` 默认为仓库内 `data/synthetic_case.json`，也可指向同 schema 的自有 JSON。

## 4. 公开 API

```python
from datetime import date
from replay_invites import ReplayEngine, load_dataset

dataset = load_dataset("data/synthetic_case.json")
engine = ReplayEngine.from_dataset(dataset)

# 指定日期 + 打开邮件的时点 + 显示时区
view = engine.day_view(
    dataset,
    query_date=date(2026, 10, 19),
    as_of="2026-10-19T12:00:00Z",          # 也接受 aware datetime
    display_tz="TZ/East",
)

for s in view.sessions:
    print(s.status.value,                   # scheduled | canceled | undetermined
          s.display.wall.isoformat(),        # 显示时区墙钟
          s.mail_id,                        # 决定当前版本的原邮件编号
          s.mail_ids)                       # 同文合并/歧义涉及的全部编号

# 与查询日原定槽位相关、但已挪到其他日期的身份裁决
for r in view.reviews:
    print(r.identity_key, r.trace.resolution, r.trace.effective_mail_id)
    for e in r.trace.events:
        print(e.mail_id, e.seq, e.decision) # winner / stale_lower_sequence / ...

# 按封存点回放；或只查某封邮件在其目标场次上的裁决
for snap in engine.seal_timeline(dataset):
    print(snap.seal_id, snap.summary_rows())
traces = engine.traces_for_mail(dataset, "MAIL-1004",
                                as_of="2026-10-19T12:00:00Z")

# 直接使用时区表
from replay_invites import TimezoneRegistry
reg = dataset.registry
resolved = reg.resolve("TZ/East", datetime(2026, 11, 1, 1, 30))  # early -> 05:30Z EDT
resolved_late = reg.resolve("TZ/EastLate", datetime(2026, 11, 1, 1, 30),
                            policy="late")                       # late  -> 06:30Z EST
```

也可以不经过 JSON，直接构造对象：`SeriesSpec(...)`（主邀请：`series_id, mail_id, start_local` 朴素 datetime, `tz`, `received_at` aware UTC, `interval_days, count, duration_minutes, seq`）与 `MailMessage(...)`（`mail_id, received_at, seq, kind="reschedule"|"cancel", series_id, target_original_local`，改期另给 `new_local/new_tz`），再组成 `Dataset(case_id=..., registry=..., series=[...], messages=[...], viewer_tz=...)`。`tests/test_replay_rules.py` 即按此方式构造边界用例。

### 状态与裁决码

- `Status.SCHEDULED`（正常）、`Status.CANCELED`（取消）、`Status.UNDETERMINED`（未定/歧义）。
- `DecisionEvent.decision`：`baseline`（主邀请基线）、`winner`（最高序号单正文生效）、`duplicate_same_body`（同序号同文重复）、`stale_lower_sequence`（旧序号被压制）、`same_sequence_body_conflict`（同序号异文）、`not_yet_received`（回放时点尚未收到）。
- `IdentityTrace.resolution`：`effective` / `ambiguous_same_seq` / `not_visible`。

## 5. 输入数据格式（JSON）

```json
{
  "case_id": "...",
  "viewer_tz": "TZ/East",
  "timezones": {
    "TZ/East": {
      "overlap_policy": "early",
      "rules": [
        {"at_utc": "2020-01-01T00:00:00Z", "offset_minutes": -300, "abbr": "EST"},
        {"at_utc": "2026-03-08T07:00:00Z", "offset_minutes": -240, "abbr": "EDT"},
        {"at_utc": "2026-11-01T06:00:00Z", "offset_minutes": -300, "abbr": "EST"}
      ]
    }
  },
  "seals": [
    {"seal_id": "SEAL-1", "sealed_at": "2026-10-09T12:00:00Z", "note": "..."}
  ],
  "series": [
    {
      "series_id": "SER-A", "mail_id": "MAIL-1001", "seq": 0,
      "received_at": "2026-09-28T08:00:00Z",
      "start_local": "2026-10-05T10:00:00", "tz": "TZ/East",
      "interval_days": 7, "count": 4, "duration_minutes": 60
    }
  ],
  "messages": [
    {
      "mail_id": "MAIL-1004", "kind": "cancel", "seq": 1,
      "received_at": "2026-10-15T09:30:00Z",
      "series_id": "SER-A",
      "target_original_local": "2026-10-19T10:00:00", "tz": "TZ/East",
      "body_text": "..."
    },
    {
      "mail_id": "MAIL-1003", "kind": "reschedule", "seq": 2,
      "received_at": "2026-10-08T10:00:00Z",
      "series_id": "SER-A",
      "target_original_local": "2026-10-19T10:00:00",
      "new_local": "2026-10-20T14:00:00", "new_tz": "TZ/East",
      "duration_minutes": 60, "body_text": "..."
    }
  ]
}
```

时间字段两种写法：带偏移的 ISO-8601 绝对时刻字符串（`...Z` 或 `+08:00`）；或 `{"local": "2026-10-15T08:00:00", "tz": "TZ/Shanghai"}` 形式的本地墙钟，由偏移表解析。事件本地时间一律为**朴素墙钟** + 时区键。偏移表行以 UTC 过渡瞬间给出；`overlap_policy` 是该时区在秋令回拨重叠小时选用的早段（第一次经过，通常仍为夏令偏移）或晚段（第二次，标准偏移）。

## 6. 合成案例与验证范围

`data/synthetic_case.json` 是为覆盖题面与边界而手工构造的虚构邮箱，关键交错如下：

- **SER-A 周度规划会**：主邀请 `MAIL-1001`（seq 0，2026-09-28 收到）按 7 天间隔生成 10-05 / 10-12 / 10-19 / 10-26 四场 10:00。
  - A2（10-12）：`MAIL-1002` 撤回 seq 1（10-09 收到）→ 10-12 视图显示**取消**，原邮件 `MAIL-1002`。
  - A3（原定 10-19 10:00）：`MAIL-1003` 改期 seq 2（10-08 收到）挪到 **10-20 14:00**（跨日期、身份不变）；`MAIL-1004` 旧撤回 seq 1 却在 **10-15 09:30 才收到**。在 10-19（原槽位日，as-of 10-19 12:00Z）A3 已不在当日显示而进入关联裁决，`MAIL-1004=stale_lower_sequence`；在 10-20 视图 A3 以 14:00 正常显示、原邮件 `MAIL-1003`，报告专节解释旧撤回为何无效。
  - A4（10-26）：`MAIL-1005`（seq 3，改到 15:00）与 `MAIL-1006`（seq 3，取消）同序号异文 → 10-26 视图状态**未定**，两个候选时间与两个邮件编号全部保留。
- **SER-B 全球站会**：主邀请 `MAIL-2001` 的接收时间以上海墙钟 `2026-10-15T08:00` 给出（经表换算为 00:00Z）；按 1 天间隔从 `TZ/East` 10-19 23:30 生成三场。用 `TZ/Shanghai` 作显示时区时，10-19 23:30 EDT = **10-20 11:30 CST**，验证跨时区日期边界。
- **SER-C / SER-D 重叠时段**：同一秋令回拨表（2026-11-01 06:00Z 切换）下，两场本地 `2026-11-01 01:30` 分别使用 `early`（→05:30Z→上海 13:30）与 `late`（→06:30Z→上海 14:30）标志，端到端验证早/晚选择。
- **三个封存点** `SEAL-1/2/3`：时间线断言 SEAL-1 时 `MAIL-1004` 尚未收到、A3 已由 `MAIL-1003` 生效；SEAL-2 时旧撤回已可见但被序号压制、SER-B 已出现；SEAL-3 时 A4 形成同序号歧义。

测试覆盖（运行命令见第 3 节）：

| 测试模块 | 覆盖内容 |
| --- | --- |
| `tests/test_timezones.py` | 固定偏移往返、重叠双候选与 early/late 选择、缺口报错、UTC 过渡边界、跨区换算、时间戳归一化、未知时区/非法策略 |
| `tests/test_replay_rules.py` | 固定间隔生成与身份键；晚到旧撤回被压制；改期跨日保身份；回放时点前邮件不可见；旧版本基线；同序号异文歧义；同序号同文去重；更高序号消解同序冲突；默认 as-of；显示时区跨日 |
| `tests/test_synthetic_fixture.py` | 上述合成案例的全部日期视图、状态、时间、邮件编号、裁决码、封存演变、JSON 可序列化与中文解释文本 |
| `tests/test_cli.py` | CLI 报告/JSON/封存/why 的子进程实测、错误返回码、`--help` |
| `tests/test_readme_and_api.py` | 公开 API 导出与 README 文档守卫 |

## 7. 验证结果（实际执行）

在本机 `Python 3.11.6`（darwin）工作区根目录执行：

```bash
python3 -m unittest discover -s tests -v
```

结果：**41 个测试全部通过**（`Ran 41 tests ... OK`）。上述 CLI 各命令与 `python3 examples/quickstart.py` 均已实际运行，关键输出与本 README 第 6 节的预期一致；例如 `day --date 2026-10-20 --json` 返回 2 个场次，A3 为 `scheduled / MAIL-1003 / 2026-10-20T14:00:00`；`seals` 输出中 `MAIL-1004` 在 SEAL-1 为“当时尚未收到”、SEAL-2/3 为“旧序号被压制”。

## 8. 范围与取舍（如实说明）

- 本实现处理的是**已抽取为结构化字段的邮件/邀请记录**（JSON 或 Python 对象），不包含 MIME/.ics 原始邮件解析；题面的核心是回放与版本裁决，结构化输入足以完整表达其规则。
- 时区完全由输入的偏移转换表驱动，不依赖系统 tzdata；表行采用 UTC 过渡模型。春令缺口时间不会被静默猜测，而是抛出 `LocalTimeGapError`（合成数据未把任何场次安排在缺口内，该分支由单元测试覆盖）。
- 当查询只给日期、不给打开时点时，`as_of` 默认取该日在显示时区的 23:59:59；调查场景建议显式传 `--at`（或 API `as_of`）。
- 序号裁决粒度为单个场次身份 `(series_id, 原定本地墙钟, 时区)`；同一身份内最高序号组按正文指纹裁决。若同序号歧义的候选分别落在不同显示日期，该视图会在任一候选命中的查询日列出全部候选（本仓库合成案例的歧义候选同在 10-26）。
- 所有数据均为本地虚构合成数据；测试与演示不访问网络、不读取任何凭据或真实邮箱。
