"""接收端的数据模型、事件与判定原因常量。

时间全部使用整数毫秒；时隙号（slot）即公告序号，从 0 开始。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

# ---------------------------------------------------------------------------
# 事件类型
# ---------------------------------------------------------------------------
EVENT_REJECTED = "rejected"                  # 分组/密钥在准入或认证环节被拒
EVENT_REPLAY = "replay"                      # 重放轨迹（含迟到披露、跨链同序号）
EVENT_KEY_ACCEPTED = "key_accepted"          # 披露密钥被链验证接受
EVENT_KEY_DUPLICATE = "key_duplicate"        # 同一时隙重复披露且内容一致
EVENT_KEY_CONFLICT = "key_conflict"          # 同一时隙重复披露但内容冲突
EVENT_KEY_LATE = "key_late"                  # 迟到披露：时隙已出保留窗口
EVENT_HANDOVER_CONFIRMED = "handover_confirmed"
EVENT_HANDOVER_BUFFERED = "handover_buffered"
EVENT_GENERATION_SWITCHED = "generation_switched"
EVENT_CLOCK = "clock"

# ---------------------------------------------------------------------------
# 拒绝 / 缺失原因
# ---------------------------------------------------------------------------
REASON_LATE_ARRIVAL = "late_arrival"                 # 到达上界不严格早于披露时刻
REASON_KEY_ALREADY_KNOWN = "key_already_known"       # 准入时密钥已披露（安全规则）
REASON_BAD_TAG = "bad_tag"                           # MAC 标签校验失败
REASON_KEY_UNDISCLOSED = "key_undisclosed"           # 出窗口时密钥仍未披露
REASON_NO_PACKET = "no_packet"                       # 出窗口时根本没有候验分组
REASON_DUPLICATE = "duplicate"                       # 同世代同时隙重复分组
REASON_CONFLICT = "conflict"                         # 同世代同时隙内容冲突
REASON_UNKNOWN_GENERATION = "unknown_generation"     # 换链未确认即出现新世代
REASON_SLOT_BEYOND_BOUNDARY = "slot_beyond_boundary" # 时隙超出链长度
REASON_REJECTED_PACKET = "rejected_packet"           # 此前已判定拒绝的分组再次到达
REASON_BAD_KEY = "bad_key"                           # 密钥过不了摘要链
REASON_HANDOVER_UNBOUND = "handover_unbound"         # 换链未绑定已确认承诺/世代


@dataclass(frozen=True)
class ChainConfig:
    """一条摘要链的静态参数。

    :param generation: 分组世代（链代号），首链为 0。
    :param commitment: 单向摘要链承诺 C = K_0 的摘要形象。
    :param slot_length_ms: 时隙长度 T（毫秒）。
    :param disclosure_delay: 披露延迟 d（个时隙）：时隙 s 的密钥在时隙 s+d 公布，
        对应绝对披露时刻 ``(s + d) * T``。
    :param retention_window: 公告保留窗口 W（个时隙）。
        时隙 s 在时钟越过 ``(s + d + W) * T`` 后关闭。
    :param max_slot: 链上最大时隙号（链长 - 1）。
    """

    generation: int
    commitment: bytes
    slot_length_ms: int
    disclosure_delay: int
    retention_window: int
    max_slot: int

    def __post_init__(self) -> None:
        if self.slot_length_ms <= 0:
            raise ValueError("slot_length_ms 必须为正整数")
        if self.disclosure_delay < 1:
            raise ValueError("disclosure_delay 至少为 1")
        if self.retention_window < 0:
            raise ValueError("retention_window 不能为负")
        if self.generation < 0 or self.max_slot < 0:
            raise ValueError("generation 与 max_slot 不能为负")
        if not isinstance(self.commitment, bytes) or len(self.commitment) == 0:
            raise ValueError("commitment 必须是非空字节串")

    def disclosure_time_ms(self, slot: int) -> int:
        """时隙 ``slot`` 的密钥披露绝对时刻（毫秒）。"""
        return (slot + self.disclosure_delay) * self.slot_length_ms

    def close_time_ms(self, slot: int) -> int:
        """时隙 ``slot`` 离开保留窗口、被强制关闭的时刻（毫秒）。"""
        return (
            slot + self.disclosure_delay + self.retention_window
        ) * self.slot_length_ms


@dataclass(frozen=True)
class Packet:
    """带认证标签的公告分组（密钥公布前到达并被缓存）。"""

    generation: int
    slot: int
    payload: bytes
    tag: str
    arrival_lower_ms: int   # 本机对发送方时刻的可信下界
    arrival_upper_ms: int   # 本机对发送方时刻的可信上界

    def __post_init__(self) -> None:
        if self.arrival_lower_ms > self.arrival_upper_ms:
            raise ValueError("到达可信下界不能大于上界")
        if self.slot < 0:
            raise ValueError("slot 不能为负")
        if not isinstance(self.payload, bytes):
            raise ValueError("payload 必须是字节串")


@dataclass(frozen=True)
class KeyPacket:
    """一次密钥公布；可乱序、重复或跳过若干时隙。"""

    generation: int
    slot: int
    key: bytes


@dataclass(frozen=True)
class HandoverPacket:
    """换链交接分组：在旧链上认证，绑定新链承诺与世代。"""

    old_generation: int
    anchor_slot: int                 # 承载交接的旧链时隙
    new_generation: int
    new_commitment: bytes
    new_max_slot: int
    new_disclosure_delay: int
    new_retention_window: int
    tag: str

    def __post_init__(self) -> None:
        if self.new_generation != self.old_generation + 1:
            raise ValueError("换链世代必须严格递增 1")
        if not isinstance(self.new_commitment, bytes):
            raise ValueError("new_commitment 必须是字节串")


@dataclass(frozen=True)
class Release:
    """向应用有序释放的一条已认证消息。"""

    generation: int
    slot: int
    payload: bytes


@dataclass(frozen=True)
class MissingRecord:
    """缺口超过保留窗口后形成的带原因缺失记录。"""

    generation: int
    slot: int
    reason: str


@dataclass(frozen=True)
class Event:
    """通用事件（拒绝、密钥接受、时钟等）。"""

    kind: str
    generation: Optional[int] = None
    slot: Optional[int] = None
    reason: Optional[str] = None
    detail: str = ""


@dataclass(frozen=True)
class ReplayEvent:
    """重放轨迹事件。

    :param replay_type: ``late_disclosure`` 或 ``cross_chain_same_slot``
        或普通 ``duplicate`` / ``rejected_redelivery``。
    """

    replay_type: str
    generation: int
    slot: int
    detail: str
    observed_at_ms: int


@dataclass(frozen=True)
class RejectedEvent:
    kind: str = field(default=EVENT_REJECTED)
    generation: Optional[int] = None
    slot: Optional[int] = None
    reason: Optional[str] = None
    detail: str = ""


@dataclass(frozen=True)
class KeyEvent:
    kind: str
    generation: int
    slot: int
    detail: str = ""


@dataclass(frozen=True)
class HandoverConfirmedEvent:
    old_generation: int
    new_generation: int
    anchor_slot: int
    new_commitment: bytes
    detail: str = ""
    kind: str = EVENT_HANDOVER_CONFIRMED


@dataclass(frozen=True)
class GenerationSwitchedEvent:
    generation: int
    detail: str = ""
    kind: str = EVENT_GENERATION_SWITCHED


@dataclass(frozen=True)
class ClockEvent:
    clock_high_water_ms: int
    detail: str = ""
    kind: str = EVENT_CLOCK
