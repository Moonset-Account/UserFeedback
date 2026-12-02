"""recovery_kernel —— 可注入断电点的数据库恢复教学内核。

公开 API 速览（详见 README.md）：

记录模型
    :class:`recovery_kernel.records.LogRecord` 及
    :class:`UpdateRecord` / :class:`CommitRecord` / :class:`AbortRecord` /
    :class:`CompensationRecord`，以及 ``record_to_dict`` / ``record_from_dict``。

稳定存储与断电
    :class:`recovery_kernel.storage.DiskState` / :class:`DiskPage` /
    :func:`build_disk` / :class:`FaultInjector` / :class:`PowerFailure` /
    :class:`PersistencePoint`。

执行与恢复
    :class:`recovery_kernel.engine.DatabaseEngine`
    :class:`recovery_kernel.recovery.RecoveryManager` / :class:`RecoveryReport` /
    :func:`analyze_log`。

校验与模拟
    :func:`recovery_kernel.verification.verify_final_state` /
    :func:`committed_image` / :class:`VerificationResult`
    :模块:`recovery_kernel.simulator`（演示场景与断点矩阵驱动）。
"""

from .records import (
    ABORT,
    CLR,
    COMMIT,
    UPDATE,
    AbortRecord,
    CommitRecord,
    CompensationRecord,
    LogRecord,
    RecoveryError,
    UpdateRecord,
    log_from_dicts,
    log_to_dicts,
    make_abort,
    make_clr,
    make_commit,
    make_update,
    record_from_dict,
    record_to_dict,
)
from .storage import (
    DiskPage,
    DiskState,
    FaultInjector,
    PersistencePoint,
    PowerFailure,
    build_disk,
)
from .engine import DatabaseEngine
from .recovery import RecoveryManager, RecoveryReport, TxnAnalysis, analyze_log
from .verification import VerificationResult, committed_image, verify_final_state

__version__ = "1.0.0"

__all__ = [
    # records
    "LogRecord",
    "UpdateRecord",
    "CommitRecord",
    "AbortRecord",
    "CompensationRecord",
    "RecoveryError",
    "UPDATE",
    "COMMIT",
    "ABORT",
    "CLR",
    "record_to_dict",
    "record_from_dict",
    "log_to_dicts",
    "log_from_dicts",
    "make_update",
    "make_commit",
    "make_abort",
    "make_clr",
    # storage / faults
    "DiskPage",
    "DiskState",
    "build_disk",
    "FaultInjector",
    "PowerFailure",
    "PersistencePoint",
    # engine / recovery
    "DatabaseEngine",
    "RecoveryManager",
    "RecoveryReport",
    "TxnAnalysis",
    "analyze_log",
    # verification
    "VerificationResult",
    "committed_image",
    "verify_final_state",
    "__version__",
]
