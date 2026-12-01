"""码本生成器主入口。

输入
----
``generate_codebook(candidates, vocabulary, confusable_groups, modes,
allowed_pairs, rhythm_quotas)``

* candidates：至多 18 条候选，每条给出编号、词（字符串按字符拆成
  单音节，或显式音节序列）；
* vocabulary / confusable_groups：小词表与可听混音节组，构造
  :class:`ConfusionMap`；
* modes：``{模式名: 切词策略}``，策略取值见 :mod:`segmentation`；
* allowed_pairs：允许的 ``(朗读端模式, 听者模式)`` 组合；
* rhythm_quotas：``{节奏元组: 至少保留数目}``；节奏元组即候选自身
  各词音节数组成的元组。

输出 :class:`CodebookResult`，含选中编号、每条被排除候选的冲突依据或
配额取舍、完整冲突对与见证。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .conflict import (
    ConflictGraph,
    ConflictWitness,
    _Prepared,
    build_conflict_graph,
    replay_witness,
)
from .perception import (
    ConfusionMap,
    Perception,
    legal_perceptions,
    transform_boundaries,
)
from .segmentation import (
    cumulative_boundaries,
    prefix_cutoff,
    segment_candidate,
)
from .selector import SelectionResult, maximum_safe_subset


@dataclass(frozen=True)
class Candidate:
    """一条候选短语。

    candidate_id  候选编号（唯一非负整数，决胜依据）；
    words         词序列；字符串按字符拆为单音节，序列元素必须是 str；
    """

    candidate_id: int
    words: Sequence[Any]

    def syllables_and_lengths(self) -> Tuple[Tuple[str, ...], Tuple[int, ...]]:
        syllables: List[str] = []
        lengths: List[int] = []
        for w in self.words:
            if isinstance(w, str):
                parts = list(w)
            elif isinstance(w, Sequence):
                parts = [str(s) for s in w]
            else:
                raise TypeError(
                    f"候选 {self.candidate_id} 的词必须是 str 或音节序列"
                )
            if not parts:
                raise ValueError(f"候选 {self.candidate_id} 含空词")
            syllables.extend(parts)
            lengths.append(len(parts))
        if not syllables:
            raise ValueError(f"候选 {self.candidate_id} 为空短语")
        return tuple(syllables), tuple(lengths)


@dataclass(frozen=True)
class ExclusionReason:
    """被排除候选的依据。"""

    candidate_id: int
    reason: str
    # "conflict" | "quota_tradeoff" | "infeasible_quota"
    conflict_with: Optional[int]
    witness: Optional[ConflictWitness]
    detail: str


@dataclass
class CodebookResult:
    selected: Tuple[int, ...]
    excluded: Tuple[ExclusionReason, ...]
    conflicts: List[Tuple[int, int]]
    witnesses: Dict[Tuple[int, int], ConflictWitness]
    rhythm_of: Dict[int, Tuple[int, ...]]
    feasible: bool
    quota_shortfall: Dict[Tuple[int, ...], int]
    candidate_count: int

    def replay(self, confusion: ConfusionMap) -> List[dict]:
        """对全部冲突见证逐项重放（合成音节）。"""
        return [
            replay_witness(w, confusion)
            for _, w in sorted(self.witnesses.items())
        ]


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def generate_codebook(
    candidates: Sequence[Candidate],
    vocabulary: Sequence[str],
    confusable_groups: Sequence[Sequence[str]] = (),
    modes: Mapping[str, object] = None,
    allowed_pairs: Sequence[Tuple[str, str]] = (),
    rhythm_quotas: Mapping[Sequence[int], int] = None,
) -> CodebookResult:
    if modes is None:
        modes = {"default": "as_words"}
    if rhythm_quotas is None:
        rhythm_quotas = {}

    # -- 基础校验 ----------------------------------------------------------
    if not (1 <= len(candidates) <= 18):
        raise ValueError("候选数目必须在 1..18 之间")
    ids = [c.candidate_id for c in candidates]
    if len(set(ids)) != len(ids) or any(
        not isinstance(i, int) or i < 0 for i in ids
    ):
        raise ValueError("候选编号必须为唯一的非负整数")

    confusion = ConfusionMap(vocabulary, confusable_groups)

    mode_names = tuple(modes.keys())
    if not mode_names:
        raise ValueError("至少需要一种方言模式")
    norm_pairs: List[Tuple[str, str]] = []
    for pair in allowed_pairs:
        if (
            not isinstance(pair, (list, tuple))
            or len(pair) != 2
        ):
            raise ValueError(f"非法模式组合: {pair!r}")
        r, l = pair
        if r not in modes or l not in modes:
            raise ValueError(f"模式组合引用了未声明模式: {pair!r}")
        norm_pairs.append((r, l))
    # 去重保序
    seen_pairs = set()
    dedup_pairs: List[Tuple[str, str]] = []
    for p in norm_pairs:
        if p not in seen_pairs:
            seen_pairs.add(p)
            dedup_pairs.append(p)
    if not dedup_pairs:
        raise ValueError("allowed_pairs 不能为空")

    # -- 候选预处理 --------------------------------------------------------
    ordered = sorted(candidates, key=lambda c: c.candidate_id)
    prepared: List[_Prepared] = []
    rhythm_of: Dict[int, Tuple[int, ...]] = {}
    rhythm_keys: List[Tuple[int, ...]] = []

    for idx, cand in enumerate(ordered):
        syllables, own_lengths = cand.syllables_and_lengths()
        # 词表校验
        for s in syllables:
            confusion.class_of(s)
        rhythm = own_lengths
        rhythm_of[cand.candidate_id] = rhythm
        if rhythm not in rhythm_keys:
            rhythm_keys.append(rhythm)

        perceptions = legal_perceptions(syllables, confusion)

        mode_segments: Dict[str, Tuple[Tuple[int, ...], Tuple[int, ...], int]] = {}
        prefix_perceptions: Dict[
            str, List[Tuple[Perception, Tuple[int, ...]]]
        ] = {}
        total = len(syllables)
        for mode_name, policy in modes.items():
            lengths = segment_candidate(total, own_lengths, policy)
            bounds = cumulative_boundaries(lengths)
            mode_segments[mode_name] = (lengths, bounds, total)

            cutoff = prefix_cutoff(bounds, total, 2)
            if cutoff == total:
                continue  # build_conflict_graph 会复用完整听感
            prefix_syl = syllables[:cutoff]
            prefix_base_bounds = tuple(b for b in bounds if b < cutoff)
            entries: List[Tuple[Perception, Tuple[int, ...]]] = []
            for perc in legal_perceptions(prefix_syl, confusion):
                pb = transform_boundaries(
                    prefix_base_bounds, cutoff, perc.edit
                )
                entries.append((perc, pb))
            prefix_perceptions[mode_name] = entries

        prepared.append(
            _Prepared(
                index=idx,
                candidate_id=cand.candidate_id,
                syllables=syllables,
                own_lengths=own_lengths,
                rhythm=rhythm,
                perceptions=perceptions,
                mode_segments=mode_segments,
                prefix_perceptions=prefix_perceptions,
            )
        )

    # -- 配额校验与映射 ----------------------------------------------------
    quota_by_rhythm: Dict[Tuple[int, ...], int] = {}
    for key, q in rhythm_quotas.items():
        tkey = tuple(int(x) for x in key)
        if q < 0:
            raise ValueError(f"节奏 {tkey} 的配额为负数")
        quota_by_rhythm[tkey] = int(q)
    unknown = [k for k in quota_by_rhythm if k not in rhythm_keys]
    if unknown:
        raise ValueError(f"配额引用了不存在的节奏类: {unknown!r}")
    if sum(quota_by_rhythm.values()) > len(prepared):
        raise ValueError("配额之和超过候选总数")

    rhythm_class_index = {r: i for i, r in enumerate(rhythm_keys)}
    cls_of = [rhythm_class_index[p.rhythm] for p in prepared]
    quota_by_class = {
        rhythm_class_index[r]: q for r, q in quota_by_rhythm.items()
    }

    # -- 冲突图与选择 ------------------------------------------------------
    graph = build_conflict_graph(prepared, dedup_pairs)
    selection: SelectionResult = maximum_safe_subset(
        graph.adjacency, cls_of, quota_by_class
    )

    chosen_idx = set(selection.chosen)
    chosen_ids = {ordered[i].candidate_id for i in chosen_idx}

    shortfall_by_rhythm = {
        rhythm_keys[c]: gap
        for c, gap in selection.quota_shortfall.items()
    }

    # -- 排除依据 ----------------------------------------------------------
    excluded: List[ExclusionReason] = []
    for idx, cand in enumerate(ordered):
        if idx in chosen_idx:
            continue
        reason = _explain_exclusion(
            idx=idx,
            cand_id=cand.candidate_id,
            prepared=prepared,
            graph=graph,
            chosen_idx=chosen_idx,
            cls_of=cls_of,
            quota_by_class=quota_by_class,
            counts_in_selection=_counts(selection.chosen, cls_of),
            feasible=selection.feasible,
        )
        excluded.append(reason)

    return CodebookResult(
        selected=tuple(sorted(chosen_ids)),
        excluded=tuple(excluded),
        conflicts=graph.all_pairs,
        witnesses=dict(graph.witnesses),
        rhythm_of=rhythm_of,
        feasible=selection.feasible,
        quota_shortfall=shortfall_by_rhythm,
        candidate_count=len(ordered),
    )


def _counts(
    chosen: Sequence[int], cls_of: Sequence[int]
) -> Dict[int, int]:
    counts: Dict[int, int] = {}
    for i in chosen:
        counts[cls_of[i]] = counts.get(cls_of[i], 0) + 1
    return counts


def _explain_exclusion(
    idx: int,
    cand_id: int,
    prepared: Sequence[_Prepared],
    graph: ConflictGraph,
    chosen_idx: set,
    cls_of: Sequence[int],
    quota_by_class: Mapping[int, int],
    counts_in_selection: Mapping[int, int],
    feasible: bool,
) -> ExclusionReason:
    neighbors = sorted(graph.adjacency[idx] & chosen_idx)

    if not feasible:
        # 配额本身在冲突图下不可满足：所有排除都标注不可行，并尽量附上
        # 一条与已选候选的冲突见证。
        witness = _witness_for(idx, neighbors, graph)
        other = prepared[neighbors[0]].candidate_id if neighbors else None
        return ExclusionReason(
            candidate_id=cand_id,
            reason="infeasible_quota",
            conflict_with=other,
            witness=witness,
            detail=(
                "节奏配额在当前冲突图下无法同时满足"
                + (
                    f"；与已选候选 {other} 冲突"
                    if other is not None
                    else "；该候选未与任何已选候选冲突，但整体配额不可行"
                )
            ),
        )

    if not neighbors:
        # 可行解中未被选中且无已选邻居：只可能出现在配额为 0 的节奏类
        # （最大独立集本身会包含全部无关节点，故实践中不会到达这里）。
        return ExclusionReason(
            candidate_id=cand_id,
            reason="quota_tradeoff",
            conflict_with=None,
            witness=None,
            detail="所在节奏类配额为 0，按配额取舍排除",
        )

    other_idx = neighbors[0]
    other_id = prepared[other_idx].candidate_id
    witness = _witness_for(idx, neighbors, graph)
    own_cls = cls_of[idx]
    own_quota = quota_by_class.get(own_cls, 0)
    own_have = counts_in_selection.get(own_cls, 0)

    if own_quota > 0 and own_have >= own_quota:
        reason_kind = "quota_tradeoff"
        detail = (
            f"与已选候选 {other_id} 冲突（见见证）；所在节奏类 "
            f"{prepared[idx].rhythm} 配额 {own_quota} 已由 "
            f"{own_have} 条满足，按配额取舍排除本候选"
        )
    else:
        reason_kind = "conflict"
        detail = (
            f"与已选候选 {other_id} 冲突（见见证），保留编号较小/"
            f"字典序优先的独立集成员"
        )

    return ExclusionReason(
        candidate_id=cand_id,
        reason=reason_kind,
        conflict_with=other_id,
        witness=witness,
        detail=detail,
    )


def _witness_for(
    idx: int,
    neighbor_indices: Sequence[int],
    graph: ConflictGraph,
) -> Optional[ConflictWitness]:
    for j in neighbor_indices:
        key = (min(idx, j), max(idx, j))
        if key in graph.witnesses:
            return graph.witnesses[key]
    return None
