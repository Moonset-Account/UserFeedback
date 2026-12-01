# set_reconcile — 两台消息代理的集合对账模块

用 Python 3.11（仅标准库）实现题面描述的**分桶 + 三格 XOR 摘要 + 剥离解码 + 桶级清单复核 + 选择性明细兜底 + 轮次检查点**集合对账协议。两台消息代理在同一投递轮中核对已确认消息编号：平常只交换与编号集合大小无关的固定大小摘要；剥离不出或桶摘要不合时，才向有关桶请求精确明细；旧轮的延迟补查回包在检查点支持下仍能得到与明细集合完全相同的最终增减项。

## 1. 题面要求 → 实现对照

| 题面要求 | 实现位置与机制 |
| --- | --- |
| 编号先按已知规则分桶 | `config.py`：`ModuloBucketRule`（默认 `(id+salt) mod n`）、`HashBucketRule`；可注入自定义 `BucketRule`。`celltable.group_candidates` 把本轮有限候选集合按桶排序分组 |
| 三个格都在该编号所属桶内 | 每个桶拥有独立的 `cells_per_bucket` 个格；映射返回的格下标是**桶内下标**，配置构造时探测/校验全部落在 `[0, cells_per_bucket)` |
| 每个不同编号按给定映射写入三个不同格 | `config.py`：`HashThreeCellMapping`（默认，三路独立 SplitMix 并保证三格互异）、`ConstantThreeCellMapping`（测试用）、`ExplicitThreeCellMapping`（“给定映射”，`id -> (c1,c2,c3)`）。`Cell` 为 `count / id_xor / check_xor` 三元组，重复编号自动去重 |
| 格中维护计数、编号异或、独立校验值异或 | `celltable.Cell`；校验值由 `hashing.default_check` 用独立域种子的 SplitMix64 生成（也可注入 `check_fn`） |
| 两个摘要相减 | `decoder.subtract_cells`：计数整数相减，两个 XOR 字段做 XOR（公共编号自然抵消），得到 `DeltaCell` 表 |
| 从 count=±1 且编号、校验均吻合的格剥离单个差异 | `decoder.decode_bucket`：仅当 `count∈{+1,-1}`、`id_xor` 本身是本桶候选编号、剥离格属于该编号的三个映射格、`check_xor==check(id)` 时才剥离；方向 `+1`=本地独有，`-1`=对端独有 |
| 剥离后把影响从其他格扣掉 | 剥离后对该编号的全部三个映射格执行 `DeltaCell.apply_item(id, check, side)`（计数 `count -= side`，两个 XOR 再异或该编号/校验），然后从头重扫 |
| 同一编号可能从不同格出现，只能暂记一次 | `decoder.ProvisionalBook` 以编号为键，重复出现只保留一条记录并登记 `duplicate_appearances`；同编号方向矛盾抛 `ProvisionalConflict` 并转明细兜底 |
| 每桶另有在本轮有限候选集合上唯一的清单摘要，格表归零后对照 | `digest.ListDigest` 是候选有序表上的**成员位向量**（每个子集对应唯一 mask，构造上无碰撞），附 SHA-256 标签；`decoder.review_bucket` 在剥离至全零后，用“本地桶集合 ± 暂记项”重建对端清单并与收到的摘要做**精确 mask 比对** |
| 无法继续，或桶摘要与暂记结果不合，仅向有关桶请求明细 | 解码 `stalled/conflict` 或复核 `digest_mismatch` 的桶标记 `needs_details`；`ReconciliationEndpoint.create_detail_request(rid, buckets=None)` 默认只收集这些桶；`DetailRequest/Response` 携带 `round_id + request_id + 桶号` |
| 桶级复核前不得把候选剥离项当成已证实 | 剥离结果只存在于 `BucketRuntime.provisional`；只有复核 `ok`（`STATUS_VERIFIED`）或明细应用（`STATUS_DETAILS_APPLIED`）后，`RoundSession.maybe_finalize` 才生成 `FinalDiff`；未完成时 `final_result()` 抛 `RoundNotFinalizedError` |
| 轮次标识与检查点；旧轮补查回包仍得到与明细集合相同的最终增减项 | `round_id.RoundId`（`R<8位单调序号>-<32hex nonce>`，可排序、可解析）；`checkpoint.RoundCheckpoint` + `MemoryCheckpointStore` / `JsonCheckpointStore`（临时文件 + `os.replace` 原子写，保留全部轮次）。`ReconciliationEndpoint.receive_detail_response` 按 `(round_id, request_id)` 关联，旧轮状态可从 JSON 检查点重载；重复回包幂等 |
| 固定大小摘要 | `codec.py` 紧凑二进制布局（magic/版本/轮次/配置指纹/每桶定长格记录 + 定宽候选位向量）；同一轮配置与候选名册下，编码长度与实际确认编号数量无关（有测试断言） |

## 2. 目录结构

```
workspace/
├── README.md                  # 本文件
├── reconcile.py               # 顶层兼容入口（re-export set_reconcile 公共 API）
├── set_reconcile/             # 核心包（纯标准库）
│   ├── __init__.py            # 公共 API 汇总导出
│   ├── errors.py              # 异常类型
│   ├── hashing.py             # SplitMix64、独立校验值、规范化 JSON
│   ├── round_id.py            # RoundId 轮次标识
│   ├── config.py              # ReconcileConfig、分桶规则、三格映射
│   ├── digest.py              # ListDigest 候选集唯一清单摘要
│   ├── celltable.py           # Cell/DeltaCell、格表与摘要构建
│   ├── messages.py            # SummaryMessage / DetailRequest / DetailResponse
│   ├── codec.py               # 固定布局二进制编解码
│   ├── decoder.py             # 相减、剥离、暂记簿、桶级复核、精确差集
│   ├── checkpoint.py          # RoundCheckpoint 与内存/JSON 存储
│   ├── session.py             # RoundSession 编排、ReconcileReport、FinalDiff
│   └── endpoint.py            # ReconciliationEndpoint 门面 + reconcile_sets
├── examples/
│   └── demo.py                # 本地合成数据演示（正常/选择性兜底/旧轮延迟回包）
└── tests/                     # 50 个 unittest 用例（test_01..test_05）
```

## 3. 运行方法

环境：Python 3.11.6（开发与实测版本），**无第三方依赖、不联网**。

```bash
# 在工作区根目录运行全部测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 简要输出
python3 -m unittest discover -s tests

# 本地合成数据端到端演示（会在临时目录写 JSON 检查点）
python3 examples/demo.py

# 语法编译检查
python3 -m compileall -q set_reconcile reconcile.py examples tests
```

测试文件自带工作区根路径引导，从其他目录或 `python3 -I`（隔离模式）运行也可导入本包。

## 4. 公开 API

### 4.1 推荐的双方协议用法

```python
from set_reconcile import (
    ReconcileConfig, ReconciliationEndpoint,
    MemoryCheckpointStore, JsonCheckpointStore, RoundId,
)

# 双方必须使用同一配置（摘要中携带 16 位配置指纹，不一致会直接报错）
config = ReconcileConfig(num_buckets=8, cells_per_bucket=12)
candidates = list(range(1000))          # 本轮有限候选集合（双方共享的编号名册）

A = ReconciliationEndpoint("broker-A", config, MemoryCheckpointStore())
B = ReconciliationEndpoint("broker-B", config, MemoryCheckpointStore())
rid = str(RoundId.create(1))           # R00000001-<32 hex nonce>

A.open_round(round_id=rid, candidates=candidates, local_confirmed={1, 2, 3, 100})
B.open_round(round_id=rid, candidates=candidates, local_confirmed={2, 3, 4, 101})

# 1) 平常只交换固定大小摘要（可 .to_bytes() 后走任意传输；对端 SummaryMessage.from_bytes）
report = A.receive_summary(rid, B.build_summary(rid))

# 2) 全部桶复核通过 -> 直接取最终增减项；否则只对有关桶请求明细
if report.buckets_needing_details():
    req = A.create_detail_request(rid)          # buckets 仅含 needs_details 的桶
    resp = B.answer_detail_request(req)        # B 从自己的检查点/会话取精确清单
    final = A.receive_detail_response(resp)      # 关联 round_id+request_id，幂等
else:
    final = A.final_result(rid)

print(sorted(final.local_only))   # 本地已确认、对端缺失（剥离方向 +1）
print(sorted(final.peer_only))    # 对端已确认、本地缺失（剥离方向 -1）
print(final.sources)              # 每个桶最终来自 "summary_review" 还是 "details"
```

需要跨进程/重启保留旧轮时，把 `MemoryCheckpointStore()` 换成
`JsonCheckpointStore("/path/to/checkpoints.json")`；重启后用同一路径新建
`ReconciliationEndpoint` 即可 `receive_detail_response(旧轮回包)`。

### 4.2 一键进程内参考驱动

```python
from set_reconcile import reconcile_sets

out = reconcile_sets(
    local_ids={1, 2, 3},
    peer_ids={2, 3, 4},
    candidates=[1, 2, 3, 4],   # 可省略，默认取两侧并集
    config=ReconcileConfig(num_buckets=2, cells_per_bucket=8),
)
out.result.local_only     # frozenset({1})
out.result.peer_only      # frozenset({4})
out.used_details          # 剥离+复核是否未能覆盖、是否走了明细兜底
out.detail_buckets        # 实际请求明细的桶
out.report                # 每桶 BucketReport(status/reason/provisional/review_ok)
```

该驱动内部仍走完整的“双端点 → 摘要 → 相减剥离 → 复核 → 选择性明细”流程，
因此其结果与真实协议一致；它同时是测试中的 oracle 驱动。

### 4.3 主要符号

| 符号 | 说明 |
| --- | --- |
| `ReconcileConfig(num_buckets, cells_per_bucket, check_seed, bucket_rule=..., cell_mapping=...)` | 共享配置；`.fingerprint()`、`.check_value(id)`、`.to_dict()/from_dict()` |
| `ModuloBucketRule` / `HashBucketRule` | 内置分桶规则（均实现 `bucket_for(id)`） |
| `HashThreeCellMapping` / `ConstantThreeCellMapping` / `ExplicitThreeCellMapping` | 三格映射；也可传入任何实现 `cells_for(bucket, id) -> (c0,c1,c2)` 的对象 |
| `Cell(count, id_xor, check_xor)` / `DeltaCell` | 格状态与相减后的增量格（`apply_item` 扣减影响、`is_zero`） |
| `ListDigest` | 候选集合上的唯一位向量清单摘要：`of_ids(...)`、`bitset_bytes()`、`tag()`、`matches()` |
| `SummaryMessage` / `BucketSummary` | 固定大小摘要消息；`to_bytes()/from_bytes()` 为定长二进制编解码，`to_dict()/from_dict()` 为 JSON |
| `DetailRequest(round_id, request_id, buckets)` / `DetailResponse(round_id, request_id, buckets)` | 明细兜底消息 |
| `subtract_cells` / `decode_bucket` / `ProvisionalBook` / `review_bucket` / `exact_bucket_diff` | 纯函数式核心算法，可单独调用与测试 |
| `RoundId.create(seq, nonce=...)` / `RoundId(value)` | 轮次标识（字符串形态 `R%08d-<32hex>`，可比较先后） |
| `RoundCheckpoint` / `MemoryCheckpointStore` / `JsonCheckpointStore` | 检查点记录与存储；阶段常量 `PHASE_INIT/PEELED/AWAIT_DETAILS/.../FINALIZED` |
| `ReconciliationEndpoint` | Broker 侧门面：`open_round / build_summary / receive_summary / create_detail_request / answer_detail_request / receive_detail_response / final_result / get_round / list_rounds` |
| `FinalDiff(round_id, local_only, peer_only, by_bucket, sources)` | 最终增减项；`as_dict()` 可序列化 |
| 异常 | `ReconcileError` 及 `ConfigError / CodecError / CheckpointError / UnknownRoundError / RoundNotFinalizedError / DetailProtocolError / ProvisionalConflict` |

方向约定（全模块一致）：`delta = 本地摘要 − 对端摘要`；剥离方向 `+1` 表示该编号
**本地独有**（计入 `FinalDiff.local_only`，即对端需要补上的增加项），
`-1` 表示**对端独有**（计入 `peer_only`）。

## 5. 协议流程小结

1. **开局**：双方约定 `ReconcileConfig` 与本轮有限候选名册（每个编号都属于且只属于一个桶），各自以已确认集合开轮并写检查点。
2. **摘要交换**：每桶构建定长格表（每编号写入三个互异格，累加计数/编号 XOR/校验 XOR）与候选位向量清单摘要；消息带轮次标识与配置指纹。
3. **相减剥离**：逐格相减得到增量表；反复寻找满足四项吻合条件的格，剥离暂记并从三格扣减影响，同编号只暂记一次。
4. **桶级复核门控**：表归零后，用暂记方向重建对端桶清单，与对端 `ListDigest` 做精确比较。通过 → 该桶候选项转为已证实；未归零（停滞/冲突）或摘要不合 → 该桶进入 `needs_details`。
5. **选择性明细**：仅对 `needs_details` 的桶发 `DetailRequest`；对端用检查点中的精确桶清单回复；请求方按 `(round_id, request_id)` 关联并做精确差集，取代该桶暂记结果。
6. **最终化**：所有桶均为 `verified` 或 `details_applied` 后，合并各桶结果生成 `FinalDiff` 并把轮次检查点置为 `finalized`。
7. **旧轮回包**：检查点保留每个轮次的状态与未决请求；即使双方已进入更新轮次、甚至进程重启，旧轮 `DetailResponse` 仍被正确关联、应用并产出与直接明细集合相同的增减项；重复回包幂等；未知轮次/未知请求号抛明确异常。

## 6. 验证范围与实测证据

以下均为本工作区实际执行结果（环境：macOS Darwin 27.0.0，Python 3.11.6）：

- `python3 -m unittest discover -s tests -v` → **Ran 50 tests … OK**（退出码 0）。
- `python3 -m unittest discover -s tests`（非 verbose）→ **Ran 50 tests … OK**。
- `python3 -I -m unittest discover -s tests`（隔离模式）→ **Ran 50 tests … OK**。
- `python3 -m compileall -q set_reconcile reconcile.py examples tests` → `COMPILE_OK`。
- `python3 examples/demo.py` → 三个场景全部断言通过；其中场景 1 实测同一轮配置下摘要编码长度 **1041 字节**，且确认编号从 9 个增至 80 个时长度不变；场景 2 桶 0 停滞、桶 1 复核通过，明细请求仅含 `[0]`；场景 3 完成“R1 停滞→请求→R2 摘要完成→A 从 JSON 检查点重启→投递 R1 旧回包”，磁盘检查点中两轮均为 `finalized`，R1 最终 `local_only={2,4}`、`peer_only={6}`，与 `exact_bucket_diff({2,4}, [6])` 完全一致，重复投递幂等。

测试文件与覆盖点：

| 文件 | 用例数 | 覆盖内容 |
| --- | --- | --- |
| `tests/test_01_foundation.py` | 15 | `RoundId` 格式/排序/非法值；配置指纹稳定性；两种分桶规则分区；哈希三格映射在多种格数/编号下互异且不越界；常量/显式映射；配置校验与 JSON 往返；校验值确定性/有界/独立性；`ListDigest` 对 4 个候选的**全部 16 个子集**逐一枚举验证 mask 唯一与位向量往返；顶层 `reconcile`  shim |
| `tests/test_02_codec.py` | 6 | 每编号恰好写入 3 格、重复输入去重、手工聚合值；二进制编解码全字段往返；**固定大小与确认基数无关**并与尺寸公式一致；消息 JSON 往返；畸形/截断报文报错 |
| `tests/test_03_decoder.py` | 13 | +1/−1 单格剥离与三格扣减归零；校验不符/候选外编号/映射格不符均阻止剥离；暂记簿去重、重复出现审计、方向冲突；构造 `{2,4}` 对 `{6}` 的净计数 +1 但 XOR=0 的三物品歧义格验证**停滞**；复核接受/不匹配/轮次身份校验；精确差集 |
| `tests/test_04_end_to_end.py` | 8 | 私有互斥三格的纯摘要正常路径；每桶单差异的默认映射正常路径；空集/单侧空/相同集合/重复编号边界；**40 个固定种子随机场景**（桶数 1–8、格数 5–16、随机高重叠集合）逐一断言最终增减项等于精确集合差，且无兜底时所有桶确为 `verified`；小表大差异强制走明细且结果精确 |
| `tests/test_05_fallback_late_round.py` | 8 | 停滞桶与已复核桶混合时**只请求有关桶**且复核前 `final_result` 抛错；传输中篡改桶清单摘要触发 `digest_mismatch` 且只请求该桶；无待处理桶时请求报错；**旧轮延迟回包 + 新轮交错 + JSON 检查点重启 + 重复回包幂等 + 磁盘检查点断言**；反方向（B 请求 A）旧轮回包；未知轮次 `UnknownRoundError`、未知请求号 `DetailProtocolError`；检查点存储列表/隔离 |

验证使用的全部是本地合成数据（小整数编号、固定随机种子、临时目录检查点），未访问网络、未读取任何凭据、未安装任何依赖。

## 7. 设计边界与如实说明

- 本模块只实现题面规定的**防御性对账与一致性判断**（输入校验、配置指纹、候选集合成员校验、协议关联、摘要复核），不包含任何攻击/利用载荷。
- 传输层（TCP/队列/重传）不在包内：消息是可 JSON/二进制序列化的数据对象，`examples/demo.py` 与测试用进程内直接投递 + 序列化往返模拟传输；实际部署由调用方负责可靠投递。
- `ListDigest` 的**唯一性由候选集合上的位向量编码构造保证**（精确比较 mask）；SHA-256 标签仅用于紧凑指纹/日志，复核不以哈希碰撞为依据。
- `JsonCheckpointStore` 保留所有轮次且每次写入整体原子替换；当前未实现旧检查点自动清理/轮转，长期运行的部署可按轮次序号自行归档（存储接口 `CheckpointStore` 可替换）。
- 若向 `ReconciliationEndpoint` 传入不可序列化的自定义 `check_fn` 闭包，JSON 检查点只保存默认种子校验配置；跨进程重启请使用 `ReconcileConfig` 内置的种子校验或可重建的校验函数。测试中的持久化重启场景均使用可序列化的默认/显式配置。
- 剥离解码在大差异/小表下可能停滞——这是设计内的信号，模块不会把无法解释的剥离项当作结果，而是走桶级明细兜底，因此 `reconcile_sets`/端点最终结果始终等于精确明细集合差（已有随机与构造场景断言）。
