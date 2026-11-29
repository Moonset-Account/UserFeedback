# dense_merge — 多已排序分片的稠密秩归并分页

离线计算服务从多个已排序分片读取浮点得分，按**有并列的稠密秩（dense rank）**
向客户端签发分页结果。纯标准库实现，Python 3.11（开发验证版本 3.11.6），
无第三方依赖。

## 设计要点

- **分片内只升不降的读取游标**：游标记录每个分片已消费的行数
  （`Cursor.offsets`），构造 `Merger` 时校验每个分片确实只升不降，
  违反即抛 `UnsortedShardError`。
- **跨分片一致的比较规则**：所有分片共用 `score_key()` 规范化出的排序键；
  归并全序为 `(score_key, 分片序号, 分片内行号)`，因此并列展开顺序确定，
  跨页续读不丢不重。
- **缺失值放置**：`missing="first" | "last"`；`None` 与 `NaN` 都视为缺失，
  同层缺失彼此同秩。
- **正负零同分**：`-0.0` 规范化为 `+0.0`，排序键完全相等，同秩且相邻。
- **并列跨页补读**：页边界切开相等分数组时，下一页从同秩继续；在其他
  分片延续的并列行按归并全序被正确纳入。
- **分片快照标识**：每个分片携带 `snapshot_id`，签发进游标；重连时若
  任一分片被替换（快照标识不同），旧游标明确失效，抛
  `SnapshotInvalidated`，客户端须从全新游标重新分页。

## 公开 API（`dense_merge.py`）

| 名称 | 说明 |
| --- | --- |
| `Shard(shard_id, snapshot_id, rows)` | 分片快照视图；行形如 `(score, row_id)`、`(score, row_id, payload)` 或 `{"score", "id", "payload"?}` |
| `Merger(shards, missing="last")` | 归并器；构造时校验分片有序与缺失值放置参数 |
| `Merger.page(cursor=None, limit=100) -> Page` | 读取一页；`cursor=None` 从头开始 |
| `Merger.drain(limit=100) -> tuple[PageRow, ...]` | 从头翻完全部页（对拍用） |
| `Merger.initial_cursor()` / `Merger.total_rows` / `Merger.snapshots` | 起始游标 / 总行数统计 / 当前快照标识 |
| `Cursor(offsets, snapshots)` | 游标；`to_dict()` / `Cursor.from_dict()` 序列化往返 |
| `Page(rows, next_cursor, done, total)` | 一页结果 |
| `PageRow(rank, score, shard_id, row_id, payload)` | 页内一行；`score` 缺失时为 `None`，数值已规范化（`-0.0`→`+0.0`） |
| `score_key(value, missing)` / `is_missing(value)` | 排序键与缺失判定 |
| 异常 | `MergeError`（基类）、`UnsortedShardError`、`SnapshotInvalidated`、`InvalidCursor` |

### 用法示例

```python
from dense_merge import Merger, Shard, SnapshotInvalidated

shards = [
    Shard("A", "snap-A-1", [(1.0, "a1"), (2.0, "a2"), (2.0, "a3")]),
    Shard("B", "snap-B-1", [(2.0, "b1"), (3.0, "b2")]),
]
merger = Merger(shards, missing="last")

page1 = merger.page(limit=2)            # a1(rank 1), a2(rank 2)
token = page1.next_cursor.to_dict()     # 签发给客户端

# 客户端重连后（分片快照未变）凭 token 续读：
from dense_merge import Cursor
page2 = Merger(shards).page(Cursor.from_dict(token), limit=2)  # a3, b1 仍 rank 2
```

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

## 验证范围（tests/test_dense_merge.py，18 个用例，全部实测通过）

- **归并与稠密秩**：多分片全序、并列同秩不跳号、跨分片并列按分片顺序展开；
- **正负零**：`0.0` 与 `-0.0` 同键、同秩、相邻，输出统一为 `+0.0`；
- **缺失值**：`None`/`NaN` 在 `first` 与 `last` 两种放置下的位置与秩次；
- **相等分数跨页**：页边界切开 `2.0` 并列组，下一页纳入在其他分片延续的
  并列行且秩不变；分页拼接与一次性 `drain` 完全一致（不丢不重）；
  页大小为 1 走完全流；游标 offsets 精确跟踪各分片消费进度；
- **中断恢复**：读取中途“断开”，用旧游标在按相同分片与快照重建的
  `Merger` 上续读，结果与一次性归并一致；游标序列化往返后可续读；
- **快照失效**：总行数统计相同但快照标识不同的输入，旧游标（含序列化
  恢复的游标）翻页时抛 `SnapshotInvalidated`；新快照下从头分页正常；
- **防御性校验**：未排序分片（含按缺失值放置判定）、非法 limit、
  游标分片数不符 / 偏移越界 / 结构畸形、空分片与流尾空页。

未覆盖：真实网络分片读取（题面限定本地合成数据）、并发写入下的分片
变更（以快照标识失效机制对外表达）。
