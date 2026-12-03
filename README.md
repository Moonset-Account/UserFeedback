# adj_sync — 可控时钟与消息次序的邻接同步实验台

一个纯 Python 标准库实现的链路状态通告（LSA）邻接同步模块。序号空间被刻意
压缩到 **0..7（每代 8 个序号）**，用于确定性地模拟序号耗尽、代际清除
（generation clear）与回卷后的陈旧确认交错。所有时间与消息投递都由测试/脚本
显式驱动，不依赖真实时钟、网络或第三方依赖。

- 运行环境：Python **3.11.6**（仅标准库：`dataclasses` / `hashlib` / `json` /
  `unittest` / `heapq` / `subprocess` 等）。
- 运行测试：

  ```bash
  python3 -m unittest discover -s tests -v
  ```

- 运行题面要求的端到端演示（打印完整事件时间线、22 项断言与各节点快照/路由）：

  ```bash
  python3 demo.py
  ```

## 题面语义与实现对应

| 题面要求 | 实现 |
| --- | --- |
| 序号缩到 0..7，模拟回卷 | `model.SEQ_MIN/SEQ_MAX/SEQ_SPACE`；每条通告带 `gen`（代）与 `seq`（0..7） |
| 可控时钟、可控消息次序 | `clock.ControlledClock`（整数 tick，显式 `advance/set`）；`bus.MessageBus` 按 `(deliver_at, enqueue_seq)` 排序，支持 `deliver(id)` 单条投递、`pump()`、延迟、链路 up/down、取消 |
| 通告由始发节点 + 链路编号标识 | 流键 `StreamKey = (origin, link_id)`，即 `Advertisement.key` |
| 正常更新递增 | `SyncNode.publish_origin` 依次分配 `seq=0..7`，每发一条 `seq_next += 1` |
| 用尽序号后发布本代清除记录 | 第 9 次更新（需要 seq 8）不回卷，而是生成 `ClearRecord(origin, link_id, gen)` 并进入 `clearing` 阶段 |
| 等当前已同步邻居都确认清除，再从下一代 0 开始 | 清除时对当时 `SYNCED` 的邻居建立 `ClearWait.awaiting`；每个确认必须精确匹配清除记录的 `(gen, digest)`；全部确认后 `generation_advanced`，`gen+1, seq_next=0` |
| 新接邻居先交换摘要，补齐清除水位和在用通告才参加转发 | 建邻后双向发 `Summary`（在用 `LsaRef` 列表 + `Watermark` 清除水位）；缺口发 `SyncRequest` 拉取全量；邻接状态 `EXCHANGING → SYNCED` 后 `_flood_lsa` 才会向其转发 |
| 确认指向代、序号、内容摘要 | `AckPayload.target` 为 `LsaRef(origin, link, gen, seq, digest)` 或 `ClearRef(origin, link, gen, digest)`；节点用 `sent` 台账校验完整三元组；身份已知但摘要不符记 `ack_digest_mismatch`，完全未知记 `invalid_ack` |
| 同代同序号内容有异只记录冲突，不扩散任一份 | `_ingest_ad` 检测到同 `(key,gen,seq)` 不同 digest 时生成 `ConflictRecord`，条目置 `CONFLICTED`（移出算路边），取消该副本已排队的洪泛消息，第二份不入 LSDB、不洪泛 |
| 返回每节点可用于算路的边和待同步条目 | `Lab.snapshot(name)` → `NodeSnapshot.edges`（`EdgeView`）与 `pending_sync`（`PendingItem` 列表）；`Lab.routes(name)` 用 Dijkstra 在这些边上算路 |
| 演示清除期间邻居掉线又回来、旧确认晚于下一代首份通告 | `adj_sync/scenario.py` 脚本化编排，`demo.py` 与 `tests/test_stale_ack_demo.py` 共用，断言事件序号顺序 |

### 关键设计决定（便于复核）

1. **代/序号命名空间按 `(始发节点, 链路编号)` 独立**，不是每节点一个全局序号
   空间——与题面“每项通告由始发节点和链路编号标识”一致。
2. **清除等待集合是动态的、按邻接 incarnation（连接纪元）记账**：清除
   发起时等待当时所有 `SYNCED` 邻居；邻居在清除期间掉线会从等待集合移除
   （`clear_wait_peer_lost`），其重连走全新摘要交换，靠清除水位收敛，而不是
   补确认旧清除。因此迟到的旧清除确认会被分类为 `stale_ack
   (clear-already-completed)`，不会重启清除或回退代际。若清除发起时没有任何
   已同步邻居，则空集合即时满足，孤立节点也能滚代（有测试）。
3. **清除发布时始发节点自身也推进水位并把该代条目移出路由视图**；接收方处理
   `ClearRecord` 时清除 `gen <= clear.gen` 的条目并设置水位。摘要中的
   `Watermark` 让错过清除记录本身的重连/新邻居也能“补齐清除水位”。
4. **ACK 是逐跳收据**：每个节点对自己实际发出的 LSA/Clear 建 `sent` 台账；
   ACK 必须与台账中的完整引用（含摘要）相等才入账。对历史代的合法 ACK 仍
   记录在 `ack_ledger`，但额外标记 `stale_ack(reason=old-generation-lsa)`。
5. **冲突检测点在安装/洪泛之前**；已排队但尚未投递的第一份洪泛副本会被
   `bus.cancel` 撤销。已经投递到下游的副本无法撤回（真实网络的固有性质），
   测试通过精确的消息次序证明检测节点不会继续扩散。
6. **算路边默认按点到点对称链路无向展开**（`Lab.routes(..., undirected=True)`，
   可用 `undirected=False` 取严格有向语义）；同步模块返回的 `EdgeView` 本身是
   通告的有向 `origin → peer` 记录，且只包含 `ACTIVE` 且 `up=True` 的条目。

## 目录结构

```
workspace/
├── README.md                 # 本文件
├── demo.py                   # 题面情景的可运行演示（打印时间线/断言/快照/路由）
├── adj_sync/                 # 库包（仅标准库）
│   ├── __init__.py           # 公开 API 导出
│   ├── model.py              # 数据模型、摘要算法、线上报文、事件/冲突记录
│   ├── clock.py              # ControlledClock
│   ├── bus.py                # MessageBus / MessageEnvelope（次序、延迟、链路、取消）
│   ├── node.py               # SyncNode：LSDB、邻接 FSM、清除流程、摘要/请求、ACK、冲突
│   ├── lab.py                # Lab 编排、NodeSnapshot/EdgeView/PendingItem、快照与路由入口
│   ├── routing.py            # Dijkstra SPF
│   └── scenario.py           # 必需的陈旧确认情景（build_stale_ack_demo / run_*）
└── tests/
    ├── test_clock_bus.py           # 时钟与消息总线边界
    ├── test_basic_sync.py          # 正常更新、0..7 递增、洪泛、ACK 校验、摘要、SPF、断边
    ├── test_generation_clear.py    # 耗尽/清除/确认门控/水位/伪造确认/掉线/空集
    ├── test_new_neighbor.py        # 新邻居摘要、水位补齐、转发门控、重连 incarnation
    ├── test_conflict.py            # 同代同序号异内容冲突与不扩散
    └── test_stale_ack_demo.py      # 题面端到端情景断言 + demo.py 子进程验证
```

## 公开 API 速览

```python
from adj_sync import Lab, ControlledClock

lab = Lab()                      # 内含 ControlledClock 与 MessageBus
A = lab.add_node("A")
B = lab.add_node("B")
lab.add_link("A", "B", metric=10)
lab.connect("A", "B")            # 双向交换 Summary，收敛后邻接为 SYNCED
lab.pump_until_idle()            # 按确定性次序投递所有到期消息

# 始发节点 A 为流 (A, "L1") 发布更新；seq 自动 0..7 递增。
ad, clear = lab.publish_update("A", "L1", peer="B", metric=3)
# 前 8 次返回 Advertisement(gen=0, seq=0..7)；第 9 次返回 ClearRecord(gen=0)。

lab.pump_until_idle()            # 洪泛、ACK、（若确认齐全）滚代都在此驱动

snap = lab.snapshot("B")
snap.edges        # list[EdgeView]：当前可用于算路的边（ACTIVE 且 up）
snap.pending_sync # list[PendingItem]：待同步条目及原因
snap.watermarks   # {(origin, link_id): cleared_gen}
snap.conflicts    # list[ConflictRecord]
snap.stale_acks   # list[AckNotice]

rt = lab.routes("B")             # Dijkstra；rt.dist / rt.next_hop / rt.path
```

精细控制消息次序：

```python
from adj_sync import Lab
from adj_sync.model import LsaMessage

lab = Lab()
lab.add_node("A"); lab.add_node("B")
lab.add_link("A", "B")
lab.connect("A", "B")
lab.pump_until_idle()
lab.publish_update("A", "L1", peer="B", metric=1)
lab.pump_until_idle()

env = lab.bus.find(src="A", dst="B", payload_type=LsaMessage,
                   predicate=lambda e: e.payload.ad.seq == 0)
# ... 先去做掉线/重连等编排 ...
lab.deliver(env.id)              # 只投递指定信封（脚本化释放旧确认）
lab.disconnect("A", "B")        # 链路 down，该链路上未投递消息保持 pending
lab.reconnect("A", "B")         # 新 incarnation，重新摘要交换
lab.advance_clock(5)             # 推进逻辑时钟；带 delay 的消息按 deliver_at 到期
lab.pump(max_messages=1)         # 每次最多投递一条
```

`PendingItem.kind` 取值：`adjacency_exchanging`（摘要/追平未完成）、
`sync_request_outstanding`（已发请求等待引用）、`clear_confirm_wait`
（始发方等待清除确认，`detail` 含 `awaiting/confirmed`）、
`conflict_quarantine`（冲突隔离）、`ack_in_flight`（ACK 已发未投递）。

冲突与陈旧确认的程序化检查：

```python
A.conflicts        # ConflictRecord(key, gen, seq, first_digest, second_digest, ...)
A.stale_acks       # AckNotice(peer, target, reason, tick)
A.invalid_acks     # 引用不在 sent 台账
A.mismatched_acks  # 同身份但 digest 不符
lab.event_log      # 全局有序 Event(seq, tick, kind, node, detail)
lab.event_index("stale_ack", peer="B", reason="clear-already-completed")
```

运行题面情景并拿到可断言报告：

```python
from adj_sync import build_stale_ack_demo
report = build_stale_ack_demo()
assert report.all_passed
print(report.transcript())      # 或直接 python3 demo.py
```

## 验证范围与实测证据

以下结果均来自本工作区的实际执行（Python 3.11.6，macOS；未联网、未安装任何
依赖）：

1. `python3 -m unittest discover -s tests -v`：**Ran 36 tests … OK**，
   6 个测试模块全部通过（本次会话中反复执行，修复 4 处测试脚本自身问题后全绿；
   最近一次完整运行输出结尾为 `Ran 36 tests in ~0.11s / OK`）。
2. `python3 demo.py`：进程退出码 **0**，结尾打印 `RESULT: ALL CHECKS PASSED`；
   情景报告含 **22 项断言全部 PASS**，关键事件序号实测为
   `clear_published=120 < b_disconnect=125 < b_reconnect=129 <
   generation_advanced=145 < gen1_first_ad_published=146 <
   stale_clear_ack=157 < stale_lsa_ack=160`（序号随运行内消息计数确定性变化，
   相对顺序由 `test_required_ordering_is_actually_observed` 断言）。
3. `tests/test_stale_ack_demo.py::test_demo_script_runs_as_subprocess`
   以 `python3 -I demo.py` 子进程方式执行并断言退出码 0 与
   `ALL CHECKS PASSED`（使用 `-I` 隔离环境）。
4. 情景构建连续执行 **20 次**，22 项检查与“下一代首通告早于旧清除确认”的顺序
   断言每次都通过，确认脚本确定性。

测试覆盖的正常场景与边界/交错：

- 时钟单调、延迟到期排序、链路 down 阻塞与恢复、取消消息、重复/未知投递报错；
- 8 条更新恰好使用 seq 0..7、摘要随内容/代/序号变化、三节点两跳洪泛与转发；
- ACK 完整三元组校验：未知引用 → `invalid_ack`，同身份错摘要 →
  `ack_digest_mismatch` 且不入账；通告自身摘要自检失败被丢弃；
- SPF 最短路径（含等价路径按节点名稳定决胜）、`up=False` 更新使边移出算路集；
- 第 9 次更新触发 g0 清除；清除期间拒绝新更新；必须 B/C 确认齐全才进 g1s0；
- 清除在接收方 purge 旧代并置水位；水位之后到达的 g0 通告记
  `stale_ad_after_clear` 且不重装；伪造清除 ACK 摘要不构成确认；
- 清除期间邻居掉线 → 移出等待集，剩余邻居确认后照常滚代；无邻居时空集即时完成；
- 全新邻居在 g1 已发布后加入：经 Summary 拿到水位 g0 与 g1s0 在用量，且从未
  收到过 ClearMessage；摘要水位可本地清除预置旧代条目；
- `EXCHANGING` 期间发布的更新不被洪泛，同步边界重发摘要后经请求补齐，
  `SYNCED` 后的更新直接洪泛；重连产生新 incarnation 并收敛、无冲突；
- 两份同 `(origin,link,gen,seq)` 不同内容：冲突记录、隔离、边消失、排队洪泛
  被撤销、下游零接收、其他流不受影响；完全相同副本按重复处理不冲突；
  摘要摘要分歧 → 请求全量 → 冲突路径；
- 题面头条交错情景的完整编排与最终快照/路由（B→A→C 代价 105 等）。

未覆盖/有意不做：真实套接字与网络行为、持久化、多区域/分层路由、鉴权与加密
（题面只要求防御性的引用/摘要/冲突判断，未实现也不包含任何利用或攻击载荷）。
所有“注入”仅为本地合成消息与直接函数调用，数据均为内存合成数据。
