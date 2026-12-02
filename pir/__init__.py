"""双服务器 XOR 私有信息检索（PIR）带版本快照校正。

公开 API：
- ChangeEntry / ChangeLog：面向所有读者发布的变更日志。
- ArchiveServer：独立的档案保管方应答接口。
- PirClient：客户端，随机源可注入。
- 异常：UnknownSnapshotError, BrokenChainError（日志侧）；
  UncorrectableSnapshotError, InconsistentBranchError（客户端侧）。
"""

from .changelog import (
    ChangeEntry,
    ChangeLog,
    UnknownSnapshotError,
    DuplicateSnapshotError,
)
from .server import ArchiveServer
from .client import (
    PirClient,
    UncorrectableSnapshotError,
    InconsistentBranchError,
)

__all__ = [
    "ChangeEntry",
    "ChangeLog",
    "UnknownSnapshotError",
    "DuplicateSnapshotError",
    "ArchiveServer",
    "PirClient",
    "UncorrectableSnapshotError",
    "InconsistentBranchError",
]
