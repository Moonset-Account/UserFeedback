# 双服务器 XOR 私有信息检索（带版本快照校正）

两家互不串通的档案保管方各存一份定长记录（每槽位一个单字节）。查阅者
要取指定槽位，又不能让任一家知道查的是哪一条。本仓库用纯 Python 3.11
标准库实现客户端与两个独立的应答接口，不依赖任何第三方包。

## 协议

1. 客户端每次查询重新均匀抽取一串随机位 `r` 发给甲；把 `r` 仅在目标
   槽位翻转后发给乙。槽位从 1 起。
2. 每家只收到自己的位串和请求的快照标识，返回：
   - 被选中记录（对应位为 1 的槽位）的逐字节异或值；
   - 实际使用的快照标识（允许一端暂时落后）。
3. 客户端持有一份面向所有读者发布的变更日志，每步含父子快照标识、
   改动槽位和前后字节。对校正路径上的每步变更，若本方位串选中了改动
   槽位，则异或 `旧值 ^ 新值`，把该份答复推进一个版本。
4. **只在能沿完整父链把两份答复都校正到指定快照时才返回明文**；
   两家版本号相同但分属两支（快照标识不同）时报错。

正确性：校正后甲的答复是 `r` 选中槽位在目标快照下的异或，乙的答复是
`r` 翻转目标槽位后选中槽位的异或，两者相异或后其余项全部抵消，只剩
目标槽位的明文字节。

## 公开 API（`pir` 包）

| 名称 | 说明 |
| --- | --- |
| `ChangeEntry(parent_id, child_id, slot, old_byte, new_byte)` | 一步变更；`slot` 从 1 起，字节须为 0..255 |
| `ChangeLog(root_id)` | 变更日志；`add_entry()`、`version(id)`、`path(ancestor, descendant)`（无完整父链返回 `None`） |
| `ArchiveServer(name)` | 应答接口；`load_snapshot(id, records)`、`advance(id)`、`handle_request(bits, requested_id) -> (xor, used_id)` |
| `PirClient(changelog, n_slots, rng=None)` | 客户端；`query(slot, target_snapshot_id, server_a, server_b) -> int` |
| `UncorrectableSnapshotError` | 某一答复无法沿完整父链校正到指定快照 |
| `InconsistentBranchError` | 两家版本号相同但分属两支 |
| `UnknownSnapshotError` / `DuplicateSnapshotError` | 日志侧标识错误 |

随机源可注入：`rng` 可以是可调用对象 `rng(n) -> 0/1 序列`，也可以是
带 `getrandbits()` 的对象（如 `random.Random`）；缺省用 `secrets`
模块生成均匀随机位。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

## 验证范围（tests/test_pir.py，15 个用例，全部实测通过）

- **题面小例精确复现**：旧版记录 `(10, 7, 1)`，新版第三槽改为 4。
  查第二槽时甲在新版收到 `101` 答 `14`，乙在旧版收到 `111` 答 `12`，
  客户端恢复出 `7`；并断言线上位串、各方答案与实际使用的快照标识。
- **可注入随机源枚举**：枚举全部 8 种三位随机串，每种都恢复出 7；
  对目标槽位 1/2/3 分别枚举，断言任一家单独收到的位串都是全部 8 种
  各一次（均匀），且改变目标槽位后分布完全相同。
- **版本校正交错**：双方最新、双方落后、甲新乙旧、多步父链
  （v0→v1→v2 落后两版）等组合下三个槽位均恢复正确。
- **边界与错误**：槽位越界（0、4、-1）报 `ValueError`；同版本不同支
  报 `InconsistentBranchError`；应答方超前于目标（断链）、应答方报告
  未知快照、目标快照未知均报 `UncorrectableSnapshotError`；变更条目
  槽位/字节非法报 `ValueError`。

## 目录结构

```
pir/
  __init__.py    # 公开 API 汇总
  changelog.py   # ChangeEntry / ChangeLog
  server.py      # ArchiveServer（独立应答接口）
  client.py      # PirClient（随机源可注入）
tests/
  test_pir.py    # 单元测试
```
