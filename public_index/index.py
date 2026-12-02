"""基于公开视图重建检索索引。

外发包的三类数据全部由公开视图重建，不接触任何保密段内容：

* 词典：公开视图中出现过的词元集合；
* 位置表：每个词元在每篇文档公开视图中的全部偏移与所属可见段；
* 文档长度：公开视图的可见词元数。

短语/邻近查询以可见段为界：分隔符不可穿过，被隔开的两侧不可能
命中同一个短语，词距也只在各自可见段内累计。
"""

from __future__ import annotations

import bisect
import json
from collections import defaultdict
from dataclasses import dataclass
from typing import Mapping, Sequence

from .model import Document, Fragment
from .view import Position, PublicView, expand_public_view

__all__ = ["PublicIndex", "build_public_index"]


@dataclass(frozen=True)
class Match:
    """一次短语/邻近命中。

    :param doc_id: 命中的文档。
    :param start: 首个查询词在公开视图中的偏移。
    :param end: 末个查询词在公开视图中的偏移（含）。
    :param segment: 命中所在的可见段编号。
    """

    doc_id: str
    start: int
    end: int
    segment: int


class PublicIndex:
    """完全由公开视图重建的只读索引。"""

    def __init__(self, views: Mapping[str, PublicView]) -> None:
        self._views: dict[str, PublicView] = dict(views)
        postings: dict[str, dict[str, list[Position]]] = defaultdict(
            lambda: defaultdict(list)
        )
        for doc_id, view in self._views.items():
            for position in view.positions():
                token = view.tokens[position.offset]
                postings[token][doc_id].append(position)
        # 位置天然按 offset 递增；冻结为元组，保证外发包内容确定。
        self._postings: dict[str, dict[str, tuple[Position, ...]]] = {
            term: {doc_id: tuple(pos) for doc_id, pos in by_doc.items()}
            for term, by_doc in postings.items()
        }

    # ------------------------------------------------------------------
    # 基础读取
    # ------------------------------------------------------------------
    @property
    def doc_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._views))

    @property
    def vocabulary(self) -> tuple[str, ...]:
        """重建得到的词典，按字典序排列。"""

        return tuple(sorted(self._postings))

    def public_view(self, doc_id: str) -> PublicView:
        return self._views[doc_id]

    def document_length(self, doc_id: str) -> int:
        """重建后的文档长度：公开视图中的可见词元数。"""

        return self._views[doc_id].visible_length

    def positions(self, term: str) -> Mapping[str, tuple[Position, ...]]:
        """某词元在各文档公开视图中的全部位置（含每次重复出现）。"""

        return self._postings.get(term, {})

    # ------------------------------------------------------------------
    # 查询：邻近匹配，短语是 slop=0 的特例
    # ------------------------------------------------------------------
    def proximity_query(
        self, terms: Sequence[str], max_gap: int = 0
    ) -> tuple[Match, ...]:
        """有序邻近查询。

        :param terms: 依次需要出现的查询词；词元按原文精确匹配，
            本模块不做大小写或词形归一化。
        :param max_gap: 相邻两个查询词之间允许的最大“间隔词元数”，
            必须 >= 0。``0`` 表示严格相邻（即短语查询）。
        :returns: 命中列表，按 (doc_id, start) 排序。
        """

        terms = _validate_terms(terms)
        if max_gap < 0:
            raise ValueError("max_gap 必须是非负整数")
        if not terms:
            return ()

        candidate_docs: set[str] | None = None
        chains: list[Mapping[str, tuple[Position, ...]]] = []
        for term in terms:
            by_doc = self._postings.get(term)
            if by_doc is None:
                return ()
            chains.append(by_doc)
            candidate_docs = (
                set(by_doc)
                if candidate_docs is None
                else candidate_docs & set(by_doc)
            )
            if not candidate_docs:
                return ()

        matches: list[Match] = []
        for doc_id in sorted(candidate_docs or ()):
            doc_lists = [chain[doc_id] for chain in chains]
            first_list = doc_lists[0]

            # 每个首词位置作为一个锚点独立尝试；其余查询词的起点用
            # 二分定位到“上一个命中词”之后，各锚点之间不共享游标，
            # 因此既不会漏匹配、不会不前进，整体也保持线性复杂度。
            doc_offset_lists = [[p.offset for p in plist] for plist in doc_lists]
            for anchor in first_list:
                previous = anchor
                chain_end: Position | None = None
                for idx in range(1, len(doc_lists)):
                    positions = doc_lists[idx]
                    cursor = bisect.bisect_right(
                        doc_offset_lists[idx], previous.offset
                    )
                    if cursor >= len(positions):
                        break
                    candidate = positions[cursor]
                    # 分隔符不可穿过：必须与锚点同段；词距只在段内计算。
                    if candidate.segment != anchor.segment:
                        break
                    if candidate.offset - previous.offset - 1 > max_gap:
                        break
                    previous = candidate
                else:
                    chain_end = previous

                if chain_end is not None:
                    matches.append(
                        Match(
                            doc_id=doc_id,
                            start=anchor.offset,
                            end=chain_end.offset,
                            segment=anchor.segment,
                        )
                    )

        matches.sort(key=lambda m: (m.doc_id, m.start))
        return tuple(matches)

    def phrase_query(self, terms: Sequence[str]) -> tuple[Match, ...]:
        """短语查询：查询词在同一可见段内严格相邻（slop=0）。"""

        return self.proximity_query(terms, max_gap=0)

    # ------------------------------------------------------------------
    # 外发包：只含公开视图能重建出的数据
    # ------------------------------------------------------------------
    def to_package(self) -> dict:
        """生成可 JSON 序列化的外发包（纯基础类型、键顺序确定）。"""

        documents: dict[str, dict] = {}
        for doc_id in sorted(self._views):
            view = self._views[doc_id]
            documents[doc_id] = {
                "length": view.visible_length,
                "segments": [list(segment) for segment in view.segments],
                "segment_offsets": list(view.segment_offsets()),
            }

        postings: dict[str, dict[str, list[dict]]] = {}
        for term in sorted(self._postings):
            by_doc = self._postings[term]
            postings[term] = {
                doc_id: [
                    {"offset": pos.offset, "segment": pos.segment}
                    for pos in by_doc[doc_id]
                ]
                for doc_id in sorted(by_doc)
            }

        return {
            "format_version": 1,
            "documents": documents,
            "vocabulary": self.vocabulary,
            "postings": postings,
        }

    def to_json(self, indent: int | None = 2) -> str:
        """序列化为确定性的 JSON 字符串，便于两版索引逐字节比对。"""

        return json.dumps(
            self.to_package(), ensure_ascii=False, indent=indent, sort_keys=True
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, PublicIndex):
            return NotImplemented
        return self.to_package() == other.to_package()

    def __hash__(self) -> int:  # pragma: no cover - 容器可用即可
        return hash(self.to_json(indent=None))


def _validate_terms(terms: object) -> tuple[str, ...]:
    if isinstance(terms, (str, bytes)):
        raise TypeError("查询词必须是字符串序列，不能是单个字符串")
    if not isinstance(terms, Sequence):
        raise TypeError("查询词必须是字符串序列")
    normalized = tuple(terms)
    if not normalized:
        return ()
    for term in normalized:
        if not isinstance(term, str) or not term:
            raise ValueError("查询词必须是非空字符串")
    return normalized


def build_public_index(
    documents: Sequence[Document], fragments: Mapping[str, Fragment]
) -> PublicIndex:
    """逐篇展开公开视图并重建索引。

    任一篇文档引用成环都会抛出 :class:`CyclicReferenceError`，
    与“成环文档单独报错”的要求一致，不会静默产出残缺索引。
    """

    views: dict[str, PublicView] = {}
    for document in documents:
        view = expand_public_view(document, fragments)
        if view.doc_id in views:
            raise ValueError(f"重复的文档 id: {view.doc_id}")
        views[view.doc_id] = view
    return PublicIndex(views)
