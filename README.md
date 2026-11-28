# 驻留估算模块（residency）

为扩容控制器估算各宿主的物理页驻留情况。输入宿主预算、可共享页集合、私有写入、
跨节点迁移开始/完成与回滚事件，逐个事件输出超额宿主与共享计数，并给出当前额度下
允许的下一批扩容候选。

## 计费规则

- **共享**：只有同宿主、同内容身份、仍为只读的页可以共享；≥2 个只读持有者只占
  1 个物理页，计 1 个共享页。跨宿主的同内容页不共享。
- **迁移**：`migration_start` 后窗口期内源端与目的端**双端占用**；
  `migration_complete` 释放源端；`migration_rollback` 在窗口期内取消（释放目的端），
  对已完成的迁移则迁回原宿主（回迁）。
- **写时复制（COW）**：`private_write` 使发出写的副本获得独立私有页、单独计费，
  其余只读持有者仍共享原页；对私有页的重复写幂等。
- **系统进程**：`hold_system_page` 持有的页在副本全部迁走后仍驻留，副本回迁时
  可零开销共享该页。

## 公开 API（`residency.py`）

| 方法 | 说明 |
| --- | --- |
| `ResidencyEstimator()` | 创建估算器 |
| `add_host(host_id, budget) -> Report` | 注册宿主及物理页预算 |
| `place_replica(replica_id, host_id, pages) -> Report` | 放置副本（只读共享页集合） |
| `private_write(replica_id, content_id) -> Report` | COW 私有写 |
| `migration_start(replica_id, dest_host) -> Report` | 迁移开始（双端占用） |
| `migration_complete(replica_id) -> Report` | 迁移完成（释放源端） |
| `migration_rollback(replica_id) -> Report` | 回滚（取消或回迁） |
| `hold_system_page(host_id, content_id) -> Report` | 系统进程持有页 |
| `release_system_page(host_id, content_id) -> Report` | 系统进程释放页 |
| `report() -> Report` | 当前全局快照 |
| `filter_expansion(candidates) -> list[ExpansionCandidate]` | 筛选允许的下一批扩容候选（试算，不实际放置） |

- `Report.hosts[host_id]` → `HostReport`：`resident_pages`（驻留物理页）、
  `shared_pages`（共享页数）、`private_pages`、`system_held_pages`、
  `over_budget`、`headroom`（剩余额度）。
- `Report.over_budget_hosts`：超额宿主元组；`Report.total_shared_pages`：全局共享页总数。
- `ExpansionCandidate(replica_id, host_id, pages)`：扩容候选；`filter_expansion`
  按顺序贪心接纳，同批已接纳候选可为后续候选提供共享基础，接纳不使宿主超额。

非法流转（未开始先完成、重复迁移、写未持有页、放置到未知宿主等）抛
`ValueError` / `KeyError`。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

要求 Python 3.11（开发验证版本 3.11.6），仅使用标准库，无第三方依赖。

## 验证范围（tests/test_residency.py，27 个用例，全部实测通过）

- **共享计费**：同宿主同内容只读页共享一次；单持有者不计共享；跨宿主不共享。
- **COW**：写者单独计私有页、其余副本仍共享；全部写出后仅剩私有页；重复写幂等；
  写未持有页抛错。
- **迁移**：窗口期双端占用；完成释放源端；窗口期回滚释放目的端；双端占用导致
  目的端超额并出现在 `over_budget_hosts`，回滚后恢复；私有页随副本迁移。
- **题面指定场景**：两个副本同时迁走、源端有系统进程持有同页——核对回滚前
  （源端仅剩系统页，headroom=2）与两次回滚后（p 始终零开销共享，仅 a、b 各
  消耗 1 额度，headroom 回到 0 且不超额）的额度；另覆盖"一个已完成、另一个仍在
  窗口期"的交错回滚。
- **扩容候选**：批内共享（后到的候选共享先接纳候选引入的页）、超额拒绝、
  未知宿主拒绝、零预算边界、试算不改变实际占用。
- **非法流转**：未迁移先完成/回滚、重复开始迁移、迁往本宿主、未知宿主、
  重复注册宿主/副本、完成后重复回滚、释放未持有的系统页。
