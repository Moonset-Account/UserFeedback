"""核对库的数据模型。

设计约定（README「语义与规则」中有同样的文字说明）：

1. 能力按 *语义名* 识别。每种架构自带一张「编号 -> 语义名」映射，
   裸编号本身不参与跨架构比较；同一编号在不同架构映射到不同语义名时
   属于两个不同能力（见 :func:`capaudit.engine.Reconciler.number_collisions`）。
2. 服务构成进程森林（``parent`` 指向父服务进程）。子服务继承父服务的
   有效能力，可在继承链上清除（clear）已继承的能力，也可以自带直接
   授权或模式条件授权。
3. 所有引用了架构内未声明编号的条目都不参与有效能力计算，统一记入
   「待核」清单；未知架构同样记为待核，核对过程不抛异常。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class GrantKind(str, Enum):
    """授权来源类型。"""

    INHERITED = "inherited"        # 从父服务进程继承
    DIRECT = "direct"              # 服务自身声明的直接授权
    MODE_CONDITIONAL = "mode"      # 仅在指定运行模式下生效的授权


class PendingKind(str, Enum):
    """待核条目的类别。"""

    UNKNOWN_ARCH = "unknown_arch"          # 包中未声明的架构
    UNDECLARED_NUMBER = "undeclared_number"  # 编号不在架构能力映射中
    UNKNOWN_PARENT = "unknown_parent"      # 父服务进程不存在
    PARENT_CYCLE = "parent_cycle"          # 父服务链构成环


@dataclass(frozen=True)
class PendingItem:
    """一条待核记录：核对器无法自动判定的声明。"""

    kind: PendingKind
    detail: str
    architecture: Optional[str] = None
    service: Optional[str] = None
    number: Optional[int] = None
    where: Optional[str] = None  # grants / mode_grants / clears / minimum


@dataclass(frozen=True)
class ServiceSpec:
    """单个服务进程的原始声明。

    所有编号均为架构本地的裸编号；是否合法由核对器对照
    :attr:`ArchitectureSpec.capability_map` 判定。
    """

    name: str
    parent: Optional[str] = None
    grants: tuple[int, ...] = ()                       # 直接授权编号
    mode_grants: tuple[tuple[str, tuple[int, ...]], ...] = ()
    # 形如 (("boot", (12,)), ("maint", (3,)))
    clears: tuple[int, ...] = ()                       # 从继承链清除的编号
    minimum: tuple[int, ...] = ()                      # 获准的最小能力编号
    modes: Optional[tuple[str, ...]] = None            # 该进程运行的模式；None 表示全模式


@dataclass(frozen=True)
class ArchitectureSpec:
    """一种硬件架构的完整能力声明。"""

    name: str
    capability_map: dict[int, str]          # 裸编号 -> 能力语义名
    services: dict[str, ServiceSpec] = field(default_factory=dict)


@dataclass(frozen=True)
class Package:
    """一个发布包：若干架构的服务清单。"""

    architectures: dict[str, ArchitectureSpec]


@dataclass(frozen=True)
class GrantOrigin:
    """一条能力的来源溯源链上的单跳。"""

    kind: GrantKind
    service: str                       # 持有该授权的服务
    mode: Optional[str] = None         # MODE_CONDITIONAL 时的模式
    number: Optional[int] = None       # 该服务声明时使用的本地编号


@dataclass(frozen=True)
class CapabilityState:
    """某服务对某条能力（语义名）的有效状态与溯源。"""

    semantic: str
    origins: tuple[GrantOrigin, ...]   # 从最初授权点到当前服务的完整链路

    @property
    def effective(self) -> bool:
        return bool(self.origins)


@dataclass(frozen=True)
class ExcessFinding:
    """一条超额能力及其继承/授权路径说明。"""

    service: str
    semantic: str
    number: Optional[int]               # 该服务引用此能力时使用的本地编号
    inheritance_chain: tuple[GrantOrigin, ...]
    explanation: str                    # 人类可读的继承路径说明


@dataclass(frozen=True)
class RemovalFinding:
    """一条实际已撤去的授权（子服务清除了继承来的能力）。"""

    service: str
    semantic: str
    number: int                         # clear 声明使用的本地编号
    cleared_from: str                   # 最初授权该能力的祖先服务
    explanation: str


@dataclass(frozen=True)
class ServiceAudit:
    """单个服务的核对结果。"""

    service: str
    effective: dict[str, CapabilityState]
    minimum_semantics: frozenset[str]
    excess: tuple[ExcessFinding, ...]
    removals: tuple[RemovalFinding, ...]
    pending: tuple[PendingItem, ...]


@dataclass(frozen=True)
class AuditReport:
    """一次（架构, 运行模式）核对的完整报告。"""

    architecture: Optional[str]         # 未知架构时为 None
    mode: str
    services: dict[str, ServiceAudit]
    pending: tuple[PendingItem, ...]
    number_collisions: tuple[tuple[int, tuple[tuple[str, str], ...]], ...]

    def all_excess(self) -> tuple[ExcessFinding, ...]:
        out: list[ExcessFinding] = []
        for audit in self.services.values():
            out.extend(audit.excess)
        return tuple(out)

    def all_removals(self) -> tuple[RemovalFinding, ...]:
        out: list[RemovalFinding] = []
        for audit in self.services.values():
            out.extend(audit.removals)
        return tuple(out)


@dataclass(frozen=True)
class StaleAncestorFinding:
    """模式切换后，仍依赖旧祖先进程（新模式下已停用）的能力。"""

    service: str
    semantic: str
    nearest_stale_ancestor: str
    inactive_chain: tuple[str, ...]     # 从最近停用祖先到该服务的链
    origins: tuple[GrantOrigin, ...]
    explanation: str


@dataclass(frozen=True)
class ReconfirmFinding:
    """模式切换后需要重新确认的能力（授权带旧模式条件）。"""

    service: str
    semantic: str
    grant_service: str
    granted_mode: str
    number: Optional[int]
    explanation: str


@dataclass(frozen=True)
class SwitchReport:
    """运行模式切换核对报告。"""

    architecture: Optional[str]
    old_mode: str
    new_mode: str
    stale_ancestor: tuple[StaleAncestorFinding, ...]
    reconfirm: tuple[ReconfirmFinding, ...]
    pending: tuple[PendingItem, ...]
    old_audit: AuditReport
    new_audit: AuditReport
