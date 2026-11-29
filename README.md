# 离散时间迁移规划器

归档服务机房切换场景：旧端在接替窗口内持续收到日志，目标端可并行拉取多个
快照块，但相关日志只能按顺序应用。本包在离散时隙上求**最早安全切换方案**，
并逐拍回放每张表的发布水位、核对每条新日志能否在计划落点恢复。

## 约束建模

时间被离散为 `0 .. horizon-1` 个时隙（题面上限 20），切换发生在某时隙 `s`
的边界：计划动作排在 `0 .. s-1`，`s` 起新端承接流量。

| 题面要素 | 建模方式 |
| --- | --- |
| 两条带断窗链路 | `Link(LinkKind.SNAPSHOT, 断窗)` / `Link(LinkKind.LOG, 断窗)`，断窗为闭区间，区间内链路不可用 |
| 完整 / 增量快照 | `SnapshotBlock`，增量块用 `depends_on` 声明其完整基线，水位 `watermark` 表示落盘后可直接发布到的日志位点 |
| 并行取快照块 | 快照链路一个时隙可下载多个块；**不同表可并行，同表每拍至多一个**，增量必须等基线落盘 |
| 顺序应用日志 | 日志链路每拍至多应用一条；同表日志严格按 `lsn` 递增，且 `lsn` 必须恰为当前发布水位 `+1`；应用前该表完整基线必须已落盘 |
| 落盘工作区限制 | 每拍末 `已落盘块大小之和 + 已到达未应用的待应用日志大小 <= workspace_limit`；被快照水位覆盖的日志不占工作区 |
| 切换后最大积压 | 切换时隙之前到达、高于最终快照水位且未应用的日志数 `<= max_backlog`；恰在切换时隙到达的日志不算积压 |
| 增量水位确认 | 全程恰好一次，占用一个**两链路均可用且无其他动作**的独占时隙 |
| 规模上限 | 快照块最多 8 个，时隙最多 20 个，构造 `Problem` 时强校验 |

日志按是否高于该表全部快照的最终水位分为：

- **被覆盖日志**（`lsn <= 最终快照水位`）：无需应用，不占工作区；
- **待应用日志**：必须按序应用或计入切换积压；若轨迹出现 `lsn` 缺口，
  缺口之后的日志标记为 `UNRECOVERABLE_GAP`，无法在落点顺序恢复。

## 公开 API

```python
from migration_planner import (
    # 枚举
    LinkKind, BlockKind, ActionKind, LogStatus, CheckKind,
    # 输入数据类（均为不可变 frozen dataclass）
    Link, LogEntry, SnapshotBlock, Problem,
    # 输出数据类
    ScheduledAction, Plan, BeatRecord, LogOutcome, ReplayReport,
    # 求解与复核
    solve,                       # Problem -> Plan（最早安全切换方案）
    replay_and_verify,           # (Problem, Plan) -> ReplayReport（独立逐拍复核）
    earliest_safe_switch,        # Problem -> (Plan, ReplayReport) 便捷封装
)
```

### 输入

- `LogEntry(table, lsn, arrival_slot, size=0)`：一条日志，`lsn` 在表内唯一、
  到达时隙随 `lsn` 不倒退。
- `Link(kind, outages=())`：`outages` 为 `(start, end)` 闭区间元组。
- `SnapshotBlock(block_id, table, kind, watermark, size, depends_on=None, earliest_slot=0)`：
  增量块必须声明 `depends_on`；`earliest_slot` 可表达块到点才可拉取。
- `Problem(logs, links, blocks, workspace_limit, max_backlog, horizon=20, max_blocks=8)`：
  构造时完成全部一致性校验，非法输入抛 `ValueError`。

### 输出

- `Plan.feasible / switch_slot / actions / backlog_at_switch / landed_blocks / reason`。
- `ReplayReport` 包含：
  - `ok` 与九类 `checks`（时隙范围、断窗、下载并行度、下载依赖、工作区、
    日志应用顺序、确认时隙、切换就绪、日志可恢复性）；
  - `beats`：每个时隙的链路状态、动作、各表水位、工作区占用、积压数；
  - `watermark_trace`：每张表发布水位随边界推进的轨迹；
  - `log_outcomes`：每条日志的处置结论（覆盖 / 计划内应用 / 切换时积压 /
    切换后到达 / 不可恢复缺口）及应用时隙。

## 求解算法

1. 候选切换时隙 `s` 从 1 到 `horizon` 依次尝试，第一个可行的 `s` 即最早切换点。
2. 对固定 `s`，在时隙 `0..s-1` 上逐拍 DFS，状态为
   `(落盘块位掩码, 已应用日志位掩码, 确认标记)`：
   - 快照链路枚举合法下载组合（同表至多一块、依赖已落盘、到点可取、不超限）；
   - 日志链路枚举“下一条可应用日志”或空操作；
   - 两链路均空闲的一拍可安排一次水位确认。
3. 记忆化与支配剪枝：确认是不可逆独占动作，`confirmed=0/1` 两组前沿独立维护；
   同组内资源（落盘块、已应用日志）互为严格超集时才支配。同一状态的多条
   非支配父链全部保留，重建时任选一条可回溯到起点的路径。
4. 下界剪枝：剩余时隙不少于
   `max(各表未落地块数最大值, 窗口内必须应用日志数) + 确认拍数`。
5. 终点要求全部块落盘、已确认，且切换积压 `<= max_backlog`。

复核器 `replay_and_verify` 不读取规划器内部状态，按计划逐拍独立重算全部
水位、工作区与积压，因此可捕获被篡改或自相矛盾的计划。

## 运行方法

本实现仅使用 Python 3.11 标准库，无第三方依赖。建议用隔离模式运行：

```bash
# 单元测试（24 个用例）
python3 -I -m unittest discover -s tests -v

# 随机差分：120 个合成问题与独立暴力枚举对照最早切换时隙
python3 -I scripts/differential_check.py

# 题面上限规模（8 块 / 20 时隙）性能与正确性
python3 -I scripts/scale_check.py

# 端到端演示：计划、逐拍水位回放、逐条日志落点核对
python3 -I scripts/demo.py
```

## 验证范围

`tests/test_migration_planner.py` 覆盖：

- **正常场景**：两表并行下载、跨表日志交错、逐拍落点恢复与水位轨迹终点；
- **链路断窗**：快照断窗推迟下载、日志断窗同时阻断应用与确认、长断窗不可行；
- **增量依赖**：同表基线先于增量、被快照水位覆盖的日志不应用、lsn 缺口标记；
- **工作区限制**：终态超限如实判不可行、积压日志占用工作区、错峰下载平滑瞬时占用；
- **积压约束**：`max_backlog=0` 强制窗口内应用完、允许积压时更早切换、
  切换时隙当拍到达不计积压；
- **水位确认**：恰好一次且独占、日志链路长期中断时确认饥饿导致不可行；
- **边界**：8 块 / 20 时隙、第 9 块拒绝、horizon 越界校验、零日志、`earliest_slot`；
- **交错压力**：双链路断窗 + 增量依赖 + 多表争抢顺序应用链路同时存在；
- **输入校验与防篡改**：各类非法 `Problem` 抛 `ValueError`，被篡改的计划
  （基线未落盘即应用日志）被复核器判定失败。

额外的 `scripts/differential_check.py` 在 120 个随机合成问题上，将规划器的
最早切换时隙与不做任何剪枝的独立暴力枚举逐一对照，实测 0 不一致；
`scripts/scale_check.py` 验证上限规模在数十毫秒内求解且独立回放全部通过，
并用解析容量论证（16 条待应用日志恰好占满 16 个可用应用拍、确认无空闲拍）
确认严格积压场景的不可行结论正确。

## 目录结构

```
migration_planner/
  __init__.py    # 公开 API 导出
  model.py       # 输入数据类与一致性校验
  planner.py     # 逐拍 DFS、支配剪枝、路径重建、最早切换搜索
  verify.py      # 独立逐拍回放与九类复核
tests/
  test_migration_planner.py
scripts/
  differential_check.py   # 随机差分（对照暴力枚举）
  scale_check.py          # 上限规模性能与正确性
  scale_analyze.py        # 严格场景容量解析论证
  demo.py                 # 端到端公开 API 演示
```
