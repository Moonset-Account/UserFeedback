"""文档模型：词元、引用片段与保密段。

文档元素为 str（可见词元）、:class:`Hidden`（保密段，公开视图中
完全不透明）、:class:`Ref`（对片段库中具名片段的引用）。片段内部
同样由这三类元素组成，因此引用可以嵌套，也可以成环。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

__all__ = [
    "CyclicReferenceError",
    "Document",
    "Fragment",
    "Hidden",
    "InvalidDocumentError",
    "Ref",
    "UnknownFragmentError",
]


class InvalidDocumentError(ValueError):
    """文档或片段的元素结构不合法。"""


class CyclicReferenceError(ValueError):
    """片段引用展开时检测到成环。"""


class UnknownFragmentError(KeyError):
    """引用了片段库中不存在的片段。"""


@dataclass(frozen=True)
class Ref:
    """对具名片段的引用。"""

    fragment_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.fragment_id, str) or not self.fragment_id:
            raise InvalidDocumentError("Ref.fragment_id 必须是非空字符串")


@dataclass(frozen=True)
class Hidden:
    """保密段。

    ``tokens`` 保存被遮盖的原始词元，仅用于内部建模；展开公开视图时
    其内容一律丢弃，连续的多个保密段（含嵌套）只折算成一个分隔符。
    """

    tokens: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        # dataclass 冻结对象需要绕过 __setattr__ 做归一化。
        object.__setattr__(self, "tokens", _coerce_tokens(self.tokens))


Element = str | Ref | Hidden


def _coerce_tokens(tokens: object) -> tuple[str, ...]:
    if isinstance(tokens, (str, bytes)):
        raise InvalidDocumentError(
            "词元序列必须是字符串的序列，不能是单个字符串"
        )
    if not isinstance(tokens, Sequence):
        raise InvalidDocumentError("词元必须以序列形式提供")
    coerced: list[str] = []
    for token in tokens:
        if not isinstance(token, str):
            raise InvalidDocumentError(f"词元必须是字符串，收到 {type(token)!r}")
        if not token:
            raise InvalidDocumentError("空字符串不能作为词元")
        coerced.append(token)
    return tuple(coerced)


def _coerce_elements(elements: object) -> tuple[Element, ...]:
    if isinstance(elements, (str, bytes)):
        raise InvalidDocumentError(
            "元素序列必须是元素的序列，不能是单个字符串"
        )
    if not isinstance(elements, Sequence):
        raise InvalidDocumentError("文档元素必须以序列形式提供")
    coerced: list[Element] = []
    for element in elements:
        if isinstance(element, (str, Ref, Hidden)):
            if isinstance(element, str) and not element:
                raise InvalidDocumentError("空字符串不能作为词元")
            coerced.append(element)
        else:
            raise InvalidDocumentError(
                f"不支持的文档元素类型 {type(element)!r}"
            )
    return tuple(coerced)


@dataclass(frozen=True)
class Fragment:
    """可复用片段：具名的元素序列，可被任意文档/片段引用。"""

    fragment_id: str
    elements: tuple[Element, ...]

    def __init__(self, fragment_id: str, elements: Sequence[Element]) -> None:
        if not isinstance(fragment_id, str) or not fragment_id:
            raise InvalidDocumentError("Fragment.fragment_id 必须是非空字符串")
        object.__setattr__(self, "fragment_id", fragment_id)
        object.__setattr__(self, "elements", _coerce_elements(elements))


@dataclass(frozen=True)
class Document:
    """一篇待发布的文档。

    :param doc_id: 文档标识，在外发包中作为位置的归属键。
    :param elements: 文档主体，元素为词元、:class:`Ref` 或 :class:`Hidden`。
    """

    doc_id: str
    elements: tuple[Element, ...]

    def __init__(self, doc_id: str, elements: Sequence[Element]) -> None:
        if not isinstance(doc_id, str) or not doc_id:
            raise InvalidDocumentError("Document.doc_id 必须是非空字符串")
        object.__setattr__(self, "doc_id", doc_id)
        object.__setattr__(self, "elements", _coerce_elements(elements))
