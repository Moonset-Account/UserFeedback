# gradclip — 一步训练内的全局梯度裁剪

纯 Python 3.11 标准库实现，无第三方依赖。每个工作进程上传自己的分片贡献（稀疏行号 + 局部梯度），
本模块把这批上传合成为一个训练步的**全局裁剪**结果。

## 语义

一个训练步按如下顺序处理：

1. **去重上传块。** 块以 `block_id` 标识，不是以进程标识。重送同 `block_id` 且载荷相同的块只算一次；
   同 id 但载荷不同则拒绝（无法安全地挑一个赢家）。载荷比较按条目多重集进行，重送时条目顺序变化
   仍视为同一次重送；条目数值/行号/参数不同才是冲突。
2. **解析别名并相加副本。** 逻辑参数经 `ParameterLayout.aliases` 映射到存储参数；同一存储元素的
   所有局部贡献先相加，得到合成值。
3. **用合成值计算全局范数**，再算裁剪系数 `min(1, clip_norm / global_norm)`。
4. **回散。** 每个合成值乘以系数后，发到**拥有该分片的每一个进程**；没有副本的进程不会收到别的
   分片的块。

关键点：范数是「先相加、再平方」的范数，不是各副本局部范数之和。别名与同一进程的重复上传都只会
产生一条更新。

## 公开 API

```python
from gradclip import (
    ParameterLayout, GradientEntry, GradientBlock,
    clip_step, GradientClipper, StepResult, StepStatus,
)
```

### `ParameterLayout(aliases, shard_of, shard_owners)`

| 字段 | 含义 |
| --- | --- |
| `aliases` | 逻辑参数名 → 存储参数名。必须**直接指向**存储参数：链式或环状别名、以及逻辑名与存储名重名都会被拒绝。 |
| `shard_of` | 存储参数名 → 分片 id。 |
| `shard_owners` | 分片 id → 持有该分片副本的进程 id 序列（非空、无重复）。 |

`layout.resolve(name)` 返回存储参数名，未知逻辑名抛 `UnknownParameterError`。

### `GradientEntry(param, row, value)` / `GradientBlock(block_id, shard_id, process_id, entries)`

`GradientEntry` 表示 `param[row] += value` 的一条**局部**贡献。`row` 必须是非负整数，`value` 必须是
有限实数（`NaN`/`inf`/布尔都拒绝）。`GradientBlock` 是一次上传单元。

### `clip_step(layout, blocks, clip_norm=1.0, *, declared_blocks=())`

无状态地处理一个训练步。`blocks` 可以包含重送，顺序不影响结果；同 id 冲突抛 `ConflictingBlockError`。
块命中 `layout` 之外的分片抛 `ShardRoutingError`。

`declared_blocks` 是本步已声明会参与的块 id 集合。**缺少任何一个声明的块时返回 `PENDING`**：
`global_norm`、`clip_coefficient` 为 `None`，`gradients`/`updates` 为空，不暴露任何局部数字，
因此不会出现只应用了一部分分片的步。已收到的块即使不在声明列表里也照样参与计算（声明表不是白名单，
静默丢弃上传会破坏范数）。

### `GradientClipper(layout, clip_norm)` — 增量收集

```python
clipper = GradientClipper(layout, clip_norm=1.0)
clipper.declare("a#1", "b#1", "c#1")
clipper.submit(block_b, block_c)      # 返回本次识别为重复的 block id 元组
clipper.submit(block_a)
result = clipper.finalize()           # 与一次性 clip_step 结果一致
```

`finalize()` 只读取已收集状态，可在待定期反复调用，块到齐后再调用即变 `READY`。
`missing_blocks` / `received_blocks` / `declared_blocks` 暴露收集进度。

### `StepResult`

`status`（`StepStatus.READY` / `PENDING`）、`global_norm`、`clip_coefficient`、
`gradients`（`(存储参数, 行号) -> 合成值`，即裁剪前的值）、
`updates`（`进程 id -> 分片 id -> tuple[UpdateEntry]`，`param` 已是存储参数）、
`declared_blocks` / `received_blocks` / `missing_blocks` / `duplicate_blocks`。
`result.update_for(process_id, shard_id)` 取某进程某分片的更新条目。

所有映射都是只读快照。

## 数值处理

- 一个元素的副本贡献用**缩放累加**求和（`gradclip.norms.exact_sum`）：先按最大绝对值归一，再
  `fsum`，最后还原。这样 `[1e308, 1e308, -1e308]` 之类中间量越界的求和仍能给出正确结果；
  只有真实和不可表示时才抛 `ClipError`。
- 范数在缩放空间累加（`norm = scale * sqrt(Σ(v/scale)²)`），平方不会溢出；系数也在缩放空间算
  `(clip_norm/scale)/root`，所以真实范数超过 double 上限（此时 `global_norm` 报 `inf`）时系数依然
  是正确的有限值，而不是错误的 0。
- 范数为 0（含正负完全抵消）时系数取 1.0，不做裁剪；长度为 0 的步同样 `READY`，范数 0、系数 1。
- `clip_norm=0` 时所有更新为 `0.0`（负零归一为 `0.0`）。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

无需安装任何依赖，测试只读取本仓库代码与测试夹具。

## 验证范围（本地合成数据）

`tests/support.py` 定义了一个两分片夹具：`w0`、`w1` 属 `s0`（`proc-a`、`proc-b` 各持副本），
`w2` 属 `s1`（`proc-c`），`w1_alias -> w1`。

已覆盖并通过（49 项，实际执行结果见下）：

- `tests/test_clipping.py`
  - 副本先相加后平方：`6`+`8` 的范数是 `14`，系数 `1/14`；与「各副本局部范数」对照。
  - 别名折叠：`w1` 与 `w1_alias` 只产生一个存储元素、一条更新，同一进程同时上传两者也只更新一次。
  - 行号独立成元素。
  - 重送去重：同对象重送、重建同载荷、条目顺序变化都只算一次；同 id 不同载荷拒绝；同载荷不同 id 都算。
  - 回散：分片的所有副本都收到同一组值，非副本进程不收；系数作用到每个回散值；更新映射只读。
  - 边界：`clip_norm=0`、空步、超大值（平方会溢出）范数为 `inf` 但系数正确、`1e308` 两元素范数
    仍有限、极小值不下溢、求和后抵消元素不裁剪、求和后真实溢出报 `ClipError`、中间溢出的求和不报错。
- `tests/test_step_lifecycle.py`
  - 缺少声明块时 `PENDING`，数值字段为 `None`、映射为空、待定期不应用任何更新；最后一块到达后 `READY`。
  - 声明表不是白名单；空声明集合为空步即 `READY`；待定期也报告重复块。
  - 增量收集乱序提交与一次性调用结果一致；增量重送不多算；增量冲突重送抛错；`finalize` 不改变状态。
  - 校验：未知逻辑参数、别名链/别名环/别名与存储重名、分片无 owner、块命中错误分片、
    非有限/布尔条目、负行号、非 `GradientEntry` 载荷、负/无限 `clip_norm`、空白声明 id。
- `tests/test_cancellation.py`（题面要求的正负抵消稀疏行）
  - 同一稀疏行由两个副本分别上传 `+1e200` 与 `-1e200` 时，合成值为 0、该行不进入范数、系数由其余
    元素决定，两个副本拿到的该行更新都是 `0.0`；对照用例是只有这一行时范数 0、系数 1。
  - 逐元素而非逐块的抵消（同一块内一行抵消、一行不抵消）；增量路径下同样成立。
  - `1e16 + 1 - 1e16` 按 double 语义合成为 `1.0`，范数与系数用合成值。

## 限制与未覆盖范围

- 只做防御性校验与算术，不含网络、序列化、鉴权、进程/分片发现。
- 不处理一个块的条目跨多个分片的情况（按契约要求整块属一个分片，违反即 `ShardRoutingError`）。
- 不处理浮点求和结果的跨平台差异：求和用 `fsum`/缩放累加，结果按 IEEE double 正确舍入，但
  不同平台理论上仍可能出现末位差异。
- 未做性能压测；设计面向单步单进程聚合，不是分布式调度器。
