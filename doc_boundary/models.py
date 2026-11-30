"""文书边界模块的核心值对象。

所有值对象均为不可变（``frozen=True``），溯源令牌（origin token）是
"同源"判定的唯一依据：拆段切分令牌、合并拼接令牌、同字替换通过
替换对保持令牌链路，密级上调不触碰令牌。
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass, field
from enum import Enum
from typing import Mapping, Sequence

from .errors import ValidationError


class Classification(str, Enum):
    """密级枚举，数值越大密级越高。"""

    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    SECRET = "secret"

    @property
    def rank(self) -> int:
        return _RANK[self]

    def __ge__(self, other: "Classification") -> bool:
        if not isinstance(other, Classification):
            return NotImplemented
        return self.rank >= other.rank

    def __gt__(self, other: "Classification") -> bool:
        if not isinstance(other, Classification):
            return NotImplemented
        return self.rank > other.rank

    def __le__(self, other: "Classification") -> bool:
        if not isinstance(other, Classification):
            return NotImplemented
        return self.rank <= other.rank

    def __lt__(self, other: "Classification") -> bool:
        if not isinstance(other, Classification):
            return NotImplemented
        return self.rank < other.rank


_RANK = {
    Classification.PUBLIC: 0,
    Classification.INTERNAL: 1,
    Classification.CONFIDENTIAL: 2,
    Classification.SECRET: 3,
}


def _as_classification(value: str | Classification) -> Classification:
    if isinstance(value, Classification):
        return value
    try:
        return Classification(value)
    except ValueError as exc:
        raise ValidationError(f"未知密级: {value!r}") from exc


@dataclass(frozen=True)
class Span:
    """半开字符区间 ``[start, end)``。"""

    start: int
    end: int

    def __post_init__(self) -> None:
        if isinstance(self.start, bool) or isinstance(self.end, bool):
            raise ValidationError("Span 端点必须为整数")
        if not isinstance(self.start, int) or not isinstance(self.end, int):
            raise ValidationError("Span 端点必须为整数")
        if self.start < 0 or self.end < self.start:
            raise ValidationError(f"非法区间: [{self.start}, {self.end})")

    def __len__(self) -> int:
        return self.end - self.start

    def is_empty(self) -> bool:
        return self.start == self.end


@dataclass(frozen=True)
class ParagraphNode:
    """段落图节点：内部编号 + 文本 + 密级 + 逐字溯源令牌。"""

    node_id: str
    text: str
    classification: Classification
    origins: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.node_id, str) or not self.node_id:
            raise ValidationError("node_id 必须为非空字符串")
        if not isinstance(self.text, str):
            raise ValidationError("text 必须为字符串")
        if len(self.origins) != len(self.text):
            raise ValidationError(
                f"节点 {self.node_id!r} 的 origins 长度({len(self.origins)})"
                f"与文本长度({len(self.text)})不一致"
            )
        if any(not isinstance(tok, str) or not tok for tok in self.origins):
            raise ValidationError("origin 令牌必须为非空字符串")
        object.__setattr__(
            self, "classification", _as_classification(self.classification)
        )

    def slice_text(self, span: Span) -> str:
        return self.text[span.start:span.end]

    def slice_origins(self, span: Span) -> tuple[str, ...]:
        return self.origins[span.start:span.end]


@dataclass(frozen=True)
class ParagraphGraph:
    """带身份的段落图（修订稿的正文形态）。

    节点以有序元组保存，顺序即文稿顺序；节点内部编号只在维护者侧可见。
    """

    revision: int
    nodes: tuple[ParagraphNode, ...]

    def __post_init__(self) -> None:
        seen: set[str] = set()
        for node in self.nodes:
            if not isinstance(node, ParagraphNode):
                raise ValidationError("段落图只接受 ParagraphNode")
            if node.node_id in seen:
                raise ValidationError(f"段落编号重复: {node.node_id!r}")
            seen.add(node.node_id)

    def node(self, node_id: str) -> ParagraphNode:
        for candidate in self.nodes:
            if candidate.node_id == node_id:
                return candidate
        raise ValidationError(f"段落图中不存在节点: {node_id!r}")

    def has_node(self, node_id: str) -> bool:
        return any(node.node_id == node_id for node in self.nodes)

    def index_of(self, node_id: str) -> int:
        for i, node in enumerate(self.nodes):
            if node.node_id == node_id:
                return i
        raise ValidationError(f"段落图中不存在节点: {node_id!r}")


@dataclass(frozen=True)
class FragmentPart:
    """公开片段在某个段落节点上的一个切片。"""

    node_id: str
    span: Span

    def __post_init__(self) -> None:
        if not isinstance(self.node_id, str) or not self.node_id:
            raise ValidationError("FragmentPart.node_id 必须为非空字符串")
        if not isinstance(self.span, Span):
            raise ValidationError("FragmentPart.span 必须为 Span")
        if self.span.is_empty():
            raise ValidationError("公开片段不允许空区间")


@dataclass(frozen=True)
class PublicFragment:
    """可公开片段：一个片段由一个或多个节点切片组成。"""

    fragment_id: str
    parts: tuple[FragmentPart, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.fragment_id, str) or not self.fragment_id:
            raise ValidationError("fragment_id 必须为非空字符串")
        if not self.parts:
            raise ValidationError("公开片段至少包含一个切片")
        if any(not isinstance(part, FragmentPart) for part in self.parts):
            raise ValidationError("片段切片必须为 FragmentPart")

    @property
    def node_ids(self) -> tuple[str, ...]:
        return tuple(part.node_id for part in self.parts)


def build_fragment(
    fragment_id: str, parts: Sequence[FragmentPart | tuple[str, int, int]]
) -> PublicFragment:
    """便捷构造公开片段，切片可写成 ``(node_id, start, end)`` 三元组。"""

    normalized: list[FragmentPart] = []
    for part in parts:
        if isinstance(part, FragmentPart):
            normalized.append(part)
        else:
            node_id, start, end = part
            normalized.append(FragmentPart(node_id, Span(start, end)))
    return PublicFragment(fragment_id, tuple(normalized))


@dataclass(frozen=True)
class CitableScope:
    """某审核方的可引用范围：允许的片段集合 + 密级天花板。"""

    fragment_ids: frozenset[str]
    max_classification: Classification

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "max_classification", _as_classification(self.max_classification)
        )
        if not all(isinstance(ident, str) and ident for ident in self.fragment_ids):
            raise ValidationError("可引用片段编号必须为非空字符串")

    def allows(self, fragment_id: str) -> bool:
        return fragment_id in self.fragment_ids


@dataclass(frozen=True)
class AnchorCodec:
    """外部锚点编解码器。

    锚点是对 ``披露ID|片段ID|节点ID|start|end`` 的键控哈希：

    * 同一披露内，同一内部位置永远得到同一锚点（披露内稳定）；
    * 不同披露（不同审核方/不同披露轮次）密钥不同，无法借此对齐内部编号；
    * 输出为不透明标识，内部节点编号与区间不会出现在锚点文本中。
    """

    disclosure_id: str
    secret: bytes

    def encode(
        self, fragment_id: str, node_id: str, span: Span
    ) -> str:
        payload = (
            f"{self.disclosure_id}|{fragment_id}|{node_id}|"
            f"{span.start}|{span.end}"
        ).encode("utf-8")
        digest = hmac.new(self.secret, payload, hashlib.sha256).hexdigest()
        return f"anc-{digest}"

    def decode_known(
        self,
        anchor: str,
        index: Mapping[str, tuple[str, str, Span]],
    ) -> tuple[str, str, Span]:
        """在该披露已签发的锚点索引中反查锚点。

        锚点不可逆，只能在自己签发过的表中查表；查不到即视为未知锚点。
        返回 ``(fragment_id, node_id, span)``。
        """

        record = index.get(anchor)
        if record is None:
            from .errors import UnknownAnchorError

            raise UnknownAnchorError("该审核方的披露中不存在此锚点")
        return record


class AnnotationStatus(str, Enum):
    """批注批次的生命周期状态。"""

    MERGED = "merged"
    SUSPENDED = "suspended"
    REJECTED = "rejected"


class SubmissionOutcome(str, Enum):
    """提交受理结论（面向内部 API 的显式枚举）。"""

    ACCEPTED = "accepted"
    SUSPENDED = "suspended"
    REJECTED = "rejected"


@dataclass(frozen=True)
class AnnotationItem:
    """单条批注：可一次覆盖同一组公开片段的多个位置。"""

    anchors: tuple[str, ...]
    comment: str

    def __post_init__(self) -> None:
        if not self.anchors:
            raise ValidationError("批注至少需要一个锚点")
        if len(set(self.anchors)) != len(self.anchors):
            raise ValidationError("同一条批注内不得重复引用同一锚点")
        if any(not isinstance(anc, str) or not anc for anc in self.anchors):
            raise ValidationError("锚点必须为非空字符串")
        if not isinstance(self.comment, str) or not self.comment.strip():
            raise ValidationError("批注内容不能为空")


@dataclass(frozen=True)
class MergedAnnotation:
    """通过复查、已合入新修订稿的批注（维护者侧内部对象）。"""

    annotation_id: str
    reviewer_id: str
    disclosure_id: str
    # 重定位后的内部位置：节点编号 -> 该节点上的若干区间
    targets: Mapping[str, tuple[Span, ...]]
    comment: str
    source_anchors: tuple[str, ...]
    merged_revision: int

    def external_anchors(self) -> tuple[str, ...]:
        """对外只保留审核方自己见过的锚点，不含任何内部位置。"""

        return self.source_anchors


@dataclass(frozen=True)
class AnnotationBatch:
    """审核方一次提交的整组批注，是挂起/合并的原子单位。"""

    batch_id: str
    reviewer_id: str
    disclosure_id: str
    items: tuple[AnnotationItem, ...]
    status: AnnotationStatus
    submitted_revision: int

    @property
    def anchors(self) -> tuple[str, ...]:
        seen: set[str] = set()
        ordered: list[str] = []
        for item in self.items:
            for anchor in item.anchors:
                if anchor not in seen:
                    seen.add(anchor)
                    ordered.append(anchor)
        return tuple(ordered)


@dataclass(frozen=True)
class ExternalAnchorView:
    """对外的单个锚点视图：只有不透明标识与可见文本，无内部编号。"""

    anchor: str
    visible_text: str

    def to_dict(self) -> dict:
        return {"anchor": self.anchor, "visible_text": self.visible_text}


@dataclass(frozen=True)
class ExternalDisclosureView:
    """发给审核方的披露视图（可安全序列化的纯数据）。

    只含披露/审核方标识、公开片段与不透明锚点；密级天花板属于内部
    披露策略，不出现在对外报文中。
    """

    disclosure_id: str
    reviewer_id: str
    fragments: tuple[ExternalFragmentView, ...]

    def to_dict(self) -> dict:
        return {
            "disclosure_id": self.disclosure_id,
            "reviewer_id": self.reviewer_id,
            "fragments": [fragment.to_dict() for fragment in self.fragments],
        }


@dataclass(frozen=True)
class ExternalFragmentView:
    """披露中的单个公开片段视图。"""

    fragment_id: str
    text: str
    anchors: tuple[ExternalAnchorView, ...]

    def to_dict(self) -> dict:
        return {
            "fragment_id": self.fragment_id,
            "text": self.text,
            "anchors": [anchor.to_dict() for anchor in self.anchors],
        }


@dataclass(frozen=True)
class ExternalAck:
    """给审核方的批注受理响应。

    挂起原因属于内部复查信息，不对外；回显锚点严格限制为该审核方
    在本次提交中自己使用过的锚点。
    """

    batch_id: str
    disclosure_id: str
    reviewer_id: str
    status: AnnotationStatus
    anchors: tuple[str, ...]
    note: str

    def to_dict(self) -> dict:
        return {
            "batch_id": self.batch_id,
            "disclosure_id": self.disclosure_id,
            "reviewer_id": self.reviewer_id,
            "status": self.status.value,
            "anchors": list(self.anchors),
            "note": self.note,
        }


@dataclass(frozen=True)
class Disclosure:
    """一次对外披露的服务端登记（含锚点反查索引，维护者侧可见）。"""

    disclosure_id: str
    reviewer_id: str
    revision: int
    scope: CitableScope
    secret: bytes
    fragment_ids: tuple[str, ...]
    # anchor -> (fragment_id, node_id, span)
    anchor_index: Mapping[str, tuple[str, str, Span]] = field(
        default_factory=dict
    )

    def codec(self) -> AnchorCodec:
        return AnchorCodec(self.disclosure_id, self.secret)

    def owns_anchor(self, anchor: str) -> bool:
        return anchor in self.anchor_index
