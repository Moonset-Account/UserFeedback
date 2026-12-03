# cycle_gc —— 可逐步驱动的跨服务循环回收模块

远程对象总线按引用计数释放对象，但两个服务互握回调时会形成引用环，
单纯的引用计数无法回收。本模块在本地用纯 Python（仅标准库，3.11.6）
实现一套**试删式（trial deletion）跨服务循环垃圾回收**，并把回收过程
拆成可逐步驱动的三个阶段，便于测试与与真实业务调度对接。

## 核心语义

1. **引用即持有**：有向边 `src -> dst` 表示 `src` 持有 `dst` 的一次引用。
2. **在途句柄仍算持有**：引用传递消息从发送到接收确认（ack）之间处于
   `IN_FLIGHT` 状态，发送方仍持有目标句柄，与根句柄、普通引用边同级保护。
   确认后在途持有物化为接收侧的普通引用边。
3. **试删先扣内部引用**：选定候选批后，先统计候选对象之间的内部入边，
   再标出仍承受外部持有的种子——保护源仅限三类：
   - 根句柄（`HoldSource.ROOT`）
   - 候选集合之外对象的引用边（`HoldSource.EXTERNAL_EDGE`）
   - 候选之外发送方的在途消息（`HoldSource.IN_FLIGHT`）
4. **保留闭包沿出边传播**：受保护对象发出的引用仍然真实存在，因此从
   种子沿候选内部出边 BFS，可达对象全部保留（证据记为
   `RETAINED_PEER`，含完整经由路径）；闭包之外的候选按无向内部边切成
   独立连通分量，每个封闭环一个分量。
5. **版本核对作废过期决定**：每个服务维护单调递增的引用版本号，增连、
   断连、根增删、消息发送/确认、对象释放都会推进相关服务版本。试删
   分析基于不可变快照；正式回收前逐分量核对相关服务的当前版本，任一
   变化即**整体作废该分量**，并辅以活图实时保护复核兜底。
6. **分量彼此独立**：同一批候选里的多个封闭环独立切分、独立核对、
   独立结论——一个环过期不连累同批其他环。

## 目录结构

```
cycle_gc/
  __init__.py    # 公开 API 汇总导出
  model.py       # ObjectId / Message / HoldSource / 结果与异常类型
  bus.py         # ReferenceBus：根、边、在途消息、服务引用版本
  collector.py   # CycleCollector / CollectionRound：试删与终判
tests/           # 39 个 unittest 用例（全部本地合成数据）
examples/
  smoke_demo.py  # 端到端冒烟演示（可 python3 -I 直接运行）
```

## 公开 API

### `ReferenceBus`（cycle_gc/bus.py）

| 方法 | 说明 |
| --- | --- |
| `register(obj, root=False)` | 注册对象，可选同时登记根句柄 |
| `add_root(obj)` / `drop_root(obj)` | 接回 / 摘除根句柄（环临时接回根走此接口） |
| `connect(src, dst)` / `disconnect(src, dst)` | 业务增连 / 断连；重复增连幂等，断不存在的边静默 |
| `send_message(mid, sender, target)` | 发送引用传递消息；同 `mid` 重传幂等，载荷不一致抛 `DuplicateMessageError` |
| `acknowledge(mid)` | 确认送达；在途持有转为 `sender -> target` 普通边，重复确认幂等 |
| `snapshot()` | 生成不可变 `BusSnapshot`（对象、根、边、反向边、在途/已确认消息、服务版本） |
| `version_of(service)` | 查询服务当前引用版本 |
| `release_objects(objs)` | 回收器专用，释放对象并清理相关边、根与消息 |

### `CycleCollector` / `CollectionRound`（cycle_gc/collector.py）

分步驱动（推荐用于需要在试删与终判之间插入业务动作的场景）：

```python
collector = CycleCollector(bus)
round_ = collector.start_round()      # 步骤1：拍快照，锁定服务版本
report = round_.analyze(candidates)   # 步骤2：试删，返回 TrialReport
result = round_.finalize()            # 步骤3：版本核对 + 活图复核 + 回收
```

一步到位：`collector.collect(candidates) -> CollectionResult`。

- `TrialReport`：`internal_holds`（扣减前内部计数）、`external_holds`
  （扣减后外部持有计数）、`retained`（保留证据）、`garbage_components`
  （独立封闭环分量）、`internal_adjacency`。
- `CollectionResult`：`reclaimed`（实际释放）、`retained`
  （`ObjectId -> RetentionInfo`，含每条 `RetentionChain` 的来源与经由
  路径）、`aborted`（作废分量及其变化服务与活图证据）、`versions_checked`。
- 轮次阶段机：`CREATED -> ANALYZED -> FINALIZED`，越序调用抛
  `RoundStateError`。

### 主要数据类型（cycle_gc/model.py）

`ObjectId(service, name)`（冻结可哈希）、`Message` / `MessageState`
（`IN_FLIGHT` / `ACKED`）、`HoldSource` 枚举、`RetentionChain` /
`RetentionInfo`、`CollectionResult` / `AbortedComponent`，以及异常基类
`CycleGCError` 与 `UnknownObjectError`、`DuplicateObjectError`、
`DuplicateMessageError`、`UnknownMessageError`、`RoundStateError`。

## 运行方法

```bash
# 完整测试套件（题面指定命令）
python3 -m unittest discover -s tests -v

# 端到端冒烟演示（隔离模式，不读取环境站点包）
python3 -I examples/smoke_demo.py
```

无第三方依赖，无需安装。

## 验证范围

全部测试使用本地合成数据，无网络、无真实目标、无外部依赖。39 个用例
分布如下：

- `tests/test_basics.py`（10）：双服务互握环回收、内部引用先扣减、
  根保护与闭包传播（含证据链路径）、外部边保护、三服务三环、部分候选、
  未知对象报错、轮次阶段机与轮次号、回收后边/根清理。
- `tests/test_inflight.py`（8）：在途消息保护目标、确认后持有物化与
  释放后回收、同 `mid` 重传幂等（不重复计数、不推进版本）、重传载荷
  冲突拒绝、重复确认幂等、未知消息报错、确认后迟到重传不回退在途状态、
  候选内部在途传递按内部持有处理。
- `tests/test_versions.py`（8）：试删期增连/断连/接回根作废、根先摘后
  接的过期判定、无变化时版本核对通过、无关服务变化不连累、试删期确认
  消息、作废后新轮重试成功。
- `tests/test_disjoint_cycles.py`（5）：同批双环切分、双环齐回收、
  一环受保护另一环回收、试删期只动一环时仅该环作废、共用服务的分量
  独立性、三环混合结局（保留/作废/回收各一）。
- `tests/test_edge_cases.py`（8）：空候选、无任何持有的孤立对象、
  无环 DAG 的外部边保护与撤离后回收、自环、环带尾部一起回收、保护
  严格沿出边传播（尾部受保护不反向保环）、回收清理相关消息。

### 关键设计取舍（实测依据）

- **版本号是快速判据，活图复核是兜底**：快照后才新注册的服务不在快照
  相关服务集合内，版本核对看不到它，但它对环内对象的新增边会推进被
  持有端服务的版本；同时终判的实时保护复核（`_live_protection_evidence`）
  会直接在活图上抓到新根、新外部边、新在途消息。对应实测：
  `test_connect_during_trial_aborts_reclaim`、
  `test_root_reconnected_during_trial_aborts`。
- **无关服务不进核对集合**：分量的相关服务只含成员所属服务、快照时刻
  的入边来源服务与在途消息涉及服务，避免无关变更误伤（实测：
  `test_mutation_on_unrelated_service_does_not_abort`）。
- **传播方向严格沿出边**：`a -> tail` 中 tail 受保护不会让 a 存活
  （实测：`test_tail_growing_external_edge_keeps_whole_closure`）。

## 安全说明

本模块只实现题面规定的防御性可达性判断与回收决策，不包含任何利用、
入侵、攻击或规避载荷；所有输入均为进程内本地对象，不发起任何网络
访问，不读取任何凭据。
