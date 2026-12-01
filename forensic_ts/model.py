"""Domain model for the forensic timestamp reconciliation library.

The vocabulary mirrors the handover problem statement:

* :class:`MediumProfile` — one of the three media, with per-field rounding
  policies and a local-clock offset *interval* (integer seconds, inclusive).
* :class:`Observation` — one directory timestamp reading
  ``(file, medium, field)``.  ``value=None`` records a missing field item; a
  wholly absent ``(file, medium)`` pair means the directory entry is missing.
* :class:`CopyTool` — a named tool with independent retention rules for the
  created and modified fields.
* :class:`Batch` — the complete sparse directory observation set plus the
  handover list order and optional asserted channel.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional, Sequence, Tuple

from .rounding import RoundingSpec


class Field(str, Enum):
    CREATED = "created"
    MODIFIED = "modified"

    @property
    def cn(self) -> str:
        return "创建时刻" if self is Field.CREATED else "修改时刻"


class RuleKind(str, Enum):
    """How a copy tool maps a destination field to session time variables."""

    PRESERVE = "preserve"
    """The destination field keeps the source file's true field time."""

    TRANSFER_START = "transfer_start"
    """The destination field is stamped at the file's transfer start."""

    TRANSFER_END = "transfer_end"
    """The destination field is stamped at the file's transfer end."""


class Anchor(str, Enum):
    """Session variable that an observation's true time is anchored to."""

    SOURCE_FIELD = "source_field"
    """The source file's own original field time ``x_<file>_<field>``."""

    TRANSFER_START = "transfer_start"
    """The per-file transfer start instant ``s_<file>``."""

    TRANSFER_END = "transfer_end"
    """The per-file transfer end instant ``e_<file>``."""

    def to_rule(self) -> "RuleKind":
        return {
            Anchor.SOURCE_FIELD: RuleKind.PRESERVE,
            Anchor.TRANSFER_START: RuleKind.TRANSFER_START,
            Anchor.TRANSFER_END: RuleKind.TRANSFER_END,
        }[self]


@dataclass(frozen=True)
class Interval:
    """Inclusive integer-second interval ``[lo, hi]``."""

    lo: int
    hi: int

    def __post_init__(self) -> None:
        if not isinstance(self.lo, int) or not isinstance(self.hi, int):
            raise TypeError("interval endpoints must be integers")
        if self.lo > self.hi:
            raise ValueError(f"empty interval [{self.lo}, {self.hi}]")

    def contains(self, value: int) -> bool:
        return self.lo <= value <= self.hi

    def intersect(self, other: "Interval") -> Optional["Interval"]:
        lo = max(self.lo, other.lo)
        hi = min(self.hi, other.hi)
        return Interval(lo, hi) if lo <= hi else None

    def as_tuple(self) -> Tuple[int, int]:
        return (self.lo, self.hi)

    def __str__(self) -> str:
        return f"[{self.lo}, {self.hi}]"


@dataclass(frozen=True)
class MediumProfile:
    """Rounding behaviour and clock offset range of one medium.

    The clock offset convention is ``offset = local_clock - reference_time``.
    It is fixed for the whole session on a given channel endpoint and may take
    any integer value in :attr:`offset`; the witness chooses one.
    """

    id: str
    created: RoundingSpec
    modified: RoundingSpec
    offset: Interval

    def rounding(self, fld: Field) -> RoundingSpec:
        return self.created if fld is Field.CREATED else self.modified


@dataclass(frozen=True)
class Observation:
    """A single directory timestamp observation.

    ``value is None`` denotes an explicitly missing field (carries no
    constraint but is retained in reports).
    """

    file: str
    medium: str
    field: Field
    value: Optional[int]

    def __post_init__(self) -> None:
        if not isinstance(self.field, Field):
            object.__setattr__(self, "field", Field(self.field))
        if self.value is not None and (
            not isinstance(self.value, int) or isinstance(self.value, bool)
        ):
            raise TypeError("observation value must be an integer second or None")

    @property
    def obs_id(self) -> str:
        return f"{self.file}@{self.medium}:{self.field.value}"

    def ref(self) -> "ObservationRef":
        return ObservationRef(self.file, self.medium, self.field, self.value)


@dataclass(frozen=True)
class ObservationRef:
    """Serializable reference to an observation (used in conflict reports)."""

    file: str
    medium: str
    field: Field
    value: Optional[int]

    @property
    def obs_id(self) -> str:
        return f"{self.file}@{self.medium}:{self.field.value}"

    def to_dict(self) -> Dict[str, object]:
        return {
            "file": self.file,
            "medium": self.medium,
            "field": self.field.value,
            "value": self.value,
            "id": self.obs_id,
        }


@dataclass(frozen=True)
class CopyTool:
    """A candidate copy tool with independent rules for the two fields."""

    id: str
    created: RuleKind
    modified: RuleKind
    description: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.created, RuleKind):
            object.__setattr__(self, "created", RuleKind(self.created))
        if not isinstance(self.modified, RuleKind):
            object.__setattr__(self, "modified", RuleKind(self.modified))

    def rule_for(self, fld: Field) -> RuleKind:
        return self.created if fld is Field.CREATED else self.modified

    def to_dict(self) -> Dict[str, str]:
        return {
            "id": self.id,
            "created": self.created.value,
            "modified": self.modified.value,
            "description": self.description,
        }


# A small built-in catalogue of stylised but realistic retention policies.
# The library accepts arbitrary :class:`CopyTool` objects; this catalogue is
# used only when ``Batch.tools`` is omitted.
BUILTIN_TOOLS: Tuple[CopyTool, ...] = (
    CopyTool(
        "cp-default",
        RuleKind.TRANSFER_START,
        RuleKind.TRANSFER_END,
        "普通 cp/复制：新建文件的创建时刻取传输开始，修改时刻在写入关闭时取传输结束",
    ),
    CopyTool(
        "cp-p",
        RuleKind.TRANSFER_START,
        RuleKind.PRESERVE,
        "cp -p / 保留 mtime 的复制：修改时刻沿用源字段，创建时刻仍为新文件建立时刻",
    ),
    CopyTool(
        "rsync-a",
        RuleKind.TRANSFER_START,
        RuleKind.PRESERVE,
        "rsync -a --times：保留修改时间，出生/创建时间按目标新建时刻",
    ),
    CopyTool(
        "robocopy-dat",
        RuleKind.PRESERVE,
        RuleKind.PRESERVE,
        "robocopy /COPY:DAT 类完整时间戳保留：创建与修改字段均沿用源值",
    ),
    CopyTool(
        "archive-extract",
        RuleKind.TRANSFER_END,
        RuleKind.PRESERVE,
        "解压/解包：修改时间取自归档元数据（保留），创建时间取落盘完成时刻",
    ),
)

BUILTIN_TOOL_BY_ID: Dict[str, CopyTool] = {t.id: t for t in BUILTIN_TOOLS}


@dataclass
class DirectoryListing:
    """One medium's sparse directory observation.

    ``entries`` maps ``file_id -> {Field or field-name -> observed value or
    None}``.  A missing file key means the whole directory entry is absent.
    """

    medium: str
    entries: Dict[str, Dict[Field, Optional[int]]] = field(default_factory=dict)

    def observations(self) -> List[Observation]:
        out: List[Observation] = []
        for fid, fields in self.entries.items():
            for fld, val in fields.items():
                out.append(Observation(file=fid, medium=self.medium, field=Field(fld), value=val))
        return out


@dataclass
class Batch:
    """A handover evidence batch.

    Parameters
    ----------
    media:
        Profiles of the media (the scenario normally has three).
    files:
        Handover manifest order; list position is the completion order.
    observations:
        Sparse directory readings (missing fields are ``value=None``; missing
        entries are simply absent rows).
    tools:
        Candidate tools.  ``None`` means the built-in catalogue.
    channel:
        Optional asserted channel ``(source_medium_id, destination_medium_id)``.
        When ``None`` every ordered pair of distinct media is enumerated.
    extra_links:
        Explicit anchor linkage for media that are not the channel endpoints,
        e.g. a third medium that is an independent image of the source.  Any
        unspecified field defaults to :data:`Anchor.SOURCE_FIELD`.
    require_completion_order:
        Add ``e_i <= e_{i+1}`` constraints in manifest order.
    strict_completion_order:
        Use ``e_i + 1 <= e_{i+1}`` instead of non-strict ordering.
    sequential_channel:
        Additionally require non-overlapping sequential transfers
        ``e_i <= s_{i+1}`` on the same channel.
    """

    media: List[MediumProfile]
    files: List[str]
    observations: List[Observation]
    tools: Optional[List[CopyTool]] = None
    channel: Optional[Tuple[str, str]] = None
    extra_links: Dict[str, Dict[Field, Anchor]] = field(default_factory=dict)
    require_completion_order: bool = True
    strict_completion_order: bool = False
    sequential_channel: bool = False
    horizon: Optional[Interval] = None
    """Finite integer-second domain imposed on every session variable.

    When ``None`` the compiler derives a conservative envelope from all
    observation windows and medium offset intervals, expanded by
    :attr:`horizon_margin` on each side.  The horizon only bounds the witness
    domain; it never weakens an evidence constraint.
    """
    horizon_margin: int = 86400

    def __post_init__(self) -> None:
        if not isinstance(self.horizon_margin, int) or self.horizon_margin < 0:
            raise ValueError("horizon_margin must be a non-negative integer")
        self.validate()

    # ------------------------------------------------------------- validation

    def validate(self) -> None:
        if not self.media:
            raise ValueError("Batch requires at least one medium profile")
        media_ids = [m.id for m in self.media]
        if len(set(media_ids)) != len(media_ids):
            raise ValueError(f"duplicate medium ids: {media_ids}")
        if not self.files:
            raise ValueError("Batch requires at least one file in the handover list")
        if len(set(self.files)) != len(self.files):
            raise ValueError("duplicate file ids in handover list")
        media_set = set(media_ids)
        file_set = set(self.files)
        seen: set[Tuple[str, str, Field]] = set()
        for obs in self.observations:
            if obs.medium not in media_set:
                raise ValueError(f"observation references unknown medium {obs.medium!r}")
            if obs.file not in file_set:
                raise ValueError(f"observation references unknown file {obs.file!r}")
            key = (obs.file, obs.medium, obs.field)
            if key in seen:
                raise ValueError(f"duplicate observation for {obs.obs_id}")
            seen.add(key)
        if self.channel is not None:
            src, dst = self.channel
            if src not in media_set or dst not in media_set:
                raise ValueError(f"channel references unknown medium: {self.channel!r}")
            if src == dst:
                raise ValueError("channel source and destination must be distinct media")
        if self.tools is not None:
            ids = [t.id for t in self.tools]
            if len(set(ids)) != len(ids):
                raise ValueError(f"duplicate tool ids: {ids}")
        for mid, links in self.extra_links.items():
            if mid not in media_set:
                raise ValueError(f"extra_links references unknown medium {mid!r}")
            for fld, anchor in links.items():
                if not isinstance(fld, Field):
                    raise ValueError("extra_links keys must be Field members")
                if not isinstance(anchor, Anchor):
                    raise ValueError(f"extra_links[{mid!r}] values must be Anchor members")

    @property
    def media_by_id(self) -> Dict[str, MediumProfile]:
        return {m.id: m for m in self.media}

    def candidate_tools(self) -> List[CopyTool]:
        return list(self.tools) if self.tools is not None else list(BUILTIN_TOOLS)

    def candidate_channels(self) -> List[Tuple[str, str]]:
        if self.channel is not None:
            return [self.channel]
        ids = [m.id for m in self.media]
        return [(s, d) for s in ids for d in ids if s != d]

    @classmethod
    def from_listings(
        cls,
        media: Sequence[MediumProfile],
        files: Sequence[str],
        listings: Sequence[DirectoryListing],
        **kwargs: object,
    ) -> "Batch":
        observations: List[Observation] = []
        seen_media = set()
        for listing in listings:
            if listing.medium not in {m.id for m in media}:
                raise ValueError(f"listing for unknown medium {listing.medium!r}")
            seen_media.add(listing.medium)
            observations.extend(listing.observations())
        return cls(media=list(media), files=list(files), observations=observations, **kwargs)  # type: ignore[arg-type]
