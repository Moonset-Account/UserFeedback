"""脱敏放行检查核心引擎。

判定原则（题面）：

1. 一个译文片段在每套候选对齐下都会标出它用到的原文来源
   （配对中的 A 版词元，加上跨句引用到的 A 版位置）。
2. 只要有一个来源在任一候选对齐下未经授权，该片段就必须遮盖；
   即可放行片段的来源集合取所有候选对齐的“安全交集”。
3. 每段获准摘录在两版中各占一个连续区间，段内词元在每套对齐下
   相互有对应（双射），各段保留原序、互不重叠，且不得跨越断句点
   或拆开不可拆短语。
4. 所有必留结论在每种解释下都能公开时，先最大化保留来源总权重
   （同一来源只计一次），再最小化段数；否则整份拒绝外发。
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import Alignment, Document, ReleaseDecision, ReleaseRequest


def same_position_alignment(
    candidate_id: str,
    size: int,
    references: tuple[tuple[int, int], ...] = (),
) -> Alignment:
    """构造按同位置配对 (1,1),(2,2),... 的候选对齐。"""

    return Alignment(
        candidate_id=candidate_id,
        pairs=tuple((i, i) for i in range(1, size + 1)),
        references=tuple(references),
    )


def _expand_ranges(ranges: tuple[tuple[int, int], ...], limit: int) -> frozenset[int]:
    authorized: set[int] = set()
    for low, high in ranges:
        if not (1 <= low <= high <= limit):
            raise ValueError(f"授权区间越界或非法: {(low, high)}（合法来源位置 1..{limit}）")
        authorized.update(range(low, high + 1))
    return frozenset(authorized)


def _validate(document: Document, alignments: tuple[Alignment, ...],
              mandatory_a: frozenset[int], mandatory_b: frozenset[int]) -> None:
    na, nb = document.size_a, document.size_b
    for bad in document.breaks_after_a:
        if not 1 <= bad < na:
            raise ValueError(f"A 版断句位置越界: {bad}")
    for bad in document.breaks_after_b:
        if not 1 <= bad < nb:
            raise ValueError(f"B 版断句位置越界: {bad}")
    for phrase in (*document.phrases_a, *document.phrases_b):
        if not phrase:
            raise ValueError("不可拆短语不能为空")
    for phrase in document.phrases_a:
        if any(not 1 <= p <= na for p in phrase):
            raise ValueError(f"A 版短语位置越界: {set(phrase)}")
    for phrase in document.phrases_b:
        if any(not 1 <= p <= nb for p in phrase):
            raise ValueError(f"B 版短语位置越界: {set(phrase)}")
    if not alignments:
        raise ValueError("至少需要一套候选对齐")
    for alignment in alignments:
        seen_a: set[int] = set()
        seen_b: set[int] = set()
        for pos_a, pos_b in alignment.pairs:
            if not (1 <= pos_a <= na and 1 <= pos_b <= nb):
                raise ValueError(
                    f"对齐 {alignment.candidate_id} 配对越界: {(pos_a, pos_b)}"
                )
            if pos_a in seen_a or pos_b in seen_b:
                raise ValueError(
                    f"对齐 {alignment.candidate_id} 中位置重复配对: {(pos_a, pos_b)}"
                )
            seen_a.add(pos_a)
            seen_b.add(pos_b)
        for pos_b, src_a in alignment.references:
            if not (1 <= pos_b <= nb and 1 <= src_a <= na):
                raise ValueError(
                    f"对齐 {alignment.candidate_id} 跨句引用越界: {(pos_b, src_a)}"
                )
    if any(not 1 <= p <= na for p in mandatory_a):
        raise ValueError("A 版必留位置越界")
    if any(not 1 <= p <= nb for p in mandatory_b):
        raise ValueError("B 版必留位置越界")


@dataclass(frozen=True)
class _Segment:
    """一个候选放行段：两版上的闭区间 + 实际保留的授权来源。"""

    interval_a: tuple[int, int]
    interval_b: tuple[int, int]
    sources: frozenset[int]
    mask_a: int
    mask_b: int


def _pair_sources(alignment: Alignment) -> dict[tuple[int, int], frozenset[int]]:
    refs_by_b: dict[int, set[int]] = {}
    for pos_b, src_a in alignment.references:
        refs_by_b.setdefault(pos_b, set()).add(src_a)
    result: dict[tuple[int, int], frozenset[int]] = {}
    for pos_a, pos_b in alignment.pairs:
        sources = {pos_a}
        sources.update(refs_by_b.get(pos_b, ()))
        result[(pos_a, pos_b)] = frozenset(sources)
    return result


def _respects_phrases(interval: tuple[int, int],
                      phrases: tuple[frozenset[int], ...]) -> bool:
    low, high = interval
    for phrase in phrases:
        inside = [p for p in phrase if low <= p <= high]
        if inside and len(inside) != len(phrase):
            return False  # 短语被区间边界拆开
    return True


def _enumerate_segments(
    document: Document,
    alignments: tuple[Alignment, ...],
    authorized: frozenset[int],
) -> tuple[list[_Segment], frozenset[int]]:
    """枚举所有在每套对齐下都安全且合法的候选段，并汇总未授权来源。"""

    per_alignment = [_pair_sources(al) for al in alignments]
    pair_maps = [
        {a: b for (a, b) in alignment.pairs}
        for alignment in alignments
    ]
    inverse_maps = [
        {b: a for (a, b) in alignment.pairs}
        for alignment in alignments
    ]

    used_sources: set[int] = set()
    for table in per_alignment:
        for sources in table.values():
            used_sources.update(sources)
    unauthorized = frozenset(used_sources - authorized)

    def interval_ok(interval: tuple[int, int], size: int,
                    breaks: frozenset[int],
                    phrases: tuple[frozenset[int], ...]) -> bool:
        low, high = interval
        if not (1 <= low <= high <= size):
            return False
        if any(low <= cut < high for cut in breaks):
            return False
        return _respects_phrases(interval, phrases)

    segments: list[_Segment] = []
    na, nb = document.size_a, document.size_b
    for la in range(1, na + 1):
        for ha in range(la, na + 1):
            ia = (la, ha)
            if not interval_ok(ia, na, document.breaks_after_a, document.phrases_a):
                continue
            for lb in range(1, nb + 1):
                for hb in range(lb, nb + 1):
                    ib = (lb, hb)
                    if not interval_ok(ib, nb, document.breaks_after_b,
                                       document.phrases_b):
                        continue
                    if ha - la != hb - lb:
                        continue  # 段内词元数量必须一致才能双射对应
                    sources: set[int] = set()
                    ok = True
                    for table, forward, backward in zip(
                        per_alignment, pair_maps, inverse_maps
                    ):
                        mapped_b: list[int] = []
                        for pa in range(la, ha + 1):
                            pb = forward.get(pa)
                            if pb is None or not (lb <= pb <= hb):
                                ok = False
                                break
                            mapped_b.append(pb)
                        if not ok:
                            break
                        if set(mapped_b) != set(range(lb, hb + 1)):
                            ok = False  # 双射：恰好覆盖整个 B 区间
                            break
                        for pb in range(lb, hb + 1):
                            if backward[pb] < la or backward[pb] > ha:
                                ok = False
                                break
                        if not ok:
                            break
                        for pa in range(la, ha + 1):
                            pair_sources = table[(pa, forward[pa])]
                            if not pair_sources <= authorized:
                                ok = False
                                break
                            sources.update(pair_sources)
                        if not ok:
                            break
                    if not ok:
                        continue
                    mask_a = sum(1 << (p - 1) for p in range(la, ha + 1))
                    mask_b = sum(1 << (p - 1) for p in range(lb, hb + 1))
                    segments.append(
                        _Segment(ia, ib, frozenset(sources), mask_a, mask_b)
                    )
    segments.sort(key=lambda s: (s.interval_a, s.interval_b))
    return segments, unauthorized


def _weight_of(sources: frozenset[int], weights: dict[int, float]) -> float:
    return sum(weights.get(src, 1.0) for src in sources)


def _search_plan(
    segments: list[_Segment],
    mandatory_mask_a: int,
    mandatory_mask_b: int,
    weights: dict[int, float],
    attainable_weight: float,
) -> tuple[list[_Segment], ...] | None:
    """主规划器：最大化保留权重，其次最小化段数。返回全部并列最优方案。"""

    best_score: tuple[float, int] | None = None
    best_plans: list[list[_Segment]] = []
    memo: dict[tuple[int, int, int], tuple[float, int]] = {}

    def score(weight: float, count: int) -> tuple[float, int]:
        return (weight, -count)

    def dfs(idx: int, used_a: int, used_b: int, retained: frozenset[int],
            chosen: list[_Segment], weight: float) -> None:
        nonlocal best_score, best_plans
        current = score(weight, len(chosen))
        key = (idx, used_a, used_b)
        prior = memo.get(key)
        if prior is not None and prior >= current:
            return
        memo[key] = current

        covers_mandatory = (
            (used_a & mandatory_mask_a) == mandatory_mask_a
            and (used_b & mandatory_mask_b) == mandatory_mask_b
        )
        if covers_mandatory:
            if best_score is None or current > best_score:
                best_score = current
                best_plans = [list(chosen)]
            elif current == best_score:
                best_plans.append(list(chosen))

        if idx == len(segments):
            return
        # 可采纳上界：剩余可新获得的权重不可能超过全部可获得权重。
        if best_score is not None and weight + attainable_weight < best_score[0]:
            return

        for j in range(idx, len(segments)):
            seg = segments[j]
            if seg.mask_a & used_a or seg.mask_b & used_b:
                continue
            new_retained = retained | seg.sources
            new_weight = _weight_of(new_retained, weights)
            if best_score is not None and new_weight + attainable_weight < best_score[0]:
                continue
            chosen.append(seg)
            dfs(j + 1, used_a | seg.mask_a, used_b | seg.mask_b,
                new_retained, chosen, new_weight)
            chosen.pop()

    dfs(0, 0, 0, frozenset(), [], 0.0)
    if best_score is None:
        return None
    return tuple(best_plans)


def _brute_force_plan(
    segments: list[_Segment],
    mandatory_mask_a: int,
    mandatory_mask_b: int,
    weights: dict[int, float],
) -> tuple[list[_Segment], ...] | None:
    """暴力枚举所有段子集，仅用于测试中与主规划器交叉验证。"""

    best_score: tuple[float, int] | None = None
    best_plans: list[list[_Segment]] = []
    n = len(segments)
    for bits in range(1 << n):
        used_a = used_b = 0
        retained: set[int] = set()
        chosen: list[_Segment] = []
        valid = True
        for i in range(n):
            if not (bits >> i) & 1:
                continue
            seg = segments[i]
            if seg.mask_a & used_a or seg.mask_b & used_b:
                valid = False
                break
            used_a |= seg.mask_a
            used_b |= seg.mask_b
            retained.update(seg.sources)
            chosen.append(seg)
        if not valid:
            continue
        if (used_a & mandatory_mask_a) != mandatory_mask_a:
            continue
        if (used_b & mandatory_mask_b) != mandatory_mask_b:
            continue
        current = (_weight_of(frozenset(retained), weights), -len(chosen))
        if best_score is None or current > best_score:
            best_score = current
            best_plans = [chosen]
        elif current == best_score:
            best_plans.append(chosen)
    if best_score is None:
        return None
    return tuple(best_plans)


def evaluate(request: ReleaseRequest) -> ReleaseDecision:
    """执行一次完整的放行检查并给出结论。"""

    doc = request.document
    _validate(doc, request.alignments,
              request.mandatory.positions_a, request.mandatory.positions_b)
    authorized = _expand_ranges(request.authorized_ranges, doc.size_a)
    weights = dict(request.source_weights)

    segments, unauthorized = _enumerate_segments(
        doc, request.alignments, authorized
    )
    attainable_sources = frozenset().union(
        *(seg.sources for seg in segments)
    ) if segments else frozenset()
    attainable_weight = _weight_of(attainable_sources, weights)

    mandatory_mask_a = sum(1 << (p - 1) for p in request.mandatory.positions_a)
    mandatory_mask_b = sum(1 << (p - 1) for p in request.mandatory.positions_b)

    plans = _search_plan(
        segments, mandatory_mask_a, mandatory_mask_b,
        weights, attainable_weight,
    )
    if plans is None:
        blocked = sorted(
            {p for p in request.mandatory.positions_a
             if not any(seg.mask_a & (1 << (p - 1)) for seg in segments)}
            | {p for p in request.mandatory.positions_b
               if not any(seg.mask_b & (1 << (p - 1)) for seg in segments)}
        )
        return ReleaseDecision(
            released=False,
            intervals_a=(),
            intervals_b=(),
            unauthorized_sources=tuple(sorted(unauthorized)),
            retained_sources=frozenset(),
            retained_weight=0.0,
            segment_count=0,
            reason=(
                "必留结论在至少一种候选解释下无法安全公开"
                f"（无法覆盖的必留位置: {blocked}），整份纪要拒绝外发"
            ),
        )

    plan = plans[0]
    intervals_a = tuple(sorted(seg.interval_a for seg in plan))
    intervals_b = tuple(sorted(seg.interval_b for seg in plan))
    retained = frozenset().union(*(seg.sources for seg in plan))
    return ReleaseDecision(
        released=True,
        intervals_a=intervals_a,
        intervals_b=intervals_b,
        unauthorized_sources=tuple(sorted(unauthorized)),
        retained_sources=frozenset(sorted(retained)),
        retained_weight=_weight_of(retained, weights),
        segment_count=len(plan),
        reason=(
            f"放行 {len(plan)} 段；保留来源 {sorted(retained)}，"
            f"总权重 {_weight_of(retained, weights):g}"
        ),
    )
