# 组播分发树回放实验台（`mcast_replay`）

用 Python 3.11 标准库实现的**确定性组播路由回放实验台**：按 `(源地址 S, 组地址 G)`
重放一棵源建立的组播分发树，保存上游反向路径入口、共享下游网段、监听者与剪枝计时器，
处理入组 / 退组 / 上游变更 / 剪枝覆盖（Prune Override）/ 嫁接（Graft）/ 带序号确认
（GraftAck），并输出每次**实际转发的端口**与全部**控制消息**轨迹。

本仓库不联网、不读取凭据、不安装任何第三方依赖；所有数据均为本地合成场景。

---

## 1. 题面要求与实现对应

| 题面要求 | 实现位置 / 行为 |
| --- | --- |
| 为每个源和组保存上游入口、共享下游网段、监听者、剪枝计时器 | `model.GroupState`（`upstream` / `segments[SegmentState]` / `listeners` / `prune_timer_id`、`prune_due` / `engine.timers`），状态键为 `(source, group)` |
| 处理入组、退组 | 事件 `add_listener` / `remove_listener`（别名 `join` / `leave`），更新监听者并驱动上游 `Join` / `Prune` |
| 处理上游变更 | 事件 `upstream_change`：切换当前 RPF 入口与邻居、`generation+1`、分配新序号并发出带序号 `Graft` |
| 剪枝覆盖 | 共享网段收到 `prune` 后启动覆盖计时器（`override_interval`，默认 2.5）；窗口内继续转发；收到 `prune_override` / 新成员入组 / 下游 `join` / `graft` 即撤销待剪枝动作；计时器到期才提交剪枝 |
| 嫁接及带序号确认 | 上游切换或剪枝后重入组发出 `Graft(seq)`；入站 `graft(seq)` 由本台回复 `GraftAck(seq)`；入站 `graft_ack(seq)` 按 `(seq, 邻居, 端口)` 三元组匹配 |
| 旧邻居的嫁接确认不得完成新邻居的请求 | `graft_ack_result` 记录 `matched/reason`；旧邻居旧序号只能完成旧请求，旧邻居携带新序号返回 `stale_neighbor` 被拒，新请求 `pending_seqs` 不受影响 |
| 包只从当前反向路径入口接收 | `data` 事件做 RPF 校验：`arrival_port != upstream.port` 即记 `drop/rpf_check_failed`，不产生任何转发 |
| 回放输入事件与报文，输出实际转发端口和控制消息 | `Trace.records`：`forward`（每个实际出端口一条）、`control`（`dir=in/out`）、`drop`、`observation`；支持文本与 JSONL 输出 |
| 复核同一时刻覆盖到期与新成员入组的两种明示先后次序 | `race_scenario("expiry_first")` 与 `race_scenario("join_first")` 两个场景仅交换 `t=10` 的两个事件；`tests/test_race_ordering.py` 还在两事件之间注入同刻数据包断言端口差异 |
| 两个源共用组地址的独立状态 | `two_sources_scenario()` + `tests/test_two_sources.py`：同组 `239.4.4.4`、源 `10.0.0.1/10.0.0.2` 的状态、计时器、转发列表、确认互不影响 |

---

## 2. 目录结构

```
.
├── mcast_replay/
│   ├── __init__.py      # 公开 API 导出
│   ├── model.py         # Topology / 状态数据类 / Trace / 常量 / 异常
│   ├── engine.py        # ReplayBench：事件分发、状态迁移、回放与 run_scenario
│   ├── scenarios.py     # 本地合成场景构建器（测试与 CLI 共用）
│   ├── cli.py           # `python -m mcast_replay` 命令行
│   └── __main__.py
├── examples/            # 可直接回放的合成场景 JSON（6 个）
│   ├── basic_tree.json
│   ├── override_revoke.json
│   ├── race_expiry_first.json
│   ├── race_join_first.json
│   ├── upstream_graft.json
│   └── two_sources.json
├── tests/               # unittest 测试（6 个文件，52 个用例）
│   ├── test_basic_replay.py
│   ├── test_override.py
│   ├── test_race_ordering.py
│   ├── test_graft_ack.py
│   ├── test_two_sources.py
│   └── test_scenario_cli.py
└── README.md
```

运行环境：macOS + Python 3.11.6（`python3 --version` 实测）。代码仅使用标准库
（`dataclasses`、`json`、`argparse`、`pathlib`、`unittest` 等），在 Python 3.11+ 即可运行。

---

## 3. 运行方法

### 3.1 运行全部测试（题面指定命令）

```bash
python3 -m unittest discover -s tests -v
```

实测结果（2026-12-02，Python 3.11.6）：

```
----------------------------------------------------------------------
Ran 52 tests in 0.574s

OK
```

退出码为 0；全部 52 个用例通过。

### 3.2 命令行回放

```bash
# 列出内置合成场景
python3 -m mcast_replay list

# 运行内置“共享网段剪枝覆盖”演示（文本轨迹）
python3 -m mcast_replay demo

# 运行任意内置场景（名称见 list）
python3 -m mcast_replay builtin race_join_first

# 回放 examples 下的 JSON 场景
python3 -m mcast_replay run examples/race_expiry_first.json
python3 -m mcast_replay run examples/upstream_graft.json --json   # 纯 JSONL
python3 -m mcast_replay run examples/two_sources.json --out /tmp/trace.jsonl
```

文本轨迹示例（`race_expiry_first` 的 `t=10` 关键段）：

```
[t=10.0] OBS prune_committed ... segment=lanA timer_id=ov:10.0.0.1|239.2.2.2|lanA prune_from=RA
[t=10.0] CONTROL out prune (10.0.0.1,239.2.2.2) port=u0 -> U1
[t=10.0] OBS listener_added ... listener=hNew listeners=[hNew]
[t=10.0] OBS segment_reactivated ... reason=new_member_after_commit
[t=10.0] CONTROL out graft (10.0.0.1,239.2.2.2) port=u0 -> U1 seq=1
[t=11.0] FORWARD pkt=race-p-after (10.0.0.1,239.2.2.2) ingress=u0 egress=d0 segment=lanA
```

---

## 4. 公开 API

### 4.1 场景入口

```python
from mcast_replay import run_scenario, load_scenario, ReplayResult

scenario = load_scenario("examples/race_join_first.json")  # dict
result: ReplayResult = run_scenario(scenario)              # 或 run_scenario({"topology": ..., "events": [...]})
trace = result.trace          # Trace
bench = result.bench          # ReplayBench，可继续 step / 检查状态
print(trace.to_text())        # 人类可读轨迹
print(trace.to_jsonl())       # JSON Lines
```

`run_scenario(scenario, override_interval=None)` 读取的场景结构：

```json
{
  "name": "optional",
  "override_interval": 8.0,
  "topology": {
    "ports":    [{"id": "u0", "segment": "uplink0"}, {"id": "d0", "segment": "lanA"}],
    "segments": [
      {"id": "uplink0", "port": "u0", "shared": false, "peers": ["U1"], "role": "upstream"},
      {"id": "lanA",    "port": "d0", "shared": true,  "peers": ["RA", "RB"], "role": "downstream"}
    ]
  },
  "initial_upstreams": [
    {"source": "10.0.0.1", "group": "239.2.2.2", "port": "u0", "neighbor": "U1"}
  ],
  "events": [ ... ]
}
```

- `segment.role`：`"upstream"` 表示朝向源的反向路径网段（其端口永不作为下游出端口）；
  `"downstream"`（默认）表示向接收者/下游路由器转发的网段。
- `segment.shared`：`true`（默认）为多访问共享网段，Prune 走覆盖计时；`false` 为点到点链路，
  Prune 立即生效。
- 拓扑引用一致性（端口↔网段、端口存在性）在构造时校验，违例抛 `ScenarioError`。

### 4.2 `ReplayBench`

```python
from mcast_replay import ReplayBench, Topology

bench = ReplayBench(Topology.from_dict(topo_dict), override_interval=2.5)
# 也可直接 ReplayBench(topo_dict)；topology 缺省为空拓扑。

bench.configure_upstream("10.0.0.1", "239.1.1.1", port="u0", neighbor="U1")  # 只配置 RPF，不发报文

new_records = bench.step(event_dict)   # 处理单个事件，返回本次新增的 trace 记录
trace = bench.replay(events, sort_by_time=False)   # 按列表顺序回放全部事件

bench.fire_timer("ov:10.0.0.1|239.1.1.1|lanA", t=10.0)  # 直接触发计时器回调

gs = bench.get_state("10.0.0.1", "239.1.1.1")  # GroupState（不存在会创建）
gs = bench.state("10.0.0.1", "239.1.1.1", create=False)
bench.states          # dict[(source, group)] -> GroupState
bench.timers          # dict[timer_id] -> TimerRecord
bench.trace           # Trace
```

### 4.3 输入事件（`events` 列表元素）

所有事件均为 dict，`t` 为模拟时间戳（数值；缺省沿用上一事件时间）。
**回放严格按列表顺序处理；`t` 相同的事件以列表先后为唯一全序**（仅当
`replay(..., sort_by_time=True)` 或场景 `sort_by_time: true` 时才按
`(t, order)` 排序）。这正是表达“同一时刻两种明示先后次序”的机制。

| `type` | 必需字段 | 可选字段 / 说明 |
| --- | --- | --- |
| `set_upstream` | `source`,`group`,`port`,`neighbor` | 配置当前 RPF 入口，不产生控制消息 |
| `upstream_change` | `source`,`group`,`port`,`neighbor` | 切换上游：`generation+1`、`seq=seq_next+1`，发出 `Graft(seq)` 到新邻居/新端口 |
| `add_listener`（别名 `join`） | `source`,`group`,`segment`,`listener` | 新增监听者；撤销该网段待剪枝计时；若已提交剪枝则重新激活；必要时向上游发 `Join` 或 `Graft` |
| `remove_listener`（别名 `leave`） | `source`,`group`,`segment`,`listener` | 删除监听者；无任何可转发下游网段时向上游发 `Prune` |
| `message` | `msg`（含 `kind`） | 入站控制报文，见 4.4 |
| `data` | `source`,`group`,`arrival_port` | 数据报文；`packet_id` 缺省自动生成；先 RPF 校验，再按资格向每个下游出端口各写一条 `forward` |
| `fire_timer` | `timer_id` | 触发计时器；已取消则记 `timer_fire_skipped`，已触发则记重复跳过 |

### 4.4 入站控制报文（`{"type":"message","msg":{...}}`）

`msg.kind` 取值：`join`、`leave`、`prune`、`prune_override`、`graft`、`graft_ack`。
公共字段：`source`、`group`（也可放在事件层）、`from`（邻居 id）；
`prune/join/leave/prune_override/graft` 还需 `segment`；`graft` 与 `graft_ack`
必须带整数 `seq`；`graft_ack` 可带 `port` 做入口核对。

处理要点：

- `prune`（共享网段）：从 `interested_peers` 移除该邻居、记入 `pruned_peers`，
  以确定性 id `ov:{source}|{group}|{segment}` 启动覆盖计时器，
  `due_at = t + override_interval`；重复 Prune 会重启窗口（旧计时器标记 canceled）。
- `prune_override`：把发送方加入 `interested_peers` 并撤销待剪枝动作。
- `graft`（下游路由器嫁接本台）：声明兴趣、撤销/恢复剪枝，并从该网段端口回发
  `GraftAck(seq)`（序号原样回显）。
- `graft_ack`：按 `(seq)` 查请求，再校验 `from == request.neighbor`
  （及可选 `port == request.port`）；成功才置 `acked`、清 `active_seq`，
  若为当前活动请求则上游相位回到 `joined`。拒绝原因：
  `unknown_seq` / `already_acked` / `missing_from` / `stale_neighbor` /
  `wrong_ingress`。

### 4.5 Trace 记录

`Trace.records` 为有序 dict 列表，每条含 `index`、`t`、`kind`。便捷属性：
`trace.forwards`、`trace.controls`、`trace.outgoing_controls`、`trace.drops`、
`trace.observations`，以及 `trace.of_kind(action=...)` / `to_jsonl()` / `to_text()`。

- `kind="forward"`：`packet, source, group, ingress, egress, segment, media`
  —— **每个实际转发的端口一条**。
- `kind="control"`：`dir="out"|"in"`、`msg`、`source,group,port,to,from,seq,segment`
  及附加字段。
- `kind="drop"`：`packet,source,group,port,reason,detail`
  （`no_state` / `no_upstream_ingress` / `rpf_check_failed`）。
- `kind="observation"`：关键状态迁移审计，`action` 包括
  `listener_added/removed`、`peer_join/leave`、`prune_armed`、`timer_canceled`、
  `prune_revoked`、`prune_committed`、`timer_fire_skipped`、`segment_reactivated`、
  `upstream_changed`、`upstream_graft`、`graft_ack_sent`、`graft_ack_result`、
  `forward_skipped`、`data_no_egress`、`upstream_configured` 等。

### 4.6 编程式构造场景

`mcast_replay.scenarios` 提供与 `examples/*.json` 同源的构建器：
`basic_scenario()`、`override_revoke_scenario()`、
`race_scenario("expiry_first"|"join_first")`、`graft_switch_scenario()`、
`two_sources_scenario()`、`demo_topology()`；包根也导出 `SCENARIO_BUILDERS`
与 `override_timer_id(source, group, segment)`。

最小示例——回放两种同刻次序并检查端口：

```python
from mcast_replay import run_scenario, race_scenario

for order in ("expiry_first", "join_first"):
    result = run_scenario(race_scenario(order))
    committed = any(r.get("action") == "prune_committed"
                    for r in result.trace.observations)
    print(order, "prune_committed =", committed,
          "final egress =", [r["egress"] for r in result.trace.forwards
                             if r["packet"] == "race-p-after"])
```

---

## 5. 关键语义约定（确定性规则）

1. **状态隔离**：所有运行时状态以 `(source, group)` 为键；同一组地址的不同源拥有
   独立的上游入口、网段状态、计时器 id（`ov:S|G|seg`）与 graft 序号表。
2. **同刻次序显式化**：时间戳只用于计时器到期值与轨迹标注；同一时刻事件的先后由
   输入列表顺序决定。竞赛场景把“到期回调”和“新成员入组”放在同一 `t=10`，
   仅交换顺序即可得到两条可复现轨迹。
3. **覆盖窗口内不阻断转发**：`prune` 只把网段置为 `pending_override`；
   转发资格为 `status != pruned` 且（有监听者/感兴趣邻居 **或** 覆盖计时 pending）。
   到期仍未被撤销才 `prune_committed`；此后该端口无转发，直到新的 join/override/graft
   重新激活。
4. **上游控制相位机**：`none → joined`（首个下游兴趣发 Join）；
   `joined/grafted → pruned`（无合格下游网段发 Prune）；
   `pruned → grafted`（兴趣恢复发带新序号 Graft）；上游变更总是发新序号 Graft。
5. **GraftAck 严格匹配**：确认完成请求必须同时命中序号、请求绑定的当前邻居与入口；
   旧邻居的迟到确认（无论旧序号还是冒用新序号）都不会清除新邻居的 pending 请求。
6. **RPF 单入口**：数据报文只在 `(S,G)` 当前 `upstream.port` 上被接受；
   其他入口一律 RPF 丢弃。上游切换后旧入口立即失效。
7. **纯本地、确定性**：没有真实网络收发、没有后台线程或墙钟计时器；计时器是否到期
   由 `fire_timer` 事件（或 `bench.fire_timer`）驱动，因此任意回放都可重复
   （测试对同一两种场景做了 JSONL 字节级一致性断言）。

---

## 6. 验证范围与实测证据

### 6.1 测试矩阵（`python3 -m unittest discover -s tests -v`，52 用例全部通过）

| 测试文件 | 覆盖的题面点 |
| --- | --- |
| `tests/test_basic_replay.py`（12） | 正常入组→逐端口转发；两下游网段；单网段退组后另一网段仍转发；全部退组触发上游 Prune；重入组 Graft+Ack 完成；RPF 错入口丢弃；未知状态/未配置上游丢弃；非法事件与拓扑引用抛 `ScenarioError`；`step` 增量记录 |
| `tests/test_override.py`（8） | 计时器按 `t+interval` 武装且 id 按 `(S,G,seg)` 命名；覆盖窗口内报文继续转发；`prune_override` 撤销待剪枝并取消计时器；到期回调在取消后记 `timer_fire_skipped`；共享网段到期提交并阻断端口、新成员恢复；点到点 Prune 立即提交、无计时器；重复 Prune 重启窗口（epoch/due 重算） |
| `tests/test_race_ordering.py`（7） | 两个场景事件列表仅交换 `t=10` 对；expiry-first 记录序 `prune_committed < listener_added < segment_reactivated < graft`，且上游 Prune 先于重连 Graft；join-first 记录序 `listener_added < timer_canceled < prune_revoked < timer_fire_skipped` 且 `t=10` 无任何外发控制、无 `prune_committed`；两序终态收敛；JSONL 确定性；**在两同刻事件之间注入数据报文**：到期先处理时间隙内报文无 `d0` 转发，入组先处理时间隙内报文仍转发 `d0` |
| `tests/test_graft_ack.py`（8） | 切换后 graft 序号与 `(seq,neighbor,port,generation)` 绑定；旧 U1 对 seq1 的确认只完成旧请求且 `pending=[2]/active=2`；旧邻居带 seq2 被 `stale_neighbor` 拒绝；新 U2 seq2 匹配完成；切换后旧入口数据 RPF 丢弃、新入口转发 `d0`；下游 Graft seq77 收到回 `GraftAck seq77`；干净切换下旧邻居冒用新序号拒绝；未知序号 `unknown_seq`；错误入口 `wrong_ingress` |
| `tests/test_two_sources.py`（7） | 同组两源恰有两个 `(S,G)` 状态与独立 RPF；计时器 id 互不串用且分别 fired；逐报文断言转发端口集合（含 S1 剪枝后无转发、S2 不受影响、S2 lanB 到期前后差异）；提交记录按 `(source,segment)` 精确归属；外发控制按源隔离（S1 join/prune/graft，S2 仅 join）；跨源 Ack 邻居错配拒绝、正确匹配完成；跨源 RPF 入口互斥 |
| `tests/test_scenario_cli.py`（10） | `examples/*.json` 全部可加载回放且记录可 JSON 序列化；两个 race 样例与 graft/two-sources 关键不变量；子进程实测 CLI `run`（文本/`--json` 纯 JSONL）、`demo`、`list`、`builtin`、缺失文件非零退出 |

### 6.2 本地合成数据

- `mcast_replay/scenarios.py` 中的构建器生成全部场景；`examples/*.json` 是其落盘副本，
  供 CLI 与文件级测试使用。拓扑为一台实验台路由器：上游 `u0↔U1`（uplink0，P2P）、
  `u1↔U2`（uplink1，P2P），共享下游网段 `lanA/d0`（邻居 RA、RB）与 `lanB/d1`（邻居 RC）。
- 所有“报文”均为合成 `data` 事件（自定义 `packet_id`，无真实负载/网络）。

### 6.3 复核方式与证据边界

- 上述结论均来自实际执行：测试命令真实运行，结果为 `Ran 52 tests ... OK`；
  CLI 子进程测试真实启动 `python -m mcast_replay`；关键轨迹经人工运行 `demo` /
  `builtin` / `run --json` 逐行核对。
- 本实验台是**题面规定的简化确定性状态机回放**，不是真实 PIM/IGMP 协议栈：
  不编码线上报文、不做组播路由表内核交互、不使用墙钟自动到期（计时器由回放事件驱动），
  也未实现 PIM-DM 完整的断言/Hello/状态刷新等机制；覆盖间隔等参数以场景配置为准。
  题面要求的防御性判断仅为输入校验与 RPF/序号匹配，不包含任何利用、攻击或规避载荷，
  也不存在联网行为。
