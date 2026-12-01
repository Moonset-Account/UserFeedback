"""候选间冲突判定与可重放见证。

两个候选 ``P``、``Q`` 在一种允许组合 ``(朗读端模式 R, 听者模式 L)``
下发生冲突，当且仅当以下任一情况成立：

1. **完整短语误认（full_full）**：两者的某条合法听感混淆类元组相同，
   且听者模式 ``L`` 下的切词边界（随编辑调整后）相容——边界集合相等；
2. **提前确认误认（prefix_full）**：候选在朗读端模式 ``R`` 下至少三段时，
   其前两段*真前缀*的某条合法听感类元组，与另一条完整短语的某条合法
   听感类元组相同即冲突——听者会在第二段结束处把整条对方短语确认下来。
   该判定只比较类元组（切词边界仍随编辑调整并记录在见证中，供逐项重放）。
   候选只有一到两段、前缀即整句时不产生此类冲突，因为那等同于完整短语
   确认，应走 full_full 的边界相容判定。两个方向都检查。

方言模式在一次朗读中固定；允许的组合由输入的 ``allowed_pairs`` 给出，
只对这些组合做判定。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from .perception import (
    ConfusionMap,
    Perception,
    transform_boundaries,
)
from .segmentation import prefix_cutoff


@dataclass(frozen=True)
class ConflictWitness:
    """一次冲突的完整、可重放依据。"""

    candidate_a: int
    candidate_b: int
    kind: str  # "full_full" | "prefix_full"
    reader_mode: str
    listener_mode: str
    # prefix_full 时，哪一方只朗读了前两段前缀；full_full 时为 None。
    prefix_side: Optional[str]
    perception_a: Perception
    perception_b: Perception
    boundaries_a: Tuple[int, ...]
    boundaries_b: Tuple[int, ...]
    matched_classes: Tuple[int, ...]
    explanation: str


@dataclass
class ConflictGraph:
    """候选冲突图。

    adjacency   ``i -> set(j)`` 的邻居表（候选按输入顺序的内部下标）；
    witnesses   每个无序候选对的第一条确定性见证（无冲突则不在字典中）；
    all_pairs   全部存在冲突的无序候选对 ``(i, j)``（``i < j``）。
    """

    adjacency: Dict[int, set] = field(default_factory=dict)
    witnesses: Dict[Tuple[int, int], ConflictWitness] = field(
        default_factory=dict
    )

    @property
    def all_pairs(self) -> List[Tuple[int, int]]:
        return sorted(self.witnesses.keys())


# ---------------------------------------------------------------------------
# 内部数据结构
# ---------------------------------------------------------------------------

@dataclass
class _Prepared:
    index: int
    candidate_id: int
    syllables: Tuple[str, ...]
    own_lengths: Tuple[int, ...]
    rhythm: Tuple[int, ...]
    perceptions: List[Perception]
    # mode -> (词长元组, 累计边界, 总音节数)
    mode_segments: Dict[str, Tuple[Tuple[int, ...], Tuple[int, ...], int]]
    # mode -> 前两段前缀的 [(听感, 调整后边界), ...]（由生成器预算）
    prefix_perceptions: Dict[
        str, List[Tuple[Perception, Tuple[int, ...]]]
    ] = field(default_factory=dict)


def _perception_boundaries(
    base_bounds: Sequence[int],
    total: int,
    perception: Perception,
) -> Tuple[int, ...]:
    return transform_boundaries(base_bounds, total, perception.edit)


def build_conflict_graph(
    prepared: Sequence[_Prepared],
    allowed_pairs: Sequence[Tuple[str, str]],
) -> ConflictGraph:
    """在预处理后的候选上构建冲突图。"""

    graph = ConflictGraph(adjacency={p.index: set() for p in prepared})
    n = len(prepared)

    # 为每个 (候选, 模式) 预先建立：
    #   完整听感索引  classes -> (perception, 调整后边界)
    #   前缀听感索引  同上，但只取朗读端模式前两段
    full_index: Dict[Tuple[int, str], Dict[Tuple[int, ...], Tuple[Perception, Tuple[int, ...]]]] = {}
    prefix_index: Dict[Tuple[int, str], Dict[Tuple[int, ...], Tuple[Perception, Tuple[int, ...]]]] = {}

    for p in prepared:
        for mode, (_lengths, bounds, total) in p.mode_segments.items():
            full_map: Dict[Tuple[int, ...], Tuple[Perception, Tuple[int, ...]]] = {}
            for perc in p.perceptions:
                # 空听感（唯一音节被漏读）不构成可确认的短语，排除在
                # 冲突匹配之外；它仍保留在合法听感枚举中供重放/审计。
                if not perc.classes:
                    continue
                pb = _perception_boundaries(bounds, total, perc)
                full_map.setdefault(perc.classes, (perc, pb))
            full_index[(p.index, mode)] = full_map

            cutoff = prefix_cutoff(bounds, total, 2)
            prefix_map: Dict[Tuple[int, ...], Tuple[Perception, Tuple[int, ...]]] = {}
            if cutoff < total:
                # 只有当前两段前缀是*真前缀*（候选至少三段）时才建立前缀
                # 索引；前缀即整句时提前确认与完整短语确认无异，必须只走
                # full_full 的边界相容判定，不能绕过它。
                for perc, pb in p.prefix_perceptions[mode]:
                    if not perc.classes:
                        continue
                    prefix_map.setdefault(perc.classes, (perc, pb))
            prefix_index[(p.index, mode)] = prefix_map

    pair_list = [(r, l) for (r, l) in allowed_pairs]

    for ai in range(n):
        a = prepared[ai]
        for bi in range(ai + 1, n):
            b = prepared[bi]
            witness = _find_first_witness(
                a, b, pair_list, full_index, prefix_index
            )
            if witness is not None:
                graph.adjacency[ai].add(bi)
                graph.adjacency[bi].add(ai)
                graph.witnesses[(ai, bi)] = witness

    return graph


def _find_first_witness(
    a: _Prepared,
    b: _Prepared,
    pair_list: Sequence[Tuple[str, str]],
    full_index: Mapping,
    prefix_index: Mapping,
) -> Optional[ConflictWitness]:
    # 组合按输入顺序；每个组合内部先 full_full 再两个方向的 prefix_full。
    for reader_mode, listener_mode in pair_list:
        fa = full_index[(a.index, listener_mode)]
        fb = full_index[(b.index, listener_mode)]

        # 1) 完整 vs 完整。
        # 按 A 侧听感的枚举顺序遍历（精确 -> 漏读 -> 重复），使见证
        # 优先选择最自然（编辑最少）的那条；类元组需同时存在于 B 侧。
        for cls, (pa, ba_bounds) in fa.items():
            if cls not in fb:
                continue
            pb, bb_bounds = fb[cls]
            if ba_bounds == bb_bounds:
                return ConflictWitness(
                    candidate_a=a.candidate_id,
                    candidate_b=b.candidate_id,
                    kind="full_full",
                    reader_mode=reader_mode,
                    listener_mode=listener_mode,
                    prefix_side=None,
                    perception_a=pa,
                    perception_b=pb,
                    boundaries_a=ba_bounds,
                    boundaries_b=bb_bounds,
                    matched_classes=cls,
                    explanation=(
                        f"模式组合 ({reader_mode!r}, {listener_mode!r}) 下，"
                        f"候选 {a.candidate_id} 与 {b.candidate_id} 的完整短语"
                        f"存在相同听感 {cls}，且听者模式切词边界 "
                        f"{ba_bounds} 相同"
                    ),
                )

        # 2) 前缀 vs 完整（两个方向）。
        # 提前确认误认的本质是：听者在第二段结束时听到的类元组恰好等于
        # 另一条完整短语的某条合法听感——此时无论双方切词边界是否一致，
        # 听者都会把整条对方短语确认下来，因此只比较类元组；边界仍记录
        # 在见证中供逐项重放。
        for prefix_side, pref_owner, full_owner in (
            ("a", a, b),
            ("b", b, a),
        ):
            pre_map = prefix_index[(pref_owner.index, reader_mode)]
            other_full = full_index[(full_owner.index, listener_mode)]
            # 按前缀听感枚举顺序（编辑最少优先）。
            for cls, (pp, pbounds) in pre_map.items():
                if cls not in other_full:
                    continue
                fp, fbounds = other_full[cls]
                if prefix_side == "a":
                    return ConflictWitness(
                        candidate_a=a.candidate_id,
                        candidate_b=b.candidate_id,
                        kind="prefix_full",
                        reader_mode=reader_mode,
                        listener_mode=listener_mode,
                        prefix_side="a",
                        perception_a=pp,
                        perception_b=fp,
                        boundaries_a=pbounds,
                        boundaries_b=fbounds,
                        matched_classes=cls,
                        explanation=_prefix_explanation(
                            a.candidate_id,
                            b.candidate_id,
                            reader_mode,
                            listener_mode,
                            cls,
                            pbounds,
                            fbounds,
                        ),
                    )
                return ConflictWitness(
                    candidate_a=a.candidate_id,
                    candidate_b=b.candidate_id,
                    kind="prefix_full",
                    reader_mode=reader_mode,
                    listener_mode=listener_mode,
                    prefix_side="b",
                    perception_a=fp,
                    perception_b=pp,
                    boundaries_a=fbounds,
                    boundaries_b=pbounds,
                    matched_classes=cls,
                    explanation=_prefix_explanation(
                        b.candidate_id,
                        a.candidate_id,
                        reader_mode,
                        listener_mode,
                        cls,
                        pbounds,
                        fbounds,
                        reverse=True,
                        pair=(a.candidate_id, b.candidate_id),
                    ),
                )
    return None


def _prefix_explanation(
    prefix_id: int,
    full_id: int,
    reader_mode: str,
    listener_mode: str,
    classes: Tuple[int, ...],
    prefix_bounds: Tuple[int, ...],
    full_bounds: Tuple[int, ...],
    reverse: bool = False,
    pair: Optional[Tuple[int, int]] = None,
) -> str:
    if reverse and pair is not None:
        return (
            f"模式组合 ({reader_mode!r}, {listener_mode!r}) 下，候选 "
            f"{pair[1]} 前两段前缀的听感 {classes}（边界 {prefix_bounds}）"
            f"可被误认为候选 {pair[0]} 的完整短语（边界 {full_bounds}），"
            f"听者可能在第二段结束即确认"
        )
    return (
        f"模式组合 ({reader_mode!r}, {listener_mode!r}) 下，候选 "
        f"{prefix_id} 前两段前缀的听感 {classes}（边界 {prefix_bounds}）"
        f"可被误认为候选 {full_id} 的完整短语（边界 {full_bounds}），"
        f"听者可能在第二段结束即确认"
    )


# ---------------------------------------------------------------------------
# 逐项重放
# ---------------------------------------------------------------------------

def replay_witness(
    witness: ConflictWitness,
    confusion: ConfusionMap,
) -> dict:
    """把冲突见证重放成逐音节的结构化记录。

    返回普通字典（JSON 友好），包含双方的：
      * 原始合成音节；
      * 采用的编辑（exact / skip@i / repeat@i）；
      * 逐位听到的音节与所属混淆类、类内成员；
      * 调整后的切词边界；
    以及最终匹配结论。
    """

    def _replay_side(perc: Perception, bounds: Tuple[int, ...]) -> dict:
        steps = []
        for pos, (syllable, cid) in enumerate(
            zip(perc.produced, perc.classes)
        ):
            members = sorted(confusion.members_of(cid))
            steps.append(
                {
                    "position": pos,
                    "heard_syllable": syllable,
                    "confusion_class": cid,
                    "class_members": list(members),
                    "class_canonical": confusion.canonical_of_class(cid),
                }
            )
        return {
            "edit": perc.edit.render(),
            "edit_kind": perc.edit.kind,
            "edit_index": perc.edit.index,
            "produced_syllables": list(perc.produced),
            "class_sequence": list(perc.classes),
            "steps": steps,
            "adjusted_boundaries": list(bounds),
        }

    return {
        "candidate_a": witness.candidate_a,
        "candidate_b": witness.candidate_b,
        "conflict_kind": witness.kind,
        "reader_mode": witness.reader_mode,
        "listener_mode": witness.listener_mode,
        "prefix_side": witness.prefix_side,
        "matched_class_sequence": list(witness.matched_classes),
        "side_a": _replay_side(witness.perception_a, witness.boundaries_a),
        "side_b": _replay_side(witness.perception_b, witness.boundaries_b),
        "explanation": witness.explanation,
    }
