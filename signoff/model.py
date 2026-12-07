"""领域模型与序列化工具。

字符区间统一采用 Python 字符串的 Unicode 码点偏移、半开区间 ``[start, end)``
（对中文文本即“第 start 个字符到第 end-1 个字符”）。时间统一为秒级数值
（``int`` / ``float`` 均可，内部按浮点参与比较），时间轴为各端上报的同一
单调时钟即可；库本身不读取系统时钟，所有“确认时间”由调用方显式传入。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, fields, is_dataclass
from typing import Any, Optional


class LedgerError(ValueError):
    """输入数据不满足库的契约时抛出（未知会话 / 越界区间 / 重复 ID 等）。"""


# ---------------------------------------------------------------------------
# 序列化辅助
# ---------------------------------------------------------------------------

def _json_default(obj: Any) -> Any:
    if is_dataclass(obj):
        return to_plain(obj)
    if isinstance(obj, (set, tuple)):
        return list(obj)
    raise TypeError(f"不可序列化的对象: {type(obj)!r}")


def canonical_json(obj: Any) -> str:
    """确定性 JSON 字符串（键排序、无空白、中文不转义），用于指纹。"""
    return json.dumps(
        to_plain(obj),
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        default=_json_default,
    )


def fingerprint(obj: Any) -> str:
    """对任意可序列化载荷计算 sha256 指纹（十六进制）。"""
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def to_plain(obj: Any) -> Any:
    """把 dataclass / 嵌套容器递归转换为纯 dict / list / 标量。"""
    if is_dataclass(obj):
        return {f.name: to_plain(getattr(obj, f.name)) for f in fields(obj)}
    if isinstance(obj, dict):
        return {k: to_plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_plain(v) for v in obj]
    return obj


def _as_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise LedgerError(f"{name} 必须是整数码点偏移，收到 {value!r}")
    return value


def _as_time(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LedgerError(f"{name} 必须是秒级数值，收到 {value!r}")
    return float(value)


def _nonempty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise LedgerError(f"{name} 必须是非空字符串，收到 {value!r}")
    return value


# ---------------------------------------------------------------------------
# 基础值对象
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CharRange:
    """某段落某个稳定版本上的半开字符区间 ``[start, end)``。"""

    paragraph_id: str
    version: str
    start: int
    end: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "paragraph_id", _nonempty_str(self.paragraph_id, "paragraph_id"))
        object.__setattr__(self, "version", _nonempty_str(self.version, "version"))
        s = _as_int(self.start, "CharRange.start")
        e = _as_int(self.end, "CharRange.end")
        if s < 0 or e <= s:
            raise LedgerError(
                f"非法字符区间 [{s}, {e})：要求 0 <= start < end（段落 {self.paragraph_id}@{self.version}）"
            )
        object.__setattr__(self, "start", s)
        object.__setattr__(self, "end", e)

    @property
    def length(self) -> int:
        return self.end - self.start

    def same_anchor(self, other: "CharRange") -> bool:
        return (
            self.paragraph_id == other.paragraph_id
            and self.version == other.version
        )

    def overlap(self, other: "CharRange") -> Optional["CharRange"]:
        """返回与另一个同锚点区间的正长度交集；不相交 / 仅端点相接返回 None。"""
        if not self.same_anchor(other):
            return None
        s, e = max(self.start, other.start), min(self.end, other.end)
        if e <= s:
            return None
        return CharRange(self.paragraph_id, self.version, s, e)

    def to_dict(self) -> dict[str, Any]:
        return to_plain(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CharRange":
        return cls(
            paragraph_id=data["paragraph_id"],
            version=data["version"],
            start=data["start"],
            end=data["end"],
        )


@dataclass(frozen=True)
class ParagraphVersion:
    """段落的一个稳定版本及其完整文本。字符区间都相对该文本的码点偏移。"""

    paragraph_id: str
    version: str
    text: str

    def __post_init__(self) -> None:
        _nonempty_str(self.paragraph_id, "paragraph_id")
        _nonempty_str(self.version, "version")
        if not isinstance(self.text, str):
            raise LedgerError("ParagraphVersion.text 必须是字符串")

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    def slice(self, start: int, end: int) -> str:
        return self.text[start:end]

    def to_dict(self) -> dict[str, Any]:
        return to_plain(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ParagraphVersion":
        return cls(
            paragraph_id=data["paragraph_id"],
            version=data["version"],
            text=data["text"],
        )


@dataclass(frozen=True)
class Clause:
    """关键条款（需达到规定时长才算已读）绑定到的段落版本与字符区间。"""

    clause_id: str
    paragraph_id: str
    version: str
    start: int
    end: int
    required_seconds: float
    label: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "clause_id", _nonempty_str(self.clause_id, "clause_id"))
        object.__setattr__(self, "paragraph_id", _nonempty_str(self.paragraph_id, "paragraph_id"))
        object.__setattr__(self, "version", _nonempty_str(self.version, "version"))
        s = _as_int(self.start, "Clause.start")
        e = _as_int(self.end, "Clause.end")
        if s < 0 or e <= s:
            raise LedgerError(f"条款 {self.clause_id} 非法区间 [{s}, {e})")
        object.__setattr__(self, "start", s)
        object.__setattr__(self, "end", e)
        r = _as_time(self.required_seconds, "required_seconds")
        if r <= 0:
            raise LedgerError(f"条款 {self.clause_id} 的 required_seconds 必须为正数")
        object.__setattr__(self, "required_seconds", r)
        if not isinstance(self.label, str):
            raise LedgerError("Clause.label 必须是字符串")

    @property
    def length(self) -> int:
        return self.end - self.start

    def binding_key(self) -> tuple[str, str, str, int, int]:
        """绑定坐标的唯一键（条款 id + 段落版本 + 区间）。"""
        return (self.clause_id, self.paragraph_id, self.version, self.start, self.end)

    def content_key(self, paragraph: ParagraphVersion) -> str:
        return hashlib.sha256(paragraph.slice(self.start, self.end).encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return to_plain(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Clause":
        return cls(
            clause_id=data["clause_id"],
            paragraph_id=data["paragraph_id"],
            version=data["version"],
            start=data["start"],
            end=data["end"],
            required_seconds=data["required_seconds"],
            label=data.get("label", ""),
        )


@dataclass(frozen=True)
class Session:
    """一次已认证阅读会话，绑定一台设备。

    换设备即换 session（也可能是同一用户在自助屏重新认证得到的新会话）；
    未认证会话的观察不产生凭据。
    """

    session_id: str
    device_id: str
    authenticated: bool = True
    note: str = ""

    def __post_init__(self) -> None:
        _nonempty_str(self.session_id, "session_id")
        _nonempty_str(self.device_id, "device_id")
        if not isinstance(self.authenticated, bool):
            raise LedgerError("Session.authenticated 必须是 bool")
        if not isinstance(self.note, str):
            raise LedgerError("Session.note 必须是字符串")

    def to_dict(self) -> dict[str, Any]:
        return to_plain(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Session":
        return cls(
            session_id=data["session_id"],
            device_id=data["device_id"],
            authenticated=data.get("authenticated", True),
            note=data.get("note", ""),
        )


@dataclass(frozen=True)
class VisibilityReport:
    """设备上“每次真正可见的内容”的一条持续片段上报。

    表示在 ``[start, end)`` 时间内，``ranges`` 中的字符窗口确实在屏幕上
    可见（已由设备侧曝光 / 可见性检测确认，而非仅页面加载）。一次滚动
    会产生多条前后相邻、字符窗口互相重叠的上报。
    """

    observation_id: str
    session_id: str
    start: float
    end: float
    ranges: tuple[CharRange, ...] = field(default_factory=tuple)
    note: str = ""

    def __post_init__(self) -> None:
        _nonempty_str(self.observation_id, "observation_id")
        _nonempty_str(self.session_id, "session_id")
        s = _as_time(self.start, "VisibilityReport.start")
        e = _as_time(self.end, "VisibilityReport.end")
        if e < s:
            raise LedgerError(
                f"观察 {self.observation_id} 时间倒置: start={s} > end={e}"
            )
        object.__setattr__(self, "start", s)
        object.__setattr__(self, "end", e)
        if not isinstance(self.ranges, (list, tuple)):
            raise LedgerError("VisibilityReport.ranges 必须是 CharRange 列表")
        norm: list[CharRange] = []
        for r in self.ranges:
            if not isinstance(r, CharRange):
                raise LedgerError("VisibilityReport.ranges 元素必须是 CharRange")
            norm.append(r)
        object.__setattr__(self, "ranges", tuple(norm))
        if not isinstance(self.note, str):
            raise LedgerError("VisibilityReport.note 必须是字符串")

    def to_dict(self) -> dict[str, Any]:
        return {
            "observation_id": self.observation_id,
            "session_id": self.session_id,
            "start": self.start,
            "end": self.end,
            "ranges": [r.to_dict() for r in self.ranges],
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "VisibilityReport":
        return cls(
            observation_id=data["observation_id"],
            session_id=data["session_id"],
            start=data["start"],
            end=data["end"],
            ranges=[CharRange.from_dict(r) for r in data.get("ranges", [])],
            note=data.get("note", ""),
        )


@dataclass(frozen=True)
class Occlusion:
    """遮挡时段（弹窗、锁屏、前台应用、遮罩等）。

    * ``session_id=None`` 表示对所有会话 / 设备生效；否则只作用于该会话。
    * ``ranges=None`` 表示遮挡覆盖全部可见内容；否则只遮挡列出的字符区间
      （需与被评估条款同锚点才会产生切分）。
    """

    occlusion_id: str
    start: float
    end: float
    session_id: Optional[str] = None
    ranges: Optional[tuple[CharRange, ...]] = None
    reason: str = ""

    def __post_init__(self) -> None:
        _nonempty_str(self.occlusion_id, "occlusion_id")
        s = _as_time(self.start, "Occlusion.start")
        e = _as_time(self.end, "Occlusion.end")
        if e < s:
            raise LedgerError(f"遮挡 {self.occlusion_id} 时间倒置: {s} > {e}")
        object.__setattr__(self, "start", s)
        object.__setattr__(self, "end", e)
        if self.session_id is not None:
            _nonempty_str(self.session_id, "Occlusion.session_id")
        if self.ranges is not None:
            if not isinstance(self.ranges, (list, tuple)):
                raise LedgerError("Occlusion.ranges 必须是 CharRange 列表或 None")
            norm = tuple(r if isinstance(r, CharRange) else CharRange.from_dict(r)
                         for r in self.ranges)
            object.__setattr__(self, "ranges", norm)
        if not isinstance(self.reason, str):
            raise LedgerError("Occlusion.reason 必须是字符串")

    def to_dict(self) -> dict[str, Any]:
        return {
            "occlusion_id": self.occlusion_id,
            "start": self.start,
            "end": self.end,
            "session_id": self.session_id,
            "ranges": None if self.ranges is None else [r.to_dict() for r in self.ranges],
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Occlusion":
        ranges = data.get("ranges")
        return cls(
            occlusion_id=data["occlusion_id"],
            start=data["start"],
            end=data["end"],
            session_id=data.get("session_id"),
            ranges=None if ranges is None else [CharRange.from_dict(r) for r in ranges],
            reason=data.get("reason", ""),
        )


# ---------------------------------------------------------------------------
# 引擎输出
# ---------------------------------------------------------------------------

@dataclass
class Episode:
    """同一已认证会话内一条由重叠窗口接续而成的连续阅读片段。"""

    episode_id: str
    clause_id: str
    session_id: str
    device_id: str
    atom_ids: list[str]
    observation_ids: list[str]
    time_start: float
    time_end: float
    dwell_seconds: float
    covered_ranges: list[list[int]]
    covers_full_clause: bool
    qualifies: bool
    link_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return to_plain(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Episode":
        return cls(**{f.name: data[f.name] for f in fields(cls) if f.name in data})


@dataclass
class SessionEvaluation:
    session_id: str
    device_id: str
    authenticated: bool
    atom_count: int
    episodes: list[Episode]
    best_dwell_seconds: float
    best_full_cover: bool
    best_covered_ranges: list[list[int]]
    uncovered_ranges: list[list[int]]

    def to_dict(self) -> dict[str, Any]:
        return to_plain(self)


@dataclass
class ClauseEvaluation:
    clause_id: str
    paragraph_id: str
    version: str
    start: int
    end: int
    required_seconds: float
    cutoff: Optional[float]
    gap_tolerance: float
    satisfied_by_engine: bool
    never_visible_ranges: list[list[int]]
    sessions: list[SessionEvaluation]
    unauthenticated_observation_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return to_plain(self)


@dataclass
class ReadCredential:
    """一条已完成关键条款的签认凭据（确定性 ID，可重放复算）。"""

    credential_id: str
    clause_id: str
    paragraph_id: str
    version: str
    start: int
    end: int
    content_hash: str
    session_id: str
    device_id: str
    episode_id: str
    observation_ids: list[str]
    atom_count: int
    dwell_seconds: float
    time_start: float
    time_end: float
    achieved_at: float
    status: str = "valid"  # valid | voided
    provenance: str = "direct"  # direct | inherited
    inherited_from: Optional[str] = None
    status_note: Optional[str] = None

    def binding_key(self) -> tuple[str, str, str, int, int]:
        return (self.clause_id, self.paragraph_id, self.version, self.start, self.end)

    def to_dict(self) -> dict[str, Any]:
        return to_plain(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReadCredential":
        return cls(**{f.name: data[f.name] for f in fields(cls) if f.name in data})


@dataclass
class MissingRead:
    """签字前的缺读说明：缺读字符区间 + 逐会话努力值 + 缺口原因。"""

    clause_id: str
    paragraph_id: str
    version: str
    start: int
    end: int
    label: str
    required_seconds: float
    reason: str
    # 任何已认证会话都从未显示过的条款字符区间（段落坐标）
    never_visible_ranges: list[list[int]]
    # 单会话内最佳连续轨道的停留时长 / 是否覆盖整条
    best_single_session_dwell: float
    best_full_cover: bool
    shortfall_seconds: Optional[float]
    revision_voided: bool
    session_efforts: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return to_plain(self)


@dataclass
class ClauseReport:
    clause: Clause
    satisfied: bool
    reason: str
    credential_ids: list[str]
    evaluation: Optional[ClauseEvaluation]
    missing: Optional[MissingRead]

    def to_dict(self) -> dict[str, Any]:
        return {
            "clause": self.clause.to_dict(),
            "satisfied": self.satisfied,
            "reason": self.reason,
            "credential_ids": list(self.credential_ids),
            "evaluation": None if self.evaluation is None else self.evaluation.to_dict(),
            "missing": None if self.missing is None else self.missing.to_dict(),
        }


@dataclass
class ReplayFragment:
    """自包含、可重放的有效观察片段（含指纹防篡改）。"""

    fragment_id: str
    kind: str  # qualifying | effort
    gap_tolerance: float
    paragraph: ParagraphVersion
    clause: Clause
    session: Session
    observations: list[VisibilityReport]
    occlusions: list[Occlusion]
    expected_episode: dict[str, Any]
    fingerprint: str

    def payload(self) -> dict[str, Any]:
        return {
            "fragment_id": self.fragment_id,
            "kind": self.kind,
            "gap_tolerance": self.gap_tolerance,
            "paragraph": self.paragraph.to_dict(),
            "clause": self.clause.to_dict(),
            "session": self.session.to_dict(),
            "observations": [o.to_dict() for o in self.observations],
            "occlusions": [o.to_dict() for o in self.occlusions],
            "expected_episode": self.expected_episode,
        }

    def compute_fingerprint(self) -> str:
        return fingerprint(self.payload())

    def to_dict(self) -> dict[str, Any]:
        data = self.payload()
        data["fingerprint"] = self.fingerprint
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReplayFragment":
        return cls(
            fragment_id=data["fragment_id"],
            kind=data["kind"],
            gap_tolerance=data.get("gap_tolerance", 0.0),
            paragraph=ParagraphVersion.from_dict(data["paragraph"]),
            clause=Clause.from_dict(data["clause"]),
            session=Session.from_dict(data["session"]),
            observations=[VisibilityReport.from_dict(o) for o in data.get("observations", [])],
            occlusions=[Occlusion.from_dict(o) for o in data.get("occlusions", [])],
            expected_episode=data.get("expected_episode", {}),
            fingerprint=data.get("fingerprint", ""),
        )


@dataclass
class ReplayBundle:
    """整库操作日志包：按序重放即可复现签字报告。"""

    format: str
    confirmed_at: Optional[float]
    ops: list[dict[str, Any]]
    report_digest: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return to_plain(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReplayBundle":
        return cls(
            format=data.get("format", "signoff-replay-bundle/1"),
            confirmed_at=data.get("confirmed_at"),
            ops=list(data.get("ops", [])),
            report_digest=data.get("report_digest"),
        )

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)

    @classmethod
    def from_json(cls, text: str) -> "ReplayBundle":
        return cls.from_dict(json.loads(text))


@dataclass
class SigningReport:
    """签字前汇总报告：是否可签、有效凭据、缺读区间、重放片段与日志包。"""

    confirmed_at: Optional[float]
    all_satisfied: bool
    clauses: list[ClauseReport]
    credentials: list[ReadCredential]
    missing: list[MissingRead]
    fragments: list[ReplayFragment]
    bundle: ReplayBundle
    report_digest: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "confirmed_at": self.confirmed_at,
            "all_satisfied": self.all_satisfied,
            "report_digest": self.report_digest,
            "credentials": [c.to_dict() for c in self.credentials],
            "clauses": [c.to_dict() for c in self.clauses],
            "missing": [m.to_dict() for m in self.missing],
            "fragments": [f.to_dict() for f in self.fragments],
            "bundle": self.bundle.to_dict(),
        }

    def to_json(self, indent: Optional[int] = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SigningReport":
        return cls(
            confirmed_at=data.get("confirmed_at"),
            all_satisfied=data["all_satisfied"],
            report_digest=data.get("report_digest", ""),
            credentials=[ReadCredential.from_dict(c) for c in data.get("credentials", [])],
            clauses=[
                ClauseReport(
                    clause=Clause.from_dict(cr["clause"]),
                    satisfied=cr["satisfied"],
                    reason=cr["reason"],
                    credential_ids=list(cr.get("credential_ids", [])),
                    evaluation=None,
                    missing=None,
                )
                for cr in data.get("clauses", [])
            ],
            missing=[MissingRead(**{k: m[k] for k in MissingRead.__dataclass_fields__ if k in m})
                    for m in data.get("missing", [])],
            fragments=[ReplayFragment.from_dict(f) for f in data.get("fragments", [])],
            bundle=ReplayBundle.from_dict(data["bundle"]),
        )


@dataclass
class RevisionResult:
    """一次段落修订的影响分析结果。"""

    paragraph_id: str
    old_version: str
    new_version: str
    changed_ranges_old: list[list[int]]
    affected_clause_ids: list[str]
    voided_credential_ids: list[str]
    unaffected_clause_ids: list[str]

    def to_dict(self) -> dict[str, Any]:
        return to_plain(self)
