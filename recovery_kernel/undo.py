"""撤销链的共享执行逻辑。

无论是正常运行时的事务终止（``DatabaseEngine.abort``）还是崩溃后的恢复
撤销（``RecoveryManager``），都必须遵守同一条 WAL 顺序与同一套 CLR 链
规则，因此把“沿前链逐撤销、每步先持久化补偿记录再落页”的循环集中在此：

1. 定位下一条要撤销的更新 ``target``（恢复时可能从一条已持久化的 CLR 的
   ``undo_next_lsn`` 接续，从而跳过已经补偿过的更新）；
2. 由宿主构造并持久化 CLR（断点在 CLR 落盘后触发）；
3. 把 CLR 的重做值写入内存页并推进页水位；
4. 允许该页落盘（断点在页落盘后触发）；
5. 沿被补偿更新的 ``prev_lsn`` 继续，直到链尾。

宿主通过回调提供“追加 CLR / 应用补偿 / 落页”三个动作，保证两个运行时
使用完全一致的顺序。
"""

from __future__ import annotations

from typing import Callable, Optional

from .records import CompensationRecord, UpdateRecord
from .storage import DiskState

# 回调签名：
#   append_clr(u)            -> 新建并持久化 CLR（含事务前链 prev_lsn）
#   apply_compensation(clr)  -> 把 clr.redo_value 写入缓冲页并更新页水位
#   flush_page(page_id)      -> 把缓冲页镜像持久化到磁盘（含断电钩子）
AppendClr = Callable[[UpdateRecord], CompensationRecord]
ApplyCompensation = Callable[[CompensationRecord], None]
FlushPage = Callable[[int], None]


def undo_chain(
    disk: DiskState,
    first_target_lsn: Optional[int],
    *,
    append_clr: AppendClr,
    apply_compensation: ApplyCompensation,
    flush_page: FlushPage,
) -> list[CompensationRecord]:
    """从 ``first_target_lsn`` 开始沿事务前链撤销，返回本次新建的 CLR 列表。

    若 ``first_target_lsn`` 为 ``None``/0（例如链上最后一条更新早已被
    持久化的 CLR 补偿），则不生成任何新 CLR —— 这是“已持久记录过的补偿
    不得再生成第二次”的核心保证。
    """

    created: list[CompensationRecord] = []
    target_lsn = first_target_lsn or 0

    while target_lsn:
        record = disk.record_at(target_lsn)
        if not isinstance(record, UpdateRecord):
            raise TypeError(
                f"撤销目标 LSN={target_lsn} 是 {record.kind} 记录，"
                "预期为 update；日志链可能被错误接续"
            )

        # 1) 先持久化补偿记录（回调内部追加日志并触发 log 断点）。
        clr = append_clr(record)
        created.append(clr)

        # 2) 再把补偿结果应用到内存页（CLR 的重做值 = 原更新前值）。
        apply_compensation(clr)

        # 3) 然后才允许该页落盘（触发 page 断点）。
        flush_page(clr.page_id)

        # 4) 沿该更新自带的事务前链走到下一条要撤销的记录。
        target_lsn = record.prev_lsn or 0

    return created
