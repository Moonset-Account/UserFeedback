"""公开视图展开。

展开规则（题面）：

* 引用片段被内联展开，片段可以被任意复用；引用成环时抛出
  :class:`CyclicReferenceError`，该文档不产生任何公开视图。
* 保密段对外完全不透明：无论内部嵌套多深、长度多长、用了哪些词，
  在公开视图中只折算成一个“不可穿过的分隔符”。
* 一段连续被遮盖的内容只形成一个分隔符，因此相邻的多个保密段、
  被引用片段展开后紧邻的保密段都会被合并。
* 分隔符把可见词元切成若干可见段；位置编号在整篇文档的可见词元上
  连续递增，分隔符本身不占位。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from .model import (
    CyclicReferenceError,
    Document,
    Element,
    Fragment,
    Hidden,
    Ref,
    UnknownFragmentError,
)

__all__ = ["Position", "PublicView", "expand_public_view"]


@dataclass(frozen=True)
class Position:
    """公开视图中的一个词元位置。

    :param offset: 从 0 开始的可见词元偏移，跨可见段连续编号。
    :param segment: 所属可见段编号（第 0 段、第 1 段……）。
    """

    offset: int
    segment: int


def _coalesce(parts: Sequence[str | None]) -> tuple[tuple[str, ...], ...]:
    """把 ``None``（分隔符）与词元折叠成可见段元组的元组。

    连续的多个 ``None`` 合并为一次切段；首尾分隔符产生的空段被丢弃。
    """

    segments: list[list[str]] = [[]]
    for part in parts:
        if part is None:
            if segments[-1]:
                segments.append([])
            continue
        segments[-1].append(part)
    if not segments[-1]:
        segments.pop()
    return tuple(tuple(words) for words in segments)

@dataclass(frozen=True)
class PublicView:
    """一篇文档的公开视图：只含可见词元与可见段边界。"""

    doc_id: str
    segments: tuple[tuple[str, ...], ...]

    @property
    def tokens(self) -> tuple[str, ...]:
        """按公开顺序拼接的全部可见词元（不含任何分隔符）。"""

        return tuple(token for segment in self.segments for token in segment)

    @property
    def visible_length(self) -> int:
        """公开视图中的可见词元总数，即重建后的文档长度。"""

        return sum(len(segment) for segment in self.segments)

    def positions(self) -> tuple[Position, ...]:
        """每个可见词元对应的位置（offset 与所属可见段）。"""

        result: list[Position] = []
        offset = 0
        for segment_id, segment in enumerate(self.segments):
            for _ in segment:
                result.append(Position(offset=offset, segment=segment_id))
                offset += 1
        return tuple(result)

    def segment_offsets(self) -> tuple[int, ...]:
        """每个可见段起始词元的 offset，用于描述分隔符边界。"""

        boundaries: list[int] = []
        offset = 0
        for segment in self.segments:
            boundaries.append(offset)
            offset += len(segment)
        return tuple(boundaries)


def expand_public_view(
    document: Document, fragments: Mapping[str, Fragment]
) -> PublicView:
    """把文档展开为公开视图。

    :raises CyclicReferenceError: 片段引用成环（包括保密段内部成环）。
    :raises UnknownFragmentError: 引用了片段库中不存在的片段。
    """

    if not isinstance(document, Document):
        raise TypeError("document 必须是 Document 实例")

    parts: list[str | None] = []
    # 当前展开栈中的片段 id；进入片段时压入、离开时弹出。
    stack: list[str] = []
    # hidden_depth > 0 表示当前位于保密段内部，此时只关心结构与环，
    # 任何词元都不会进入公开视图。
    hidden_depth = 0

    def emit_token(token: str) -> None:
        if hidden_depth == 0:
            parts.append(token)

    def emit_barrier() -> None:
        if hidden_depth == 0:
            parts.append(None)

    def walk(elements: Sequence[Element]) -> None:
        nonlocal hidden_depth
        for element in elements:
            if isinstance(element, str):
                emit_token(element)
            elif isinstance(element, Hidden):
                hidden_depth += 1
                try:
                    # 保密段内部仍需展开，以便发现其中的成环引用；
                    # 展开产出的词元与分隔符全部被丢弃，最后只折算
                    # 成这一个分隔符。
                    walk(element.tokens)  # type: ignore[arg-type]
                finally:
                    hidden_depth -= 1
                emit_barrier()
            elif isinstance(element, Ref):
                fragment = fragments.get(element.fragment_id)
                if fragment is None:
                    raise UnknownFragmentError(element.fragment_id)
                if element.fragment_id in stack:
                    raise CyclicReferenceError(
                        f"片段引用成环: {' -> '.join([*stack, element.fragment_id])}"
                    )
                stack.append(element.fragment_id)
                try:
                    walk(fragment.elements)
                finally:
                    stack.pop()
            else:  # pragma: no cover - 模型层已拦截非法类型
                raise TypeError(f"不支持的文档元素类型 {type(element)!r}")

    walk(document.elements)
    return PublicView(doc_id=document.doc_id, segments=_coalesce(parts))
