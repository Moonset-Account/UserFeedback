# recovery_kernel —— 可注入断电点的数据库恢复教学内核

用 Python 3.11（仅标准库）实现题面要求的 WAL 恢复模块：带序号日志、
页日志水位（pageLSN）重做、未完成事务沿日志链撤销、补偿记录（CLR）
幂等接续，以及在“日志刚落盘 / 某张页刚落盘”之后注入二次断电的模拟器。

## 1. 题面要求与实现对应

| 题面要求 | 实现位置 | 关键结构 |
| --- | --- | --- |
| 输入：初始数据页、已持久化的带序号日志、磁盘页镜像 | `recovery_kernel/storage.py` | `build_disk(initial_pages)`、`DiskState(log, pages)`、`DiskPage(slots, page_lsn)` |
| 普通更新带事务前链、页编号、前后值 | `recovery_kernel/records.py` | `UpdateRecord(lsn, txn_id, prev_lsn, page_id, slot_id, before, after)` |
| 提交、终止分别记日志 | 同上 | `CommitRecord` / `AbortRecord`（Abort 表示撤销链已完成的终止记录） |
| 补偿记录自带重做值与下一条要撤销的序号 | 同上 | `CompensationRecord(redo_value, undo_next_lsn, target_lsn)` |
| 按页的日志水位重做 | `recovery_kernel/recovery.py` `RecoveryManager._redo` | 仅当 `record.lsn > page.page_lsn` 时应用 update/CLR 映像并推进水位 |
| 按未完成事务的日志链撤销 | `recovery_kernel/recovery.py` `_undo_losers` + `recovery_kernel/undo.py` | 链尾为 CLR 时从 `clr.undo_next_lsn` 接续；链尾为 update 时从该更新开始 |
| 每撤一步先持久化补偿记录，再允许该页落盘 | `recovery_kernel/undo.py` `undo_chain` | 顺序固定为 `append_clr`（log 断点）→ 应用补偿 → `flush_page`（page 断点） |
| 日志或某页刚落盘后可再次断电 | `recovery_kernel/storage.py` `FaultInjector` / `PowerFailure` | 钩子在持久化动作完成后触发；崩溃只丢弃易失内存，`DiskState` 保留 |
| 两个事务依次改过同一页不同槽 | `recovery_kernel/simulator.py` `demo_script` | T1 改页 1 槽 0、T2 改页 1 槽 1（另改页 2 槽 0），LSN 与水位交错 |
| 每个可选断点重启后：提交槽值一致、结束事务齐全、已持久化 CLR 不重复 | `tests/test_crash_matrix.py`、`tests/test_fuzz_matrix.py`、`recovery_kernel/verification.py` | 全断点矩阵 + 恢复内断点二次断电 + 重复首断点链 + DFS 调度枚举；独立 oracle 校验 |

## 2. 目录结构

```
recovery_kernel/          # 内核包（公开 API 见 __init__.py）
  records.py              # 四类日志记录、工厂函数、JSON 字典编解码
  storage.py              # DiskState/DiskPage、初始页构造、断电注入器与断点事件
  undo.py                 # 共享撤销链循环（正常 abort 与崩溃恢复同一套顺序）
  engine.py               # DatabaseEngine：begin/update/commit/abort/flush_page
  recovery.py             # analyze_log + RecoveryManager（redo → undo → 刷脏页）
  verification.py         # 独立提交映像 oracle 与不变量校验
  simulator.py            # 合成场景、单次运行器、断点矩阵与 DFS 枚举
examples/
  walkthrough.py          # 可运行的端到端演示（含一次断点断电重启与矩阵统计）
tests/
  test_records.py         # 记录字段/不可变/序列化往返
  test_engine.py          # 正常提交、同页异槽、优雅 abort 的 CLR 链、断点语义
  test_recovery.py        # 直接构造“日志+页镜像”输入：水位边界、CLR 接续、幂等
  test_crash_matrix.py    # 19 个主断点 × 恢复断点 × 重复断电链 × DFS
  test_fuzz_matrix.py     # 6 个固定种子的随机交错脚本全矩阵 + 同事务同槽链
README.md
```

## 3. 运行方法

环境：Python 3.11.6（开发与实测版本），仅使用标准库，无需安装任何依赖、
不联网。在仓库根目录（本 README 所在目录）执行：

```bash
# 题面要求的验证命令：发现并运行全部 tests/test_*.py，详细输出
python3 -m unittest discover -s tests -v

# 只运行某个测试模块
python3 -m unittest tests.test_crash_matrix -v

# 端到端演示（干净参照 → 断点 #10 断电 → 重启恢复 → 全矩阵统计）
python3 examples/walkthrough.py

# 语法编译检查
python3 -m py_compile recovery_kernel/*.py tests/*.py examples/walkthrough.py
```

测试文件开头会把仓库根目录加入 `sys.path`，因此从任意位置按绝对路径
调用测试文件也能导入 `recovery_kernel`；推荐仍在仓库根目录运行上述命令。

## 4. 公开 API

```python
from recovery_kernel import (
    DiskState, DiskPage, build_disk,
    FaultInjector, PowerFailure, PersistencePoint,
    DatabaseEngine, RecoveryManager, analyze_log,
    UpdateRecord, CommitRecord, AbortRecord, CompensationRecord,
    make_update, make_commit, make_abort, make_clr,
    record_to_dict, record_from_dict,
    verify_final_state, committed_image,
)
```

### 4.1 构造输入与执行负载

```python
initial_pages = {1: {0: 100, 1: 200}, 2: {0: 500}}
disk = build_disk(initial_pages)          # 所有磁盘页 page_lsn=0，日志为空

engine = DatabaseEngine(disk)              # 不传 injector 时只记录断点、不断电
engine.begin("T1")
u = engine.update("T1", page_id=1, slot_id=0, value=101)
# u.lsn 为全局序号；u.prev_lsn 是 T1 上一条记录；u.before=100, u.after=101
engine.flush_page(1)                      # 缓冲页复制到磁盘并触发 page 断点
engine.commit("T1")                       # 写 CommitRecord
```

事务终止也可以走正常回滚：`engine.abort("T3")` 会逆序沿链写 CLR
（每条 CLR 的 `redo_value` 为原更新前值、`undo_next_lsn` 为前驱序号），
每步“CLR 持久化 → 应用补偿 → 页落盘”，最后写 `AbortRecord`。

### 4.2 注入断电

```python
inj = FaultInjector(crash_at=3)           # 在本次运行第 3 个持久化断点后抛 PowerFailure
engine = DatabaseEngine(disk, inj)
try:
    run_my_script(engine)
except PowerFailure as failure:
    print(failure.point.seq, failure.point.point_id)
    # 此时 disk 中已包含断点前所有持久化结果；engine 的内存状态应丢弃
```

每个 `PersistencePoint` 含 `seq`（本次运行 1 基序号）、`phase`
（`"log"` / `"page"`）、`kind`、`point_id`、`lsn`、`record_kind`、
`page_id`、`page_lsn`。`FaultInjector.events` 保留完整断点轨迹；
`crash_at=None` 即纯轨迹采集。

### 4.3 重启恢复

```python
report = RecoveryManager(disk).recover()
# report.redone         本次重做的记录（按 LSN）
# report.clrs_written   本次新生成的 CLR（接续场景下可能为空）
# report.aborted_txns   本次补写 Abort 终结记录的失败者
# report.committed_txns / report.already_terminated / report.losers
```

恢复可再次挂接注入器：`RecoveryManager(disk, FaultInjector(crash_at=j))`，
抛出 `PowerFailure` 后用同一份 `disk` 新建管理器即可继续——所有进度都在
持久日志与磁盘页水位中。

### 4.4 独立校验与矩阵工具

```python
result = verify_final_state(disk, initial_pages)
result.assert_ok()                        # 不通过会抛出含全部错误的 AssertionError
# 校验内容：终结记录齐全且唯一；每个 update 至多/恰好一条 CLR；
# CLR 的 redo_value/undo_next_lsn/页槽与目标更新一致；
# 磁盘槽值 == committed_image(initial_pages, disk.log)；
# 对磁盘深拷贝再恢复一次不追加任何记录、不改页（幂等收敛）。

from recovery_kernel.simulator import (
    demo_initial_pages, demo_script,
    trace_clean_run, run_script_at_crash, run_recovery_once,
    breakpoint_matrix, explore_recovery_tree,
)
```

`breakpoint_matrix(initial_pages, script)` 返回 `MatrixSummary.leaves`，
每个 `Leaf` 是一条“主断点断电 →（可选）恢复内断点二次断电 → 干净恢复”
终点的磁盘状态与描述；`explore_recovery_tree(disk, max_leaves=...)`
提供带状态指纹去重与预算的深度优先调度枚举。

### 4.5 直接使用题面输入契约

不经过引擎也可以手工构造 `DiskState(pages={...}, log=[...])`
（日志记录用 `make_*` 构造，LSN 从 1 连续），交给 `RecoveryManager`。
`tests/test_recovery.py::TestRedoWatermark` 即按此方式构造了
“已持久化 CLR 但页水位滞后”的崩溃输入。

## 5. 恢复与幂等语义要点

1. **LSN 即日志位置**：记录不可变，`disk.log[lsn-1]` 可取回；重启后
   新记录 LSN = `len(log)+1`，跨重启连续。
2. **页水位重做**：磁盘页 `page_lsn` 表示该镜像已反映的最高 LSN；
   `record.lsn > page_lsn` 才重做，因此“页已落盘”的记录不会重复应用。
   CLR 也参与重做（写入其 `redo_value`），保证 CLR 已持久化而补偿页
   尚未落盘时，重启仍能把补偿值恢复到内存页。
3. **撤销链接续**：失败者按事务分组；链尾是 CLR 时，下一条待撤销序号
   取 `CLR.undo_next_lsn`，跳过已补偿更新；链尾是 update 时从该更新
   开始。因此同一条更新的 CLR 在任何重启序列下最多生成一次。
4. **终结完整性**：恢复为每个撤销完成的失败者追加 `AbortRecord`；
   已有 Commit/Abort 的事务不再进入撤销。最终日志中每个事务恰好一条
   终结记录，且对最终状态再跑恢复为零追加（测试中的幂等校验）。
5. **WAL 顺序由代码结构保证并被测试断言**：`undo_chain` 中 CLR 日志
   持久化钩子先于页落盘钩子；`tests/test_engine.py` 断言正常 abort 的
   断点相位序列为 `clr-log, page-flush, ..., abort-log`。

教学简化（非缺陷）：日志记录采用同步追加即持久化的模型（没有独立的
易失日志缓冲与批量 flush），但“日志断点 / 页断点”两类注入点、崩溃后
内存丢失与磁盘保留的边界与真实 WAL 恢复一致；槽值使用 JSON 标量
（合成数据为整数），不实现锁与并发调度——题面明确的交错范围是
“两个事务依次改过同一页中不同槽”，随机交错测试也按“同一槽不被不同
事务交叉使用”的形状生成。

## 6. 验证范围与实测证据

以下结果均来自本次工作区的实际执行（Python 3.11.6，macOS）：

* `python3 -m py_compile recovery_kernel/*.py tests/*.py examples/walkthrough.py`
  → 全部编译通过。
* `python3 -m unittest discover -s tests -v`
  → **Ran 27 tests … OK**（多次重复运行结果一致；unittest 自报耗时约
  0.14–0.15s，含解释器启动的墙钟约 0.3s）。27 个用例全部通过，覆盖：
  记录编解码与不可变性（3）、引擎提交/同页异槽/优雅 abort 链/断点语义（6）、
  水位重做边界与 CLR 接续/空日志/二次崩溃（7）、演示场景 19 断点全枚举与
  矩阵/重复链/尾部断点一致性/DFS（9）、6 个固定种子随机交错矩阵与
  同事务同槽链（2）。
* `python3 examples/walkthrough.py` 实际输出摘要：
  - 干净参照 19 个断点（log 11 / page 8），最终页 1
    `{0:101,1:202,2:300,3:404}`、页 2 `{0:505,1:606}`；
  - 断点 #10（`log:lsn=7:clr:t=T3:target=6`）断电重启后：
    重做 1 条、**新写 CLR 0 条**、补写 T3 Abort，CLR 计数 `{6: 1}`
    （已持久化补偿未二次生成）；
  - 全断点矩阵：19 个主断点、112 个干净叶、19 个重复链叶、**非法叶 0**。
* 矩阵规模脚本实测（每个叶都调用 `verify_final_state`，内含再恢复一次
  的幂等检查）：
  - 演示场景：主断点 19，恢复内断点覆盖 55 个序号，矩阵叶 112，全部合法；
    另有 4 个代表性崩溃状态的 DFS 调度枚举（k=1/3/10/15）共数十个叶，
    全部合法（`tests/test_crash_matrix.py::TestDfsSchedules` 断言 ≥20 叶）。
  - 6 个固定种子随机脚本：叶数分别为 58 / 96 / 45 / 54 / 142 / 72，
    **合计 467 个叶，非法叶 0**；各种子主断点数 13–21，恢复断点覆盖
    合计 191 个序号。
* 关键不变量在每个叶上均有断言：最终槽值等于独立提交 oracle；每个事务
  恰好一条终结记录；每个被补偿更新恰好一条 CLR（矩阵测试另显式扫描
  `target_lsn` 重复）；最终磁盘再恢复零追加、页镜像不变。

未覆盖/未声称的范围：未使用真实数据库或磁盘故障注入，未做性能/压力测试，
未实现并发事务与锁；所有验证均为本地合成数据与进程内模拟。未访问网络、
未读取任何凭据、未安装第三方依赖。
