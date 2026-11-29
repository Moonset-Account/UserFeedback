# spareparts_duty — 多站点共享冷备件值班计划验算

一个纯 Python 3.11 模块，用于验算多站点共享冷备件在服务窗口内的值班就绪情况。核心要解决的问题是：**运输中的备件会在两个区域台账里同时出现（一个记 "sent"、一个记 "received"），各自单独看都"够数"，合起来却把同一件备件重复计入。**

模块只做防御性验算：读取场景、判断覆盖、解释缺位与最早可恢复时刻，不生成任何调度指令或外部动作。

---

## 1. 公开 API

所有入口都在 `spareparts_duty` 包顶层导出。

| 名称 | 作用 |
| --- | --- |
| `verify(scenario, *, run_validation=True) -> VerificationReport` | 验算全部窗口，返回结构化报告 |
| `parts_on_hand_at(scenario, moment) -> dict[str, list[str]]` | 某时刻**真实立即可用**的备件（在途件不计入任何站点） |
| `ledger_claims_at(scenario, moment) -> dict[str, list[dict]]` | 某时刻各区域台账的**原始声明**（可能重复计入在途件） |
| `independent_coverage(scenario, window, area_id) -> int` | 某服务区若"无视其它服务区"能数到几件（上限为需求量） |
| `validate(scenario) -> None` | 结构校验，失败抛 `ScenarioError` |
| `load_scenario(path)` / `scenario_from_dict(dict)` | 从 JSON 构造 `Scenario` |
| `format_report(report) -> str` | 人类可读报告 |
| `availability_intervals(part, receipts)` | 某备件在各单位置的驻留区间（已裁到寿命区间） |
| `travel_hours(distance, speed)` / `distance_between(a, b)` | 时间/距离工具 |

### 数据模型（`spareparts_duty.model`）

- **`Site(site_id, region, x=0, y=0, is_depot=False)`** — 台账地点。
- **`Part(part_id, home_site, commissioned_at, lifetime_hours, part_class="default")`** — 物理备件；`expires_at() = commissioned_at + lifetime_hours`，可用条件为 `commissioned_at <= t < expires_at`。
- **`TransferReceipt(receipt_id, part_id, origin, destination, departed_at, effective_at, destination_ack_at=None)`** — 运输回执。`departed_at <= t < effective_at` 为在途；`destination_ack_at` 只表示目的台账提前"确认收到"，**不会**带来提前可用。
- **`BorrowLink(lender, borrower, max_lead_time=None, one_way=False)`** — 允许的临时借用关系；默认双向，`one_way=True` 时只有 `lender -> borrower`。
- **`Qualification(site_id, part_class, inspection_hours=0)`** — 检验资格；跨站供应时供方必须持有该 `part_class` 的资格，`inspection_hours` 计入提前期。
- **`ServiceArea(area_id, site_id, required_parts, support_radius, preparation_lead=0)`** — 服务区：明确的可支援半径与准备时限。
- **`ServiceWindow(window_id, start, end, area_ids)`** — 服务窗口 `[start, end)`。
- **`Scenario(sites, parts, receipts, borrow_links, areas, windows, qualifications=(), transport_speed=1.0)`** — 完整场景。

### 报告（`spareparts_duty.results`）

`VerificationReport.windows` 是按场景顺序排列的 `WindowReport`：

- `covered`, `total_required`, `total_covered`, `shortfall`
- `earliest_recoverable_at`：整个窗口**联合**可覆盖的最早时刻。已覆盖时为 `window.start`；未覆盖时为窗口内（`start < t < end`）最早能凑齐所有必需位的时刻；窗口内无解（例如所有路线都在 `end` 之后才就绪）为 `None`
- `areas`：每个 `AreaCoverage`
  - `required / covered / shortfall / missing_positions`
  - `assigned`：每个被占用的必需位对应的 `AssignedPart(part_id, supplier, lead_time, ready_at, via_borrow, area_id)`
  - `excluded`：未被采用的备件及稳定原因码 `reason` + 人类可读 `detail` + 可选 `earliest_ready`
  - `earliest_recoverable_at`：该服务区**单独**看的最早恢复时刻（仅作定位瓶颈的诊断；窗口级数值才考虑跨区共享）

原因码：`expires_before_window_end`、`leaves_before_window_end`、`no_supply_site`、`out_of_radius`、`no_borrow_link`、`no_qualification`、`not_ready_in_time`、`allocated_elsewhere`。

---

## 2. 判据（务必先读）

### 2.1 交接与可用性

一件备件在某时刻的位置由回执链推出：

1. 首次发运前：在 `home_site`，归该站，立即可用；
2. `departed_at <= t < effective_at`（在途）：**归属仍记在起点台账**（起点仍显示 `sent`），目的台账即使 `destination_ack_at <= t` 显示 `received`，也**不算**可用；两地都不可把它算作立即可用；
3. `t >= effective_at`：归属与位置都转到目的站。

`ledger_claims_at` 会如实展示"同一个 part_id 同时出现在两个台账"，`parts_on_hand_at` 则给出可用于排班的真实可用集合；两者在途期间必然不一致，这正是本模块要防的错误。窗口覆盖永远基于真实可用性。

### 2.2 窗口覆盖

一个备件能填充服务区在窗口 `[start, end)` 的一个必需位，当且仅当：

- 寿命覆盖整窗：`expires_at >= end`；
- 在判定时刻（默认 `window.start`）已能在区内就绪：
  - 本地驻留：该驻留区间开始时间 `<=` 判定时刻；
  - 跨站借用：`驻留开始 + ceil(距离/transport_speed) + area.preparation_lead + 检验小时数 <=` 判定时刻；
- 驻留/借用安排能维持到 `window.end`（若在该时点前被下一张回执调走，则该路线失效，原因码 `leaves_before_window_end`）。

跨站供应还必须同时满足：供方在 `support_radius` 内、存在允许的借用关系、供方持有对应 `part_class` 的 `Qualification`、且提前期不超过 `BorrowLink.max_lead_time`（若设置）。

### 2.3 联合而非逐区

同一窗口内所有服务区的必需位**一起**做二分图最大匹配：一件物理备件在一个窗口里最多填一个位。因此：

- 两个区域各自单看都能"借到"中心仓库同一件备件（`independent_coverage` 都为 1），联合验算只算 1 件，落选的一方会得到 `allocated_elsewhere`；
- 缺口与 `earliest_recoverable_at` 都按联合口径给出；`AreaCoverage.earliest_recoverable_at` 只是单区诊断。

窗口之间是独立的就绪快照，同一件备件可以在不相交（甚至相交）的多个窗口中分别被计入。这是"按窗口验算"的定义，不对跨窗口占用做累积。

### 2.4 结构校验

`validate` 会一次性汇总所有问题（用 `; ` 连接）：重复 id、悬空引用、回执链断裂（origin 与当前归属不符）、回执时间重叠、回执早于启用时间、`destination_ack_at` 不在 `[departed_at, effective_at]` 内等。

---

## 3. JSON 场景格式

```json
{
  "transport_speed": 1.0,
  "sites": [
    {"site_id": "depot", "region": "central", "x": 0, "y": 0, "is_depot": true},
    {"site_id": "north", "region": "north", "x": 0, "y": 1}
  ],
  "parts": [
    {"part_id": "SP-1", "home_site": "depot", "commissioned_at": 0,
     "lifetime_hours": 500, "part_class": "default"}
  ],
  "receipts": [
    {"receipt_id": "R1", "part_id": "SP-1", "origin": "depot",
     "destination": "north", "departed_at": 10, "effective_at": 20,
     "destination_ack_at": 12}
  ],
  "borrow_links": [
    {"lender": "depot", "borrower": "north", "max_lead_time": 10}
  ],
  "areas": [
    {"area_id": "area-north", "site_id": "north", "required_parts": 1,
     "support_radius": 3, "preparation_lead": 1}
  ],
  "windows": [
    {"window_id": "night", "start": 3, "end": 9, "area_ids": ["area-north"]}
  ],
  "qualifications": [
    {"site_id": "depot", "part_class": "default", "inspection_hours": 0}
  ]
}
```

必填列表：`sites`、`parts`、`receipts`、`borrow_links`、`areas`、`windows`；`qualifications` 与 `transport_speed` 可省。未知字段会直接报错（防止拼写错误悄悄改变语义）。

参考样例：`examples/dual_count.json`（两区重复计入同一中心备件）、`examples/transit_handover.json`（在途期间两本台账各执一词）。

---

## 4. 运行方法

无需安装任何依赖，在仓库根目录执行：

```bash
# 全部测试
python3 -m unittest discover -s tests -v

# 命令行验算
python3 -m spareparts_duty verify examples/dual_count.json        # 退出码 0=全覆盖 / 1=有缺口 / 2=用法或数据错误
python3 -m spareparts_duty verify examples/dual_count.json --json  # 机器可读输出
python3 -m spareparts_duty validate examples/dual_count.json
python3 -m spareparts_duty ledger examples/transit_handover.json --at 15

# 可执行示例：先展示"每区单看都够"，再展示联合缺口
python3 examples/dual_count_demo.py
```

---

## 5. 验证范围

`tests/` 下共 108 个用例，全部为本地合成数据，不联网、无外部依赖：

| 文件 | 覆盖内容 |
| --- | --- |
| `tests/test_positions.py` | 在途位置/归属、区间裁剪、在途件不计入任何站点 |
| `tests/test_coverage.py` | 本地与借用覆盖、半径/借用关系/资格/借用上限/准备时限、寿命边界、在途与 `ack` 语义、报告文本 |
| `tests/test_joint_ledger.py` | 两区各自"够数"但联合重复计入同一件；两件则可覆盖；`allocated_elsewhere` 归因；多必需位共享备件池；窗口间独立；在途双台账 |
| `tests/test_mutual_aid.py` | 服务区之间互借、互借不能重复计入同一件、互借也受准备时限/资格约束、两跳运输与中途中转两端皆空 |
| `tests/test_recovery_timing.py` | 交付恰在窗口结束/开始、联合恢复取最慢服务区、未来到达只给恢复时刻、窗口内调走导致无恢复、确定性与排序 |
| `tests/test_validation.py` | 模型字段约束、所有结构错误、多问题合并报错 |
| `tests/test_loader_cli.py` | JSON 装载往返、未知/缺失字段、非法 JSON、CLI 三态退出码与 JSON 输出 |
| `tests/test_properties.py` | 随机小场景与**穷举求解器**交叉验证覆盖数；分配单射性；联合覆盖不超过各区分计之和；已覆盖窗口的最早恢复时刻等于 `start`；随机时刻下台账声明与真实可用性的一致性 |

已实测：`python3 -m unittest discover -s tests -v` → `Ran 108 tests ... OK`（Python 3.11.6）。

已知边界（均已写入上述用例）：

- 覆盖判定是窗口开始时刻的就绪快照，不做窗口内的连续追踪；
- "窗口期间备件会被调走"按不可用处理，即使窗口结束前会回来；
- 窗口之间不复用占用，只做独立验算；
- 距离为抽象欧氏距离，运输时间向上取整到整小时；
- 本地驻留不要求本地检验资格（视为服务区自身具备基本保障能力）。

---

## 6. 目录结构

```
spareparts_duty/
  __init__.py      公开 API
  __main__.py      python3 -m spareparts_duty
  model.py         数据模型
  validation.py    结构校验
  positions.py     备件位置/归属/在途判定
  engine.py        窗口验算、路线枚举、二分图匹配、报告生成
  results.py       报告类型与文本渲染
  loader.py        JSON 装载
  cli.py           命令行
examples/          可运行示例与样例 JSON
tests/             unittest 用例与共享 fixture
```
