"""capaudit — 多硬件架构服务能力声明核对库。

公开 API：
    Package / ArchitectureSpec / ServiceSpec        —— 输入数据模型
    Reconciler                                      —— 核对引擎
    AuditReport / SwitchReport                      —— 核对结果模型
    load_package                                    —— 从普通字典装载发布清单
    PendingKind / GrantKind                         —— 枚举
"""

from .models import (
    ArchitectureSpec,
    AuditReport,
    CapabilityState,
    ExcessFinding,
    GrantKind,
    GrantOrigin,
    Package,
    PendingItem,
    PendingKind,
    ReconfirmFinding,
    RemovalFinding,
    ServiceAudit,
    ServiceSpec,
    StaleAncestorFinding,
    SwitchReport,
)
from .loader import load_package
from .engine import Reconciler

__all__ = [
    "ArchitectureSpec",
    "AuditReport",
    "CapabilityState",
    "ExcessFinding",
    "GrantKind",
    "GrantOrigin",
    "Package",
    "PendingItem",
    "PendingKind",
    "ReconfirmFinding",
    "RemovalFinding",
    "Reconciler",
    "ServiceAudit",
    "ServiceSpec",
    "StaleAncestorFinding",
    "SwitchReport",
    "load_package",
]

__version__ = "1.0.0"
