# 销毁证明核对模块（destruction_audit）

资料库分层迁移会产生多份副本，销毁确认按处理批次和字节区间发出。本模块
根据**对象谱系、切片/组合映射、跨库复制完成时刻、处置回执及回执生效范围**，
逐对象给出：

- 可以证明销毁的**最早时刻**；或
- **尚待处理的字节区间**，以及每个区间的**副本来源**（原生库 / 已完成复制 /
  处理中复制）和缺口原因。

仅使用 Python 3.11 标准库，无第三方依赖。

## 领域规则与判定口径

1. **核对单位是对象的现行版本**（最高 `version_no`）。切片必须恰好、无重叠地
   铺满对象 `[0, size)`，把对象字节坐标映射到去重块的块内坐标。
2. **三类处置要求（每个对象字节都要落到具体物理实例上）**
   - `native`：现行版本在其 `native_copy_id` 原生库中的块实例，存在时刻
     为版本 `created_at`；
   - `replication`：已完成跨库复制（`completed_at` 非空）在目的库落地的块
     实例，存在时刻为复制完成时刻。复制从**历史版本**读取时，按该历史版本
     的切片映射独立成项——源端即使较晚发来完整销毁回执，目的端已复制的字节
     仍须有自己的处置证明；
   - `in_flight`：处理中复制（`completed_at=None`）将来在目的库落地的副本，
     此刻没有存在时刻（`present_at=None`），源端回执无法替代，直接形成
     `NO_RECEIPT` 缺口并在结果的 `in_flight` 中结构化列出。
3. **两种处置类型严格区分**
   - `PHYSICAL_ERASE`（物理抹除）：按 `(copy_id, block_id, 块内区间)` 定位
     物理块实例，是销毁证明的唯一充分条件；
   - `DISCONNECT_REFERENCE`（断开引用）：按 `object_id` 的对象字节区间定位，
     只表示逻辑断链，**不能替代物理抹除**。去重块被多个现行对象引用时，
     断开其中一条引用后，该区间对该对象记为 `ONLY_DISCONNECT`，物理块仍在；
     而对共享块实例的一次物理抹除可同时满足所有引用者。
4. **逐坐标跨副本聚合**：一个对象字节坐标只有在其**每一个**承载副本上都取得
   物理抹除证明时才可证明；该坐标的证明时刻取各副本证明时刻的最晚值，整个
   对象的最早可证明时刻为全部坐标证明时刻的最大值。任一副本缺证明即为
   `PENDING`，单副本的覆盖不会掩盖其他副本的缺口。
5. **回执生效时间与到达次序解耦**：证明时刻只取决于回执的 `effective_at`
   与副本存在时刻，打乱回执输入次序结论不变。若回执 `effective_at` 早于其
   作用副本的存在时刻，则该回执不可能作用于该副本，证明时刻钳制到副本存在
   时刻，并在 `warnings` 中留痕。
6. 所有坐标均为半开区间 `[start, end)`。

## 公开 API

### 数据模型（`destruction_audit.model`）

| 类型 | 用途 |
| --- | --- |
| `Copy(copy_id)` | 资料库登记 |
| `Block(block_id, length)` | 去重块逻辑描述 |
| `SliceEntry(object_start, object_end, block_id, block_start, block_end)` | 切片/组合映射项，对象区间与块区间等长 |
| `ObjectVersion(object_id, version_no, size, slices, created_at, native_copy_id)` | 对象历史版本；切片须铺满 `[0, size)` |
| `Replication(replication_id, source_copy_id, source_object_id, source_version_no, dest_copy_id, dest_object_id, ranges, completed_at)` | 跨库复制；`completed_at=None` 表示处理中 |
| `Receipt(receipt_id, disposition, effective_at, start, end, copy_id?, block_id?, object_id?, batch_id?)` | 处置回执与生效范围；物理抹除必填 `copy_id/block_id`，断开引用必填 `object_id` |
| `Provenance` | 缺口的副本来源（库、存在时刻、origin、复制标识） |
| `PendingGap` | 尚待处理区间：`start/end/reason/provenance` |
| `InFlightReplication` | 处理中复制的结构化摘要 |
| `ObjectProofResult` | 逐对象结论，提供 `to_dict()` 序列化 |

枚举：`DispositionType`（`PHYSICAL_ERASE` / `DISCONNECT_REFERENCE`）、
`ProofStatus`（`PROVEN` / `PENDING`）、
`GapReason`（`NO_RECEIPT` / `ONLY_DISCONNECT`）。

### 核对入口（`destruction_audit.reconciler`）

```python
from destruction_audit import (
    DestructionProofReconciler, reconcile,
    Copy, Block, SliceEntry, ObjectVersion, Replication, Receipt,
    DispositionType,
)

# 方式一：便捷函数
results = reconcile(copies, blocks, versions, replications, receipts)

# 方式二：核对器（可重复按对象查询）
auditor = DestructionProofReconciler(copies, blocks, versions,
                                     replications, receipts)
results = auditor.reconcile_all()
one = auditor.reconcile_object("o1")
```

`ObjectProofResult` 字段：

- `status`：`PROVEN` 时 `proven_at` 为最早可证明销毁时刻；
- `PENDING` 时 `pending_gaps` 列出每个待处理区间、原因与 `Provenance`；
- `in_flight`：读取了该对象字节的处理中复制；
- `warnings`：生效时刻早于副本存在时刻等钳制告警。

区间工具 `merge / subtract / intersect / intersect_all / normalize`
位于 `destruction_audit.intervals`。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

## 验证范围（本地合成数据，44 个测试）

- `tests/test_intervals.py`：半开区间排序、合并、相交、扣除及非法输入。
- `tests/test_model_validation.py`：块/切片/版本/回执/复制的构造期校验。
- `tests/test_reconciler.py`（端到端场景）
  - 单库完整物理抹除的最早可证明时刻；无回执/部分回执的缺口与原生来源；
    相邻/重叠回执合并后的证明时刻；
  - 跨库已完成复制：源端完整回执不足以免除目的端证明、双库抹除取最晚时刻、
    目的端部分回执给出精确缺口；
  - 处理中复制导致 `PENDING` 与 `in_flight` 来源；从历史版本读取的复制其
    目的端证明独立于源端迟到回执；
  - 去重块共享：断开一条引用记 `ONLY_DISCONNECT`、物理抹除同时证明两个
    引用者、断开/抹除在子区间上的交错；
  - 回执到达次序随机打乱 10 轮结论不变；生效时刻早于副本存在时刻的钳制与
    告警；重复回执 ID 拒绝；多对象互不影响；拓扑与回执引用校验。
- `tests/test_edge_cases.py`：多区间部分复制的精确缺口、相邻回执合并、
  处理中→完成的状态转变、断开与抹除逐段分类、批次号仅留痕、跨副本缺口不被
  单副本覆盖掩盖的回归测试。
- `tests/test_slice_mapping.py`：多块、块内非零偏移切片的对象↔块坐标换算，
  回执窗口宽于切片时按交集裁剪。

## 边界与限制

- 时间戳为可比较整数（逻辑时钟刻度）；坐标为整数字节偏移，半开区间。
- 当前实现按字节坐标逐点聚合，规模为对象字节数的线性复杂度，适合核对逻辑
  验证与中小规模合成数据；超大对象可在此基础上改为区间段扫描。
- 模块只实现题面规定的防御性核对与校验，不包含任何利用、入侵或规避逻辑。
