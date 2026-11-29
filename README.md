# 通话确认节奏离线合规检查（throttle_compliance）

纯 Python 3.11 标准库实现，无第三方依赖。输入是一段从**合成通话**中提取的双向事件流
（两端各自的请求 / 确认）、一个迟到上限，以及与确认关联号、按时间段生效的节流规则；
输出逐条事件的处置结果：哪一方受影响、命中的配额窗口、以及哪些既已放行的事件填满了它。

---

## 1. 领域模型

| 概念 | 含义 |
| --- | --- |
| **端（Party）** | `caller` / `callee`，通话的两端。事件归属由 `party` 显式给出。 |
| **请求 REQUEST** | 某一端请求**对端**做一次确认。 |
| **确认 ACK** | 某一端发出的确认。它只能配对**对端**发出的、关联号相同的请求。 |
| **关联号** | `correlation_id`。两端可能**同时**使用同一个关联号，因此配对键是 `(party, correlation_id)`，不会串号。 |
| **迟到上限 `late_cap_ns`** | 既是"请求有效期"也是"乱序水位"：见 §2。 |
| **节流规则 `ThrottleRule`** | 某一段生效期内、某一端的**滚动**确认配额。 |

事件时刻 `ts_ns` 一律是整数纳秒（`time.time_ns()` 兼容）。全流程只按事件时刻排序，
输入列表顺序与到达顺序都不参与判定。

---

## 2. 判定规则（逐条）

### 2.1 配对（Phase 1）

* 确认只能和**对端**（`other_party(ack.party)`）的请求配对，且 `correlation_id` 相同。
* **顺序到达**（先请求后确认）：`0 <= ack.ts - request.ts <= late_cap_ns` 才有效。
  超过上限的请求视为过期，确认记为 `blocked`。
* **乱序到达**（确认事件时刻早于请求）：确认先**暂挂（held）**。
  当请求出现于 `request.ts` 时，只要 `request.ts - ack.ts <= late_cap_ns`，暂挂的确认
  就与它配对；超出水位则永久 `blocked`。由于事件时刻单调，超水位后不可能再被后续请求救回。
* 一个请求只服务一个确认；多余确认 `blocked`。
* 同端、同关联号至多保留一个"开放"请求：后到的请求会顶掉先前的开放请求，
  被顶掉的请求若无人确认即为 `orphan`，不会被之后的确认再使用。

### 2.2 配额（Phase 2）

* 只对**已配对成功**的确认计费；被 `blocked` 的确认不进配额。
* 每条确认按其**自身事件时刻**选择生效规则：`effective_from_ns <= ts < effective_to_ns`。
  落在所有分段之外（首段之前 / 末段之后 / 分段间隙）→ 不节流（`released`，无窗口）。
  某端**没有任何规则** → 该端完全不节流。
* 配额是**滚动窗口**：判定时取回看区间
  `[max(ts - window_ns, effective_from_ns), ts]`（闭区间）。
  区间内已放行数 `< max_acks` → `released` 并占用一个槽位；否则 `throttled`。
* 被 `throttled` 的确认**不占槽位**。
* **分段隔离**：每条规则自持计数器。旧分段的窗口一旦判定完成，不会被后来才到的
  "延迟回执"重算——延迟回执按其事件时刻归入旧分段与旧窗口，绝不写入新分段。
* 两端计数器完全独立。

---

## 3. 输出

`check_compliance(events, config) -> ComplianceReport`

* `report.steps`：按 `(ts_ns, seq, event_id)` 顺序的 `StepResult`，字段：
  * `event_id`、`kind`、`party`（受影响的一方）、`ts_ns`、`state`、`correlation_id`；
  * `paired_event_id`：配对的对端事件（无则 `None`）；
  * `held`：是否曾因乱序被暂挂；
  * `quota_window`：命中/触发的滚动窗口 `QuotaWindow(rule_id, start_ns, end_ns)`；
  * `window_event_ids`：判定时该回看区间内**已放行**的事件（触发者本身不在其中）；
  * `note`：人类可读说明。
* `report.exhaustions`：每次配额耗尽一条 `WindowExhaustion`
  （`trigger_event_id`、`party`、`window`、`event_ids`），同一窗口被多次触发则逐条给出。
* `report.errors` / `report.is_compliant`：仅 `severity == "violation"` 的 `Finding`。
  违规码：
  * `confirm_release_blocked`：确认找不到有效对端请求（越界、跨端、超水位等）。
  * `quota_exceeded`：确认配对成功但命中窗口已满。
  * 信息级：`reordered_confirmation_held`（乱序确认被暂挂后成功配对）。孤立请求
    （`orphan`）仅在 `orphan_request_ids` 中体现，不算违规。
* `report.find(event_id)`、`report.findings_for(event_id)`、`report.has_error(event_id)`、
  `report.releases(party=None)`。
* `report.order`：实际评估顺序（事件 id 元组），可用于核对乱序/交错行为。

事件状态 `EventState`：
请求 `matched` / `orphan`；确认 `released` / `throttled` / `blocked`。

---

## 4. 公开 API

```python
from throttle_compliance import (
    Event, EventKind, Party, ThrottleRule, ComplianceConfig,
    check_compliance, ComplianceChecker,
    events_from_records, config_from_dict,
)

events = [
    Event("r0", EventKind.REQUEST, Party.CALLEE, 1_000_000_000, "c0", seq=1),
    Event("a0", EventKind.ACK,     Party.CALLER, 2_000_000_000, "c0", seq=2),
]
cfg = ComplianceConfig(
    rules_by_party={
        Party.CALLER: [ThrottleRule("r1", window_ns=10_000_000_000,
                                    max_acks=1, effective_from_ns=0)],
    },
    late_cap_ns=5_000_000_000,
)
report = check_compliance(events, cfg)
assert report.find("a0").state is EventState.RELEASED
```

`ComplianceChecker(config).run(events)` 等价且可复用。
JSON 适配：`events_from_records(list_of_dicts)`、`config_from_dict(dict)`；
序列化：`throttle_compliance.report.report_to_json(report)`。

模块布局：

| 文件 | 职责 |
| --- | --- |
| `throttle_compliance/model.py` | 数据类、校验、枚举 |
| `throttle_compliance/checker.py` | 配对 + 配额两阶段引擎 |
| `throttle_compliance/stream.py` | JSON 记录 → `Event` / `ComplianceConfig` |
| `throttle_compliance/report.py` | 报告 → JSON |
| `throttle_compliance/__main__.py` | 命令行入口 |

---

## 5. 运行方法

```bash
# 测试（在题面工作区根目录）
python3 -m unittest discover -s tests -v

# 命令行：读取 {"config": ..., "events": ...}，输出 JSON 报告
python3 -m throttle_compliance examples/maintenance_round.json

# 逐字运行 README §4 的公开 API 片段
python3 -m examples.readme_api_check
```

退出码：`0` 合规；`1` 存在违规（报告仍完整输出到 stdout）；`2` 输入非法。
输入结构见 `examples/maintenance_round.json`。

---

## 6. 验证范围（全部为本地合成数据、实测通过）

`python3 -m unittest discover -s tests -v` 共 **61** 个用例：

* `tests/test_pairing.py` — 顺序配对、迟到上限边界（正好等于 / 超出）、一请求一确认、
  孤立请求非违规；**同一关联号在两端各有一个请求**时不串号（含同端确认不能配自己的请求）、
  两端各自计费；**确认先于请求**的暂挂与水位边界（等于 / 超出）、暂挂期间穿插无关事件；
  输入乱序（10 组随机种子）结果完全一致；同一时间戳由 `seq` 定序。
* `tests/test_quota.py` — 配额内放行、窗口满则 `throttled`、窗口滑动释放槽位、
  回看闭区间（正好相隔一个窗口仍计数）、被节流的尝试不占槽、两端配额独立、
  单边维护只限制被配置一端、事件时刻落在所有分段外不节流；
  **分段切换清零配额**、**延迟回执按其事件时刻归入旧分段/旧窗口而不重算新窗口**、
  边界半开区间 `[from, to)`；窗口上下界钉死断言。
* `tests/test_scenario.py` — 一段完整"维护轮次"端到端场景：同关联号双向请求与确认、
  乱序确认（`held` 后放行）、分段切换、第三笔确认被节流；逐条断言受影响方、窗口、
  已纳入事件与违规清单；8 组随机打乱输入报告完全一致。
* `tests/test_stream_and_cli.py` — JSON 记录适配、报告序列化、CLI 退出码
  `0/1/2`、`--compact`。
* `tests/test_validation.py` — 重复事件 id、非 `Event`、非法类型/时间戳、规则重叠/
  开放结尾后续段/跨端重复规则 id、相邻规则合法、空流、无规则不节流等拒绝路径。

> 说明：以上结论均来自上述用例在本机的实际执行结果。未覆盖项（如超大规模性能、
> 真实通话数据、跨时区时钟漂移模型）不在本次实现与验证范围内。
