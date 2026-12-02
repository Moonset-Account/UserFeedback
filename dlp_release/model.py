"""数据防泄漏放行检查的数据模型。

题面约定（全程使用 **1-based** 词元位置，区间均为闭区间）：

* 两版词元：版本 A（中文原文，来源编号即其词元位置）、版本 B（英文译文）。
* 每套候选对齐给出 A->B 的逐词配对，以及 B 词元对 A 来源的跨句引用。
* 一个配对片段实际使用的来源 = 配对中的 A 词元位置 ∪ 该 B 词元引用到的全部 A 位置。
* 只要任一候选对齐下出现一个未授权来源，该片段在公开副本中就必须遮盖。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class Document:
    """两版会议纪要。

    tokens_a/tokens_b          两版词元（下标 0 对应位置 1）。
    breaks_after_a/b           断句位置集合：在该位置词元之后断句，
                               连续区间不得跨越断句点。
    phrases_a/b                不可拆短语，每个短语是一组必须整体
                               出现在同一段内的 1-based 词元位置。
    """

    tokens_a: tuple[str, ...]
    tokens_b: tuple[str, ...]
    breaks_after_a: frozenset[int]
    breaks_after_b: frozenset[int]
    phrases_a: tuple[frozenset[int], ...]
    phrases_b: tuple[frozenset[int], ...]

    @property
    def size_a(self) -> int:
        return len(self.tokens_a)

    @property
    def size_b(self) -> int:
        return len(self.tokens_b)


@dataclass(frozen=True)
class Alignment:
    """一套候选对齐。

    pairs      逐词配对 (pos_a, pos_b)，同一套内 A、B 位置均不得重复。
    references 跨句引用 (pos_b, source_pos_a)：B 词元引用 A 版来源位置。
    """

    candidate_id: str
    pairs: tuple[tuple[int, int], ...]
    references: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class Mandatory:
    """必须公开的结论词元位置（按版本分别给出，1-based）。"""

    positions_a: frozenset[int]
    positions_b: frozenset[int]


@dataclass(frozen=True)
class ReleaseRequest:
    """一次放行检查的完整输入。"""

    document: Document
    alignments: tuple[Alignment, ...]
    # 授权公开的原文来源闭区间，如 ((1, 2), (4, 4)) 表示来源 1、2、4。
    authorized_ranges: tuple[tuple[int, int], ...]
    # 来源权重；未列出的来源默认权重 1.0。
    source_weights: Mapping[int, float]
    mandatory: Mandatory


@dataclass(frozen=True)
class ReleaseDecision:
    """放行结论。

    released               True 放行（含可公开区间），False 整份拒绝外发。
    intervals_a/intervals_b 两版可公开闭区间，按原序排列、互不重叠。
    unauthorized_sources   全部候选对齐中被引用但未授权的来源编号（升序），
                           供内审核对拦截归因。
    retained_sources       放行方案实际保留的来源编号集合（同一来源只计一次）。
    retained_weight        保留来源的总权重。
    segment_count          放行段数。
    reason                 结论说明。
    """

    released: bool
    intervals_a: tuple[tuple[int, int], ...]
    intervals_b: tuple[tuple[int, int], ...]
    unauthorized_sources: tuple[int, ...]
    retained_sources: frozenset[int]
    retained_weight: float
    segment_count: int
    reason: str
