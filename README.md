# routepublish — 园区接驳车路线图发布库

把含内部保密库区的定向线路网络，折算成只含**公共站**的公开路线图，并对每种票类
自动回查：公开图上任意公共站之间的最短行程时间，必须与原始保密图在同一套
线路、上下客权限、票类边权和换乘表语义下的结果完全一致。

- 纯 Python 标准库实现，**Python 3.11.6** 实测；无第三方依赖、无联网、无安装。
- 输入：带方向与分钟数的线路段、上下客权限、票类（每段可限定可乘票类）、
  线路间换乘时间表。
- 输出：不透明的公开连接 ID（`PC0001`…）、公共站信息、首末线路标签、适用票类、
  安全的中文路径说明与 JSON 发布文档；内部站名/ID/原始边 ID 不会出现在任何公开产物中。

## 运行方法

在本仓库根目录（含 `routepublish/` 与 `tests/` 的目录）执行：

```bash
python3 -m unittest discover -s tests -v
```

内置离线演示（打印公开目录、每种票类的回查报告、隐私扫描与示例路径）：

```bash
python3 -m routepublish
```

## 快速开始

```python
import routepublish as rp

net = (
    rp.NetworkBuilder()
    .add_stop("GATE", "园区大门")          # 公共站（默认 public=True）
    .add_stop("TOWN", "访客中心")
    .add_internal_stop("DEPOT", "中心库区")  # 保密内部站
    .add_line("R1", "接驳一号线")
    .set_ticket_classes(["DAY"])
    # 定向线段：id / 线路 / 起点 / 终点 / 分钟 / 可乘票类
    .add_segment("edge-1", "R1", "GATE", "DEPOT", 4, ["DAY"])
    .add_segment("edge-2", "R1", "DEPOT", "TOWN", 6, ["DAY"])
    .set_transfer("R1", "R2", 5)          # 线路换乘时间表（有向）
    .set_permission("DEPOT", "R1", board=True, alight=True)
    .build()
)

publication = rp.publish_network(net)     # 收缩 + 建公开图 + 逐票回查 + 隐私扫描

print(publication.report.all_passed)      # True：每种票类全部公共站对一致
print(publication.privacy.ok)             # True：公开产物无保密 token

plan = publication.plan("DAY", "GATE", "TOWN")
print(plan.total_minutes)                 # 10
print(plan.description)                   # 只含公共站名、线路名、PC 连接 ID

doc = publication.public_document()       # 可 JSON 序列化的发布文档
```

也支持从普通 dict / JSON 兼容结构加载：

```python
net = rp.RouteNetwork.from_dict({
    "ticket_classes": ["STD", "VIP"],
    "stops":   [{"id": "P1", "name": "东门", "public": True},
                {"id": "I1", "name": "一号库区", "public": False}],
    "lines":   [{"id": "L1", "name": "1号线"}],
    "segments": [
        {"id": "E1", "line": "L1", "from": "P1", "to": "I1", "minutes": 4,
         "ticket_classes": ["STD", "VIP"]},
        {"id": "E2", "line": "L1", "from": "I1", "to": "P2", "minutes": 5},
    ],
    "permissions": [{"line": "L1", "stop": "P1", "board": True, "alight": True}],
    "transfer_times": {"L1->L2": 4},
    "default_transfer_minutes": 0,
})
```

## 公开 API

### 输入模型（`routepublish.model`）

| 名称 | 说明 |
| --- | --- |
| `Stop(id, name, public=True)` | 站点；`public=False` 为保密内部站，其 `id/name` 视为秘密 token。 |
| `Line(id, name=None)` | 线路；`display_name` 用于公开说明。 |
| `Segment(id, line_id, from_stop, to_stop, minutes, ticket_classes=frozenset())` | 有向线段；`ticket_classes` 为空表示适用网络内全部票类。 |
| `PermissionRule(stop_id, can_board, can_alight, line_id=None)` | 上下客权限；`line_id=None` 为该站对所有线路的默认规则。查找顺序：线路+站精确规则 → 站点默认 → 网络默认（均可上下）。 |
| `TransferTable(entries=None, default_minutes=0, symmetric=False)` | 有向线路对换乘时间；`minutes(a,b)`；同线恒为 0；支持 `{"A->B": n}` dict 解析与对称回退。 |
| `RouteNetwork` | 校验后的完整网络：`public_stops()/internal_stops()`、`board_allowed/alight_allowed`、`segments_at/segments_of_line`、`from_dict`。 |
| `NetworkBuilder` | 流式构造器：`add_stop/add_internal_stop/add_line/add_segment/set_permission/set_transfer/set_transfer_table/set_ticket_classes/build`。 |

数据校验失败抛 `RouteDataError`（汇总全部问题，如未知引用、负时间、重复 ID、未声明票类）。

### 原图路由器（对照基准）

- `OriginalNetwork(network)`
  - `shortest_times(ticket, source, initial_line=None) -> {public_stop_id: minutes | None}`
  - `all_public_times(ticket, initial_line=None)`：全部公共站对。
  - `shortest_path_events(...)`：内部诊断用，**可能引用保密站/边 ID，禁止用于发布**。

状态图语义：`("at", stop, last_line)`（在站、刚乘完某线）与 `("on", stop, line)`（在车上）。
上车与搭乘首段融合为一次转移，费用 = `换乘时间(last_line, line)` + 首段分钟数；
同线续乘只走线段；下车受 `alight` 权限约束（0 分钟）。这样换乘费每换一次线
恰好计一次，且不存在“上车即下车”的空转重置当前线路。

### 收缩与公开图

- `ConnectionBuilder(network).build() -> (list[PublicConnection], dict[conn_id, FragmentTrace])`
  或便捷函数 `build_connections(network)`。
- `PublicConnection(id, from_stop, to_stop, first_line, last_line, minutes, ticket_classes)`：
  - 一条连接表示一段**端点都是公共站、中间交换全部发生在内部**的真实旅程片段；
    片段时长已包含内部乘车与内部换乘时间；
  - `first_line/last_line` 是片段首末线路，供公开图在公共站链式接续时按换乘表计费；
  - `ticket_classes` 是可使用该片段的票类集合（同一 `(端点, 首末线, 时长)` 的不同票类候选合并）；
  - `id` 为按确定性顺序铸造的不透明 `PCxxxx`，不含任何内部信息。
  - **`from_stop == to_stop` 的折返环连接会被保留**（见下节）。
- `FragmentTrace`：仅内部审计（原始 `segment_ids` 与内部换乘点），不进入发布文档。
- `PublishedMap(network, connections)`
  - `shortest_times / all_public_times`（支持 `initial_line` 续乘种子）；
  - `plan(ticket, source, target, initial_line=None) -> RoutePlan | None`；
  - `plan_sequence(ticket, connection_ids, initial_line=None)`：按显式连接链装配路径
    （用于审计“折返环 + 换线”这类具体 itinerary）；
  - `connections_for(ticket)`、`connections_from(stop, ticket)`、`public_document()`。
- `RoutePlan`：`total_minutes`、`legs: tuple[Leg, ...]`、`description`（中文安全文本）、
  `to_public_dict(network)`（JSON 安全）。每个 `Leg` 带连接 ID、公共站名、首末线名、
  连接时长与该连接前的公共换乘分钟数。

### 发布、回查与隐私

- `publish_network(network, *, run_check=True, include_seeded=True, scan_plans=True) -> Publication`
- `Publication`：`.connections`、`.public_map`、`.report: VerificationReport`、
  `.privacy: PrivacyReport`、`.traces`、`.public_document()`、`.plan(...)`、
  `.public_plans()`、`.ensure_verified()`（不一致或泄密时抛异常）。
- `verify_equivalence(network, connections, *, ticket_classes=None, include_seeded=True) -> VerificationReport`
  - 对每个票类、每个公共源/目标，比较原图 oracle 与公开图的最短时间；
  - 默认还对每条线路作为 `initial_line` 的“到站续乘”种子做同样比较；
  - `report.all_passed`、`.total_comparisons`、`.ticket_checks`、`.mismatches()`、
    `.to_dict()`、`.raise_if_failed()`；单个不一致记为 `Mismatch`（含双方数值与种子）。
- 隐私：`scan_for_leaks(artifact, network)`、`assert_public_safe(...)`、
  `secret_tokens(network)`；扫描器递归遍历 dict/list/字符串/带 `to_public_dict` 的对象，
   token 集合 = 全部内部站 ID/名称 + 全部原始线段 ID。

## 等价性为什么成立（收缩约定）

1. 把原图旅程按“在公共站下车（进入 `at(public)` 状态）”切分成若干**片段**；
   每个片段的中间停靠与换线都在内部区域，由 `ConnectionBuilder` 在受限展开图上
   按票类求最短，凝结为一条 `PublicConnection`（含内部换乘时间与首末线标签）。
2. 公开图在公共站用 `(stop, last_line)` 状态链接连接：取首线为 `F` 的连接时，
   加收 `换乘表(last_line, F)`（旅程起点为 0、同线为 0），到达后状态为
   `(to_stop, last_line)`。这与原图在公共站的“下车→换乘→上车”逐边对应，
   片段内部的费用已整体计入连接时长。
3. 因此公开路径与原图路径一一对应且费用相同：任一公开路径可还原为等费原图路径
   （可靠性）；任一原图最短路径可在公共下车点切分并用不更贵的片段替换
   （完备性），故两边最短时间相等。`verify_equivalence` 对每种票类把这一性质
   作为自动回查实测执行，而不是仅靠论证。

### “经内部站折返同一公共站换线”

当一条线路从公共站 `P` 进入内部库区、绕经保密站后**回到同一公共站 `P`**
（如 `P → I1 → I2 → P`，环长 12 分钟），收缩会产生 `P → P` 的环连接
（`first_line=last_line=该线`，时长为环上分钟之和）。该连接不会被当作
“自环无用边”丢弃：它保留了“乘该线完成一次内部折返后仍以该线为当前线”的
标签状态；随后在 `P` 链接另一条线路的连接时，公开路由器按换乘表加收
`(环线, 主线)` 的换乘时间。测试 `test_03_contraction.ContractionLoopTests`
断言该环连接存在、时长/票类/审计轨迹正确，并用 `plan_sequence` 实测
`环 12 + 换乘 2 + 主线 7 = 21` 的链式费用；`test_02` 与 `test_05` 的
逐票回查（含以环线为 `initial_line` 的续乘种子）确认公开图与原图一致。

## 验证范围与实测证据

环境：macOS / Python **3.11.6**（`/usr/local/bin/python3`），仅用标准库。

执行 `python3 -m unittest discover -s tests -v` 的结果：

```
Ran 66 tests in ...s
OK
```

测试文件与覆盖：

| 测试文件 | 覆盖内容 |
| --- | --- |
| `tests/test_01_model.py` | 模型校验、重复 ID/未知引用/负时间/未声明票类、换乘表有向/对称/默认/解析、dict 加载、Builder 链式 API。 |
| `tests/test_02_oracle.py` | 手工算例的原图最短时间；票类隔离；续乘种子与换乘费；内部换乘计入；权限阻断下车；**换乘费不可被“上下车空转”规避的回归测试**。 |
| `tests/test_03_contraction.py` | 内部换乘折叠（17=2+5+6+4，首末线 L1/L2，审计轨迹）；**同公共站折返环连接保留（12 分钟、双票类标签）**；环+换线链费用 21；权限对目录的塑形（禁下/禁上/穿站续乘）；票类变体与合并标签；ID 不透明且不含秘密。 |
| `tests/test_04_public_router.py` | 公开图手工数值、Dijkstra 计划结构与换乘费、不可达 `None`、安全中文描述内容、JSON 可序列化、票类过滤、发布文档 schema。 |
| `tests/test_05_verify.py` | 5 个合成网络 × 每票类 × 全新+每线路种子 × 全部公共站对全部一致；报告 JSON；**负向控制**：篡改连接时长/清空目录/改坏时长时回查必须报出具体 `Mismatch` 并可抛 `VerificationError`。 |
| `tests/test_06_privacy.py` | 秘密 token 集合；发布文档与全部可达计划描述/字典均不含内部站名、ID、原始边 ID；扫描器能检出植入泄漏；审计轨迹允许含内部 ID 但不进公开文档；全部夹具全计划清洁。 |
| `tests/test_07_end_to_end.py` | `publish_network` 全流程（含 `ensure_verified`）、README 同款 Builder 流程、子进程运行 `python3 -m routepublish` 退出码 0 且输出 `ALL CHECKS PASSED`。 |
| `tests/test_08_randomized.py` | 固定种子 `20261205` 的 **200 个随机网络**（1–4 公共站、0–3 内部站、1–3 线路、0–12 段、含 0/小数分钟、随机票类子集、随机权限与换乘表）逐票+种子差分回查全部一致且文档无泄漏；另含零分钟链、单公共站无段、小数分钟边界。 |

内置合成夹具（`routepublish/synthetic.py`，全部为虚构数据）：

- `build_loop_transfer_network`：北门/中心广场 + 一号/二号库区，12 分钟同站折返环线与主线，
  `FULL/LOOP_ONLY` 两票类，有向换乘表；
- `build_internal_transfer_network`：两条线在“内部换乘场”换乘（费 6），折叠为 17 分钟连接；
- `build_permission_network`：禁上/禁下权限与穿站续乘；
- `build_ticket_network`：`STD/VIP` 票控边与公共站换乘（VIP 路径 7 分钟胜出，STD 直达 20）；
- `build_campus_network`：4 公共站 + 3 内部站 + 4 线路 + 双票类 + 内部/公共换乘 + 权限，
  回查规模 2 票类 × (1 全新 + 4 线路种子) × 16 站对 = **160 项比较全部一致**，
  隐私扫描 968 个字符串零泄漏（以 `python3 -m routepublish` 实测输出为准）。

开发过程中自动回查曾真实捕获一处状态建模缺陷：原图/片段搜索早期允许
“在某线状态下上车又立即下车”的空转，使 `last_line` 可经未设换乘费的线路对
被重置，从而绕过分线换乘费（票控夹具出现 oracle=6 vs 公开图=7、校园夹具多处
差一个换乘费）。将“上车”与“搭乘首段”融合为单次带换乘费用的转移后，
66 个测试与 200 个随机差分网络全部通过。这说明回查不是摆设：
`test_05` 的负向控制同样证明它能发现被篡改的公开图。

## 目录结构

```
routepublish/
  model.py        # Stop/Line/Segment/PermissionRule/RouteNetwork/NetworkBuilder
  transfer.py     # TransferTable
  oracle.py       # OriginalNetwork（原图展开状态 Dijkstra，对照基准）
  contraction.py  # ConnectionBuilder / PublicConnection / FragmentTrace
  public.py       # PublishedMap / RoutePlan / Leg（公开图路由与安全描述）
  verify.py       # verify_equivalence / VerificationReport / Mismatch
  privacy.py      # 秘密 token 收集与递归泄漏扫描
  publisher.py    # publish_network / Publication 编排
  synthetic.py    # 本地合成夹具
  __main__.py     # python3 -m routepublish 演示
tests/
  test_01_model.py … test_08_randomized.py
README.md
```

## 边界与非目标

- 时间按分钟数值处理（整数或 float）；Dijkstra 要求所有时间非负。
- 库不做实时时刻、班次容量、票价金额或路径枚举上限；只保证行程时间最短与发布脱敏。
- 内部审计轨迹（`Publication.traces`、`OriginalNetwork.shortest_path_events`）
  按设计可能包含保密标识，仅供库使用者内部核对；任何对外输出请使用
  `public_document()` / `RoutePlan.to_public_dict()` / `RoutePlan.description`，
  或先经 `scan_for_leaks` 检查。
- 本仓库不访问网络、不读取凭据、不安装依赖；所有验证均使用本地合成数据。
