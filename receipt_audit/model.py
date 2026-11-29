"""合成事件的领域模型。

时间统一使用整数合成时钟（分钟刻度），不使用任何真实时间。

- :class:`Handover`：审批席位的交接版本，版本号在 ``at`` 时刻生效。
- :class:`Duty`：当班身份区间（正班 / 临时代班 / 补班），半开区间
  ``[start, end)``；代班可在中途撤销（``revoked_at``）。
- :class:`Request`：等待签认的请求，含是否需要两人确认与请求代次。
- :class:`Receipt`：某个当班身份对某请求发出的回执，引用其看到的版本；
  回执可先发出、后读回（``arrival_at`` 表示读回到达时间）。
- :class:`Decision`：单张回执的核对结论。
"""

from __future__ import annotations

from dataclasses import dataclass, field

# 当班类型
DUTY_REGULAR = "regular"
DUTY_SUBSTITUTE = "substitute"
DUTY_MAKEUP = "makeup"
DUTY_TYPES = frozenset({DUTY_REGULAR, DUTY_SUBSTITUTE, DUTY_MAKEUP})

# 采纳依据
BASIS_CURRENT = "current_version"
BASIS_STALE_GRACE = "stale_within_grace"

# 拒绝原因
REASON_UNKNOWN_VERSION = "unknown_version"
REASON_VERSION_FUTURE = "version_not_effective_yet"
REASON_GRACE_EXPIRED = "stale_grace_expired"
REASON_REISSUED = "stale_used_for_reissued_request"
REASON_NOT_ON_DUTY = "identity_not_on_duty"
REASON_SUBSTITUTE_REVOKED = "substitute_revoked_mid_shift"
REASON_UNKNOWN_REQUEST = "unknown_request"
REASON_DUPLICATE_IDENTITY = "duplicate_identity"

ACCEPT_REASONS = frozenset({BASIS_CURRENT, BASIS_STALE_GRACE})
REJECT_REASONS = frozenset(
    {
        REASON_UNKNOWN_VERSION,
        REASON_VERSION_FUTURE,
        REASON_GRACE_EXPIRED,
        REASON_REISSUED,
        REASON_NOT_ON_DUTY,
        REASON_SUBSTITUTE_REVOKED,
        REASON_UNKNOWN_REQUEST,
        REASON_DUPLICATE_IDENTITY,
    }
)


@dataclass(frozen=True)
class Handover:
    """席位交接版本。

    :param version: 版本号，必须为非负整数，同一席位内唯一递增。
    :param at: 生效时间（含）。
    """

    version: int
    at: int

    def __post_init__(self) -> None:
        if not isinstance(self.version, int) or isinstance(self.version, bool):
            raise TypeError("version 必须为整数")
        if self.version < 0:
            raise ValueError("version 不能为负数")
        if not isinstance(self.at, int) or isinstance(self.at, bool):
            raise TypeError("at 必须为整数合成时间")


@dataclass(frozen=True)
class Duty:
    """当班身份区间。

    半开区间 ``[start, end)``：``start`` 时刻当班、``end`` 时刻已下班。
    临时代班可被中途撤销，撤销时刻起（含）该身份不再当班。
    """

    identity: str
    start: int
    end: int
    kind: str = DUTY_REGULAR
    revoked_at: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.identity, str) or not self.identity:
            raise ValueError("identity 必须为非空字符串")
        if not isinstance(self.start, int) or isinstance(self.start, bool):
            raise TypeError("start 必须为整数合成时间")
        if not isinstance(self.end, int) or isinstance(self.end, bool):
            raise TypeError("end 必须为整数合成时间")
        if self.start >= self.end:
            raise ValueError("当班区间必须满足 start < end")
        if self.kind not in DUTY_TYPES:
            raise ValueError(f"未知当班类型: {self.kind}")
        if self.revoked_at is not None:
            if not isinstance(self.revoked_at, int) or isinstance(
                self.revoked_at, bool
            ):
                raise TypeError("revoked_at 必须为整数合成时间或 None")
            if not self.start < self.revoked_at <= self.end:
                raise ValueError("revoked_at 必须落在 (start, end] 内")
            if self.kind != DUTY_SUBSTITUTE:
                raise ValueError("仅临时代班允许中途撤销")

    @property
    def active_end(self) -> int:
        """实际当班的右边界（不含）。"""
        return self.revoked_at if self.revoked_at is not None else self.end

    def active_at(self, t: int) -> bool:
        """时刻 ``t``（含左不含右）该身份是否当班。"""
        return self.start <= t < self.active_end


@dataclass(frozen=True)
class Request:
    """等待签认的请求。

    :param request_id: 请求标识；同一事项重新发起时使用新的 ``request_id``。
    :param issued_at: 签发时间。
    :param requires_two: 是否需要两个独立当班身份确认。
    :param generation: 请求代次，首次为 1，重新发起递增。
    :param superseded_at: 被后续重新发起取代的时刻；``None`` 表示当前仍有效。
    """

    request_id: str
    issued_at: int
    requires_two: bool = False
    generation: int = 1
    superseded_at: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.request_id, str) or not self.request_id:
            raise ValueError("request_id 必须为非空字符串")
        if not isinstance(self.issued_at, int) or isinstance(self.issued_at, bool):
            raise TypeError("issued_at 必须为整数合成时间")
        if not isinstance(self.requires_two, bool):
            raise TypeError("requires_two 必须为布尔值")
        if not isinstance(self.generation, int) or isinstance(self.generation, bool):
            raise ValueError("generation 必须为整数")
        if self.generation < 1:
            raise ValueError("generation 至少为 1")
        if self.superseded_at is not None:
            if not isinstance(self.superseded_at, int) or isinstance(
                self.superseded_at, bool
            ):
                raise TypeError("superseded_at 必须为整数合成时间或 None")
            if self.superseded_at <= self.issued_at:
                raise ValueError("superseded_at 必须晚于 issued_at")


@dataclass(frozen=True)
class Receipt:
    """一张签认回执（合成事件）。

    :param receipt_id: 回执标识。
    :param request_id: 回执针对的请求。
    :param identity: 发出回执的当班身份。
    :param issued_at: 回执发出时间（以该时刻的当班状态为准）。
    :param ref_version: 回执引用的席位交接版本。
    :param arrival_at: 读回到达时间，缺省与发出时间相同（即时读回）。
    """

    receipt_id: str
    request_id: str
    identity: str
    issued_at: int
    ref_version: int
    arrival_at: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.receipt_id, str) or not self.receipt_id:
            raise ValueError("receipt_id 必须为非空字符串")
        if not isinstance(self.request_id, str) or not self.request_id:
            raise ValueError("request_id 必须为非空字符串")
        if not isinstance(self.identity, str) or not self.identity:
            raise ValueError("identity 必须为非空字符串")
        if not isinstance(self.issued_at, int) or isinstance(self.issued_at, bool):
            raise TypeError("issued_at 必须为整数合成时间")
        if not isinstance(self.ref_version, int) or isinstance(
            self.ref_version, bool
        ):
            raise TypeError("ref_version 必须为整数")
        if self.ref_version < 0:
            raise ValueError("ref_version 不能为负数")
        arrival = self.issued_at if self.arrival_at is None else self.arrival_at
        if not isinstance(arrival, int) or isinstance(arrival, bool):
            raise TypeError("arrival_at 必须为整数合成时间或 None")
        if arrival < self.issued_at:
            raise ValueError("读回到达时间不能早于回执发出时间")
        # dataclass 是 frozen 的，用 object.__setattr__ 归一化缺省值
        object.__setattr__(self, "arrival_at", arrival)


@dataclass(frozen=True)
class Decision:
    """单张回执的核对结论。"""

    receipt_id: str
    identity: str
    accepted: bool
    reason: str
    ref_version: int
    basis_version: int | None = None
    detail: str = ""

    def __post_init__(self) -> None:
        if self.accepted and self.reason not in ACCEPT_REASONS:
            raise ValueError(f"采纳结论的依据非法: {self.reason}")
        if not self.accepted and self.reason not in REJECT_REASONS:
            raise ValueError(f"拒绝结论的原因非法: {self.reason}")
        if self.accepted and self.basis_version is None:
            raise ValueError("采纳结论必须给出 basis_version")


@dataclass(frozen=True)
class Adoption:
    """被采纳的签认及其版本依据。"""

    receipt_id: str
    identity: str
    basis: str
    ref_version: int
    basis_version: int


@dataclass(frozen=True)
class Rejection:
    """被驳回的回执及原因。"""

    receipt_id: str
    identity: str
    reason: str
    ref_version: int
    detail: str = ""


@dataclass(frozen=True)
class RequestAudit:
    """单个请求的核对结果。"""

    request_id: str
    required_confirmations: int
    adopted: tuple[Adoption, ...] = field(default_factory=tuple)
    rejected: tuple[Rejection, ...] = field(default_factory=tuple)
    satisfied: bool = False

    @property
    def basis_versions(self) -> tuple[int, ...]:
        """采纳签认实际依据的版本（去重、升序）。"""
        return tuple(sorted({a.basis_version for a in self.adopted}))
