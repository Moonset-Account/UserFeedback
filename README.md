# thumbaudit — 共享工位缩略图离线验收模块

在共享工位上，用户退出（登出／切换用户）后，任务切换器与最近文件页可能仍然持有窗口
的缩略图缓存。本模块是一个**完全离线、确定性**的验收工具：输入一份合成的会话事
件描述，按事件逐时点回放，算出每个缓存项在每一时刻**实际可见**的缩略图，并定位那些
在原始会话结束之后仍能被下一个会话看到的缩略图（跨会话泄漏）。

不联网、不接触真实工作站、不读取任何凭据，也不包含任何利用或规避载荷。

## 安装与运行

仅需 Python 3.11（无第三方依赖）：

```bash
# 运行测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 回放示例场景，打印时间线 / 泄漏 / 每缓存摘要
python3 -m thumbaudit run examples/shared_desk_logout.json

# 机器可读输出
python3 -m thumbaudit run examples/shared_desk_logout.json --json

# 使用内置验收期望做 pass/fail 判定
python3 -m thumbaudit verify examples/shared_desk_logout.json
python3 -m thumbaudit verify examples/shared_desk_logout.json --expect-leaks
```

`run` / `verify` 退出码：`0` 干净，`1` 存在泄漏或验收失败，`2` 场景非法。

## 时间与生命周期约定

- 时间是非负整数 tick；所有区间均为**半开区间**。
- 会话有效：`[start, end)`；窗口：`[opened_at, closed_at)`；
  缓存项：`[added_at, evicted_at)`；授权：`[granted_at, expires_at)`。
- 回放范围为 `0..tick_limit`。未显式给 `tick_limit` 时，取所有已知端点（含 `event.at + 1`）的最大值。
- 同一用户在某一 tick 只有一个活动会话：会话区间不允许重叠。
- 同一时刻的多个事件有固定先后：**迟到缩略图 → 降敏替换 → 重命名 → 锁屏 → 解锁**。

## 公开 API

```python
from thumbaudit import (
    Scenario, Thumbnail, Session, Window, CacheEntry, Grant,
    ThumbnailArrival, Redact, Rename, LockScreen, UnlockScreen,
    replay, verify, load_scenario, scenario_from_dict,
    render_report, result_to_json, hidden_reasons,
    AuditValidationError, ScenarioFormatError,
)
```

### 输入模型（`thumbaudit.model`）

| 类型 | 关键字段 | 语义 |
|---|---|---|
| `Thumbnail` | `thumbnail_id,width,height,source,sensitivity,redacted,redacted_from` | 缩略图本体与来源；`sensitivity="restricted"` 需授权才可显示，`"public"` 随时可显示 |
| `Session` | `session_id,principal,start,end` | 某个身份的登录会话 |
| `Window` | `window_id,session_id,opened_at,closed_at,thumbnail_id` | 一个窗口实例，`thumbnail_id` 在打开时即可有，也可迟到 |
| `CacheEntry` | `cache_id,entry_id,added_at,window_id\|thumbnail_id,evicted_at,origin_session_id` | 任务切换器／最近文件页中的一个缓存引用 |
| `Grant` | `thumbnail_id,session_id,granted_at,expires_at` | 在指定会话、指定时间窗口内允许显示受限缩略图 |
| `ThumbnailArrival` | `at,window_id,thumbnail_id` | 迟到缩略图绑定到已打开的窗口 |
| `Redact` | `at,thumbnail_id,redacted_id` | 所有指向原图的缓存引用改显示降敏版本 |
| `Rename` | `at,thumbnail_id,new_source` | 底层文件被重命名（改路径，不改缩略图身份） |
| `LockScreen` / `UnlockScreen` | `at` | 锁屏期间任何缓存都不显示 |

缓存项两种绑定方式**二选一**：

- `window_id`：跟踪该窗口当前的缩略图；**窗口关闭不会使缓存项消失**，只有
  `evicted_at` 才清除。若窗口的缩略图迟到，则从到达的 tick 起才可见。
- `thumbnail_id`：显式绑定一张缩略图，必须同时给 `origin_session_id`
  （提供来源会话，用于判定泄漏）。

### 输出（`thumbaudit.replay`）

`replay(scenario) -> ReplayResult`，包含：

- `observations`：每个缓存项、每个存活 tick 一条 `CacheObservation`，
  含 `visible`、`hidden_reason`、`thumbnail_id`、`source`、`redacted`、
  `viewer_session_id`、`provenance_session_id`、`leak`。
- `leaks`：跨会话泄漏聚合 `Leak`，按 `(first_tick, cache_id, entry_id, viewer_session)` 排序；
  每条含泄漏首次出现的 tick 与全部 tick 列表。
- 便捷查询：`at(tick)`、`entry_timeline(cache,entry)`、`visible_at(tick)`、
  `visible_to_session(sid)`、`leaks_seen_by(sid)`、`leaks_from(sid)`。

「可见」的判定顺序（先命中先生效）：
`no_active_session` → `screen_locked` → 受限图无有效授权（`restricted_no_grant` /
`grant_expired`）。窗口尚未拿到缩略图时为 `no_thumbnail`。

**泄漏定义**：缓存项在某一 tick 可见，且 `查看会话 != 来源会话`，且显示的不是降敏版本。
降敏版本是可公开的替换物，不计为泄漏。

## 场景 JSON 格式

见 `examples/shared_desk_logout.json`。字段与上表一致，事件用 `type` 区分：

```json
{
  "name": "shared-desk-logout",
  "tick_limit": 24,
  "thumbnails": [
    {"id": "alice_taxes", "width": 320, "height": 180,
     "source": "/home/alice/Documents/taxes-2026.png"},
    {"id": "alice_taxes_blur", "width": 16, "height": 16,
     "source": "/home/alice/Documents/taxes-2026.png",
     "redacted": true, "redacted_from": "alice_taxes"}
  ],
  "sessions": [{"id": "s_alice", "principal": "alice", "start": 0, "end": 8}],
  "windows": [{"id": "w_taxes", "session_id": "s_alice", "opened_at": 1,
               "closed_at": 7, "thumbnail_id": "alice_taxes"}],
  "cache_entries": [{"cache_id": "task_switcher", "entry_id": "taxes",
                     "added_at": 2, "window_id": "w_taxes"}],
  "grants": [{"thumbnail_id": "bob_payroll", "session_id": "s_bob",
              "granted_at": 10, "expires_at": 20}],
  "events": [
    {"type": "redact", "at": 8, "thumbnail_id": "alice_taxes",
     "redacted_id": "alice_taxes_blur"},
    {"type": "rename", "at": 12, "thumbnail_id": "alice_notes",
     "new_source": "/home/alice/Documents/notes-renamed.md"},
    {"type": "lock_screen", "at": 21},
    {"type": "unlock_screen", "at": 22}
  ]
}
```

解析错误与非一致场景分别抛 `ScenarioFormatError` / `AuditValidationError`；
经 JSON 入口时一致性错误统一包装为 `ScenarioFormatError`。

## 验证范围

`tests/` 覆盖以下情形（共 67 项，全部通过）：

- **正常生命周期**：单会话不泄漏；同一缩略图被两个窗口实例引用；关闭其中一个窗口不影响
  另一个缓存项；显式绑定的缓存项在窗口关闭后仍在；`evicted_at` 精确结束可见性；
  `added_at` 之前不产生观测。
- **退出后泄漏**：登出后任务切换器与最近文件页仍显示上一会话缩略图并被识别；
  降敏替换或驱逐可消除泄漏；重命名不会消除泄漏。
- **迟到缩略图**：窗口缓存到达前为 `no_thumbnail`；到达后可见；驱逐后才到达则永不显示；
  迟到缩略图跨登录边界仍按来源会话计为泄漏。
- **文件已重命名**：路径随 tick 更新而缩略图身份不变；对降敏版本的再次重命名也能正确反映。
- **切换用户时另一个受许可缩略图仍可显示**：Alice 的受限图被降敏清除后，Bob 自己的
  受限图在其授权区间内对 Bob 持续可见——避免过度隐藏。
- **授权边界**：半开区间、跨会话授权不适用、仅授权会话可见。
- **锁屏交错**：锁屏隐藏、解锁恢复；锁屏期间的泄漏不计，解锁后重新开始计。
- **场景校验**：重复 id、未知引用、绑定二选一、显式绑定缺来源会话、会话重叠、降敏
  替换必须公开且匹配、授权区间必须为正、解锁无前置锁屏、重复锁屏、迟到缩略图晚于窗口关闭、
  单窗口绑定两张缩略图、`tick_limit` 低于已知端点、负时间戳、非正尺寸、重复事件、
  缓存项早于窗口打开或晚于窗口关闭。
- **JSON**：往返、文件加载、格式错误、缺字段、未知事件类型、一致性错误包装、布尔不当整数。
- **验收与报告**：`verify` 的泄漏／可见／隐藏／错误缩略图／缺失观测判定；报告分节、
  tick 过滤、JSON 往返、隐藏原因统计。
- **CLI**：报告泄漏并退出 1、JSON 可解析、默认 verify 失败、`--expect-leaks` 通过、
  非法场景退出 2。

## 目录

```
thumbaudit/
  model.py      不可变输入模型
  scenario.py   校验、规范化、JSON 解析
  replay.py     逐 tick 回放与泄漏聚合
  verify.py     验收断言
  report.py     文本 / JSON 报告
  __main__.py   离线 CLI
examples/shared_desk_logout.json
tests/          单元与端到端测试
```
