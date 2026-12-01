# 分片核采样网关（Distributed Nucleus Gateway）

在几台工作机各自持有一份词表分片的前提下，让协调端仅凭**已收到的摘要与分页**，
增量拉取到足以确定核采样（nucleus sampling）最短前缀为止，并得到与集中式
实现逐位一致的结果。全部权重与概率使用 `fractions.Fraction` 精确有理数，
拒绝 float。

## 协议契约

每个分片（`nucleus_gateway.Shard`）对当前词表版本发布：

| 字段 | 含义 |
| --- | --- |
| `shard_weight` | 全片权重之和（含零权重项） |
| `entries` | 按 `(权重降序, 词号升序)` 排序的本地列表的一页 |
| `total_entries` / `has_more` | 便于判断是否读尽 |
| `bound_weight` / `bound_token` | 所有**未返回项**中的最大权重，以及该权重下的最小词号；读尽时为 `None` |
| `version` | 词表版本；请求可固定版本，旧版本请求抛 `StaleVersionError` |

同一个词号只归属一个分片（`ShardTable` 构造时强制校验）。零权重项保留在列表与
界中，只有这样才能在"门槛正好落在同权词中间"时仍然安全停止。

## 公开 API

```python
from fractions import Fraction
from nucleus_gateway import NucleusCoordinator, Shard, ShardTable, sample_centralized

table = ShardTable([Shard("a", {0: 5, 2: 3}), Shard("b", {1: 4, 3: 3})])
coordinator = NucleusCoordinator(table)          # 本地模拟器
result = coordinator.sample(1, "1/2", "1/3", page_limit=2)
# 版本号、概率 p ∈ (0,1]、随机数 r ∈ [0,1)
```

- `NucleusCoordinator(shards=None, *, shard_ids=None, fetch=None, max_pages=..., max_restarts=..., max_retries=...)`
  两种构造方式：本地 `Shard`/`ShardTable`，或仅 `shard_ids` + `fetch` 回调
  （协调端只用页面数据推理，等价于真实部署）。
- `NucleusCoordinator.sample(version, probability, random_value, *, page_limit=4) -> NucleusResult`
- `sample_centralized(weights, probability, random_value) -> dict`
  集中式参照实现，与分布式的判定、门槛、半开区间映射完全一致。
- `NucleusResult`：`prefix`、`prefix_weight`、`threshold`、`selected_token`、
  `selected_interval`（半开）、`unread_bound`、`steps`、`pages_fetched`、
  `retries`、`restarts`、`stops_early`；`to_json()`、`trace_json()`、
  `render_trace()`。
- `UnreadBound(shard_id, weight, token_id, unread_entries)`：停止时最靠前的
  未读上界；`token_id is None` 表示所有分片读尽。

错误类型：`CannotSampleError`（整轮总权重为零）、`ProtocolError` /
`StaleVersionError` / `OutOfRangeError`（响应不自洽）、
`TransientShardError`（可重试传输失败）、`InvalidRequestError` / `TypeError`
（入参非法）。

## 停止规则（可证明性）

记 `T` 为精确总权重（每片首页即给出 `shard_weight`，因此一片一页后即知）。
全局序为权重降序、词号升序。设 `S` 为已收到、且序键**严格小于**所有分片
未读界中的最小值 cutoff 的条目集合。任何未读条目都不早于其所属分片的界，
也就不早于 cutoff，故 `S` 恰好是全局序中高于 cutoff 的全部条目。当
`sum(S) >= p*T` 时，最短前缀的末项必在 `S` 内且已知，此时必须停止拉页。

- 与 cutoff 同权的词、以及零权词，序键 `>=` cutoff，不会进入 `S`，因此
  不信任的同权项永不被误纳入前缀。
- 每片界随翻页单调前移，cutoff 单调不减，`S` 只增不减，协调端用最小堆增量归并。
- 一旦 `sum(S) >= p*T`，立即停页，不再请求任何页。

## 重试与版本

- 瞬时失败（`TransientShardError`）只重试**同一 offset**，游标不前进第二次；
  连续无进展超过 `max_retries` 抛 `ProtocolError`。
- 任何一页报告更高版本，或固定版本请求被 `StaleVersionError` 拒绝，都会
  丢弃整个快照、从 offset 0 重新播种，并在轨迹中记录 `reset`。
- 分片尚未跟上被固定的新版本时（`exc.current < pinned`），按"滞后重试"处理：
  不索取旧数据、游标不动，直到该片跟上。
- 重试与版本切换可能落在同一拍：先记 `retry`，随后记 `reset`，再从 0 重读。

## 运行方法

```bash
python3 -m unittest discover -s tests -v     # 全部测试
python3 -m nucleus_gateway.demo              # 打印四类边界的拉页轨迹
```

## 验证范围（本地合成数据，无网络）

`tests/` 覆盖：

- `test_shard.py`：分片排序、零权项、界（含零权尾部）、分页无缝平铺、
  版本固定、瞬时失败重放同页、分片/词号唯一性。
- `test_coordinator.py`：与集中式参照的 200 组随机词表逐一比对（选词、前缀、
  前缀权重、门槛、半开区间）；门槛正落在跨片同权词中间；门槛恰等于同权项；
  零权尾部不进入前缀；`p=1` 且零权尾部时提前停止；`r` 落在半开区间端点；
  **独立重放预言机**验证停止恰好发生在"首个可证明页"，早一页不可证明；
  重试只重放同一 offset、不重复推进游标；版本切换丢弃混合快照；滞后分片等待；
  重启游标归零；协议字段不自洽（错 offset、非单调列表、有界却无未读项、
  权重不符、跨片重复词号）被拒绝；入参与 float 校验；轨迹单调且以 `stop` 结束。
- `test_protocol_modes.py`：纯页面模式（仅 `shard_ids` + `fetch`）与集中式一致；
  随机瞬时故障下结果仍精确一致；多次版本切换；重启预算；新版本总权重为零时
  返回无法采样；最靠前未读上界与未读条目计数。

说明：以上断言均来自本地实际执行；未接入真实分片服务，也未覆盖网络层实现。
