"""装订过程求解器。

两阶段枚举（页规模至多 12）：

1. **入批分配枚举**：确定每页在哪一道工序首次进入打孔页段（或始终不进入）。
   - 显式页集合模式：分配由工序页集合唯一确定，只做一致性校验；
   - 页段规模模式：回溯枚举，受孔标观测、单调嵌套规模与插入端规则剪枝。
2. **最终页序枚举**：对每个入批分配，枚举未叠放页的外端分布、各批次的
   左/右端选择与批内拓扑序，并用已知页序先后整体校验。

所有枚举均带上限；触顶时结果如实标记为非穷尽，必然性结论仅对已枚举集合负责。
"""

from __future__ import annotations

from collections import defaultdict
from typing import Dict, List, Mapping, Optional, Sequence, Set, Tuple

from .model import (
    Case,
    InsertSide,
    Interpretation,
    MarkStatus,
    Replay,
    SolveResult,
    StepReplay,
)

DEFAULT_ENTRY_LIMIT = 100_000
DEFAULT_ORDER_LIMIT = 100_000
_NEVER = -1


def solve(
    case: Case,
    entry_limit: int = DEFAULT_ENTRY_LIMIT,
    order_limit: int = DEFAULT_ORDER_LIMIT,
) -> SolveResult:
    """求一个装订复核实例的全部可行解释与必然同批页对。"""

    # ---------- 阶段 1：入批分配 ----------
    if all(op.explicit for op in case.operations):
        entries, entry_exhaustive = _entries_from_explicit(case)
    elif not any(op.explicit for op in case.operations):
        entries, entry_exhaustive = _entries_from_sizes(case, entry_limit)
    else:
        raise ValueError("所有工序必须统一使用 stack_size 或统一使用 pages")

    if not entries:
        return SolveResult(
            feasible=False,
            interpretations=(),
            necessary_same_entry_batch=frozenset(),
            necessary_co_punched=frozenset(),
            ambiguous_pairs=frozenset(),
            pair_replays={},
            entry_exhaustive=entry_exhaustive,
            order_exhaustive=True,
        )

    # ---------- 阶段 2：最终页序与重放 ----------
    # 一个可行解释 = 最终页序 + 工序记录（入批分配）。
    # 不同入批分配可能产生同一最终页序，二者都必须保留。
    interpretations: List[Interpretation] = []
    seen_keys: Set[Tuple[Tuple[str, ...], Tuple[Tuple[str, int], ...]]] = set()
    order_budget = order_limit
    order_exhaustive = True

    for entry in entries:
        if order_budget <= 0:
            order_exhaustive = False
            break
        orders, exhausted = _generate_orders(case, entry, order_budget)
        if not exhausted:
            order_exhaustive = False
        entry_key = tuple(sorted(entry.items()))
        for final_order in orders:
            dedup_key = (final_order, entry_key)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)
            interpretations.append(
                _build_interpretation(case, entry, final_order)
            )
            order_budget -= 1
            if order_budget <= 0:
                order_exhaustive = False
                break

    if not interpretations:
        return SolveResult(
            feasible=False,
            interpretations=(),
            necessary_same_entry_batch=frozenset(),
            necessary_co_punched=frozenset(),
            ambiguous_pairs=frozenset(),
            pair_replays={},
            entry_exhaustive=entry_exhaustive,
            order_exhaustive=order_exhaustive,
        )

    # ---------- 同批关系 ----------
    same_sets, copunch_sets = _relation_sets(interpretations)
    necessary_same = _intersection(same_sets)
    necessary_co = _intersection(copunch_sets)
    union_same = _union(same_sets)
    union_co = _union(copunch_sets)
    ambiguous = (union_same | union_co) - (necessary_same | necessary_co)

    pair_replays = _build_pair_replays(
        ambiguous, interpretations
    )

    return SolveResult(
        feasible=True,
        interpretations=tuple(interpretations),
        necessary_same_entry_batch=frozenset(necessary_same),
        necessary_co_punched=frozenset(necessary_co),
        ambiguous_pairs=frozenset(ambiguous),
        pair_replays=pair_replays,
        entry_exhaustive=entry_exhaustive,
        order_exhaustive=order_exhaustive,
    )


# --------------------------------------------------------------------------- #
# 入批分配
# --------------------------------------------------------------------------- #

def _entry_compatible(case: Case, page: str, entry: int) -> bool:
    """页 ``page`` 是否可能在工序 ``entry`` 首次进入页段。"""
    for t, op in enumerate(case.operations):
        status = case.status_of(page, op.mark)
        if status is MarkStatus.UNKNOWN:
            continue
        inside = t >= entry
        if inside and status is MarkStatus.ABSENT:
            return False
        if not inside and status is MarkStatus.PRESENT:
            return False
    return True


def _never_compatible(case: Case, page: str) -> bool:
    """页是否可能始终不进入任何打孔页段。"""
    return all(
        case.status_of(page, op.mark) is not MarkStatus.PRESENT
        for op in case.operations
    )


def _entries_from_sizes(
    case: Case, limit: int
) -> Tuple[List[Dict[str, int]], bool]:
    ops = case.operations
    sizes = [op.stack_size for op in ops]
    n = len(case.pages)
    t_count = len(ops)

    for i in range(1, t_count):
        if sizes[i] < sizes[i - 1]:
            return [], True
    if sizes[-1] > n:
        return [], True

    allowed: Dict[str, Set[int]] = {}
    for page in case.pages:
        choices = {t for t in range(t_count) if _entry_compatible(case, page, t)}
        if _never_compatible(case, page):
            choices.add(_NEVER)
        if not choices:
            return [], True
        allowed[page] = choices

    results: List[Dict[str, int]] = []
    assignment: Dict[str, int] = {}
    counts = [0] * t_count
    exhaustive = True

    def backtrack(i: int) -> None:
        nonlocal exhaustive
        if len(results) >= limit:
            exhaustive = False
            return
        if i == n:
            cumulative = 0
            for t in range(t_count):
                cumulative += counts[t]
                if cumulative != sizes[t]:
                    return
            results.append(dict(assignment))
            return

        page = case.pages[i]
        for choice in sorted(allowed[page], key=lambda x: (x == _NEVER, x)):
            if choice != _NEVER:
                counts[choice] += 1
            assignment[page] = choice

            # 仅做不会误杀的可行性剪枝：任何单一工序的入批计数都不能超过
            # 该工序段规模；累计匹配只能在叶节点判断——部分分配下当前累计
            # 数超过早期工序规模是正常现象（说明这些页属于更晚批次），
            # 因为计数只会增长，无法靠后续页降回来。
            feasible_prune = all(
                counts[t] <= sizes[t] for t in range(t_count)
            )

            if feasible_prune:
                backtrack(i + 1)

            assignment.pop(page, None)
            if choice != _NEVER:
                counts[choice] -= 1

    backtrack(0)
    return results, exhaustive


def _entries_from_explicit(
    case: Case,
) -> Tuple[List[Dict[str, int]], bool]:
    ops = case.operations
    entry: Dict[str, int] = {}
    prev: Optional[Set[str]] = None

    for t, op in enumerate(ops):
        current = set(op.pages)
        if prev is not None and not prev <= current:
            return [], True
        for page in current:
            if page not in entry:
                entry[page] = t
        prev = current

    for page in case.pages:
        if page not in entry:
            if not _never_compatible(case, page):
                return [], True
            entry[page] = _NEVER

    for page, e in entry.items():
        if e != _NEVER and not _entry_compatible(case, page, e):
            return [], True

    return [entry], True


# --------------------------------------------------------------------------- #
# 最终页序枚举
# --------------------------------------------------------------------------- #

def _linear_extensions(
    nodes: Sequence[str], precedence: Sequence[Tuple[str, str]]
) -> List[Tuple[str, ...]]:
    node_set = set(nodes)
    indeg: Dict[str, int] = {p: 0 for p in nodes}
    graph: Dict[str, List[str]] = defaultdict(list)
    for a, b in precedence:
        if a in node_set and b in node_set:
            graph[a].append(b)
            indeg[b] += 1

    results: List[Tuple[str, ...]] = []
    path: List[str] = []
    on_path: Set[str] = set()

    def extend() -> None:
        if len(path) == len(nodes):
            results.append(tuple(path))
            return
        ready = [p for p in nodes if indeg[p] == 0 and p not in on_path]
        for p in ready:
            on_path.add(p)
            path.append(p)
            for nxt in graph[p]:
                indeg[nxt] -= 1
            extend()
            for nxt in graph[p]:
                indeg[nxt] += 1
            path.pop()
            on_path.remove(p)

    extend()
    return results


def _generate_orders(
    case: Case, entry: Mapping[str, int], budget: int
) -> Tuple[List[Tuple[str, ...]], bool]:
    t_count = len(case.operations)
    batches: List[List[str]] = [[] for _ in range(t_count)]
    never_pages: List[str] = []
    for page in case.pages:
        e = entry[page]
        if e == _NEVER:
            never_pages.append(page)
        else:
            batches[e].append(page)

    # 未叠放页自身的拓扑序与左右外端切分
    never_splits: List[Tuple[Tuple[str, ...], Tuple[str, ...]]] = []
    for order in _linear_extensions(never_pages, case.precedence):
        for k in range(len(order) + 1):
            never_splits.append((order[:k], order[k:]))

    # 各批次内部拓扑序
    batch_orders: List[List[Tuple[str, ...]]] = [
        _linear_extensions(batch, case.precedence) for batch in batches
    ]
    if any(not orders for orders in batch_orders):
        return [], True

    # 端选择：非空批次 t（t>=1）受工序 t 的 side 约束
    free_steps = [
        t
        for t in range(1, t_count)
        if batches[t] and case.operations[t].side is InsertSide.EITHER
    ]
    fixed_side = {
        t: (
            InsertSide.LEFT
            if case.operations[t].side is InsertSide.LEFT
            else InsertSide.RIGHT
        )
        for t in range(1, t_count)
        if batches[t] and case.operations[t].side is not InsertSide.EITHER
    }
    patterns = _side_patterns(free_steps, fixed_side)

    precedence = set(case.precedence)

    def respects_precedence(final_order: Sequence[str]) -> bool:
        pos = {p: i for i, p in enumerate(final_order)}
        return all(pos[a] < pos[b] for a, b in precedence)

    orders: List[Tuple[str, ...]] = []
    seen: Set[Tuple[str, ...]] = set()
    exhausted = True

    def enumerate_blocks(
        pattern: Mapping[int, InsertSide],
        left_never: Tuple[str, ...],
        right_never: Tuple[str, ...],
    ) -> None:
        nonlocal exhausted
        left_step_ids = [
            t for t in range(1, t_count) if pattern.get(t) is InsertSide.LEFT
        ]
        right_step_ids = [
            t for t in range(1, t_count) if pattern.get(t) is InsertSide.RIGHT
        ]
        # 块序列：左未叠放 -> 左扩批次（外到内）-> 初始批 -> 右扩批次（内到外）-> 右未叠放
        block_steps = (
            [(-1, None)]
            + [(t, InsertSide.LEFT) for t in reversed(left_step_ids)]
            + [(0, None)]
            + [(t, InsertSide.RIGHT) for t in right_step_ids]
            + [(-2, None)]
        )

        chosen: List[Tuple[str, ...]] = []

        def block_choices(step: int) -> List[Tuple[str, ...]]:
            if step == -1:
                return [left_never]
            if step == -2:
                return [right_never]
            return batch_orders[step]

        def combine(idx: int) -> None:
            nonlocal exhausted
            if len(orders) >= budget:
                exhausted = False
                return
            if idx == len(block_steps):
                final_order = tuple(p for block in chosen for p in block)
                if final_order not in seen and respects_precedence(final_order):
                    seen.add(final_order)
                    orders.append(final_order)
                return
            step = block_steps[idx][0]
            for variant in block_choices(step):
                chosen.append(variant)
                combine(idx + 1)
                chosen.pop()
                if len(orders) >= budget:
                    exhausted = False
                    return

        combine(0)

    for pattern in patterns:
        for left_never, right_never in never_splits:
            enumerate_blocks(pattern, left_never, right_never)
            if len(orders) >= budget:
                return orders, False

    return orders, exhausted


def _side_patterns(
    free_steps: Sequence[int], fixed: Mapping[int, InsertSide]
) -> List[Dict[int, InsertSide]]:
    base = dict(fixed)
    if not free_steps:
        return [dict(base)]
    patterns: List[Dict[int, InsertSide]] = []

    def grow(i: int, current: Dict[int, InsertSide]) -> None:
        if i == len(free_steps):
            patterns.append(dict(current))
            return
        step = free_steps[i]
        for side in (InsertSide.LEFT, InsertSide.RIGHT):
            current[step] = side
            grow(i + 1, current)
        current.pop(step, None)

    grow(0, dict(base))
    return patterns


# --------------------------------------------------------------------------- #
# 解释与重放
# --------------------------------------------------------------------------- #

def _build_interpretation(
    case: Case, entry: Mapping[str, int], final_order: Tuple[str, ...]
) -> Interpretation:
    t_count = len(case.operations)
    pos = {p: i for i, p in enumerate(final_order)}
    segments: List[FrozenSet[str]] = []
    steps: List[StepReplay] = []
    cumulative_left: List[str] = []
    cumulative_right: List[str] = []
    entry_side: Dict[str, Optional[InsertSide]] = {
        p: None for p in case.pages
    }

    for t in range(t_count):
        members = frozenset(
            p for p in case.pages if entry[p] != _NEVER and entry[p] <= t
        )
        segments.append(members)
        ordered = tuple(p for p in final_order if p in members)
        inserted = tuple(p for p in final_order if entry[p] == t)

        if t == 0 or not inserted:
            side_used = None
        else:
            prev_members = frozenset(
                p for p in case.pages if entry[p] != _NEVER and entry[p] <= t - 1
            )
            prev_positions = [pos[p] for p in prev_members]
            new_positions = [pos[p] for p in inserted]
            if max(new_positions) < min(prev_positions):
                side_used = InsertSide.LEFT
            elif min(new_positions) > max(prev_positions):
                side_used = InsertSide.RIGHT
            else:  # pragma: no cover - 枚举结构保证连续端扩张
                raise RuntimeError("内部错误：新批未出现在叠放段端头")

        if side_used is InsertSide.LEFT:
            cumulative_left = list(inserted) + cumulative_left
            for p in inserted:
                entry_side[p] = InsertSide.LEFT
        elif side_used is InsertSide.RIGHT:
            cumulative_right = cumulative_right + list(inserted)
            for p in inserted:
                entry_side[p] = InsertSide.RIGHT

        steps.append(
            StepReplay(
                step=t,
                mark=case.operations[t].mark,
                side_used=side_used,
                segment=ordered,
                inserted_batch=inserted,
                cumulative_left=tuple(cumulative_left),
                cumulative_right=tuple(cumulative_right),
            )
        )

    public_entry = {
        p: (None if entry[p] == _NEVER else entry[p]) for p in case.pages
    }
    replay = Replay(
        final_order=final_order,
        entry_step=public_entry,
        steps=tuple(steps),
    )
    return Interpretation(
        final_order=final_order,
        entry_step=public_entry,
        entry_side=entry_side,
        segments=tuple(segments),
        replay=replay,
    )


# --------------------------------------------------------------------------- #
# 同批关系
# --------------------------------------------------------------------------- #

def _canonical_pair(a: str, b: str) -> Tuple[str, str]:
    return (a, b) if a <= b else (b, a)


def _pairs_from_entry(
    entry: Mapping[str, Optional[int]]
) -> Tuple[Set[Tuple[str, str]], Set[Tuple[str, str]]]:
    groups: Dict[int, List[str]] = defaultdict(list)
    punched: List[str] = []
    for page, e in entry.items():
        if e is None:
            continue
        groups[e].append(page)
        punched.append(page)

    same_entry: Set[Tuple[str, str]] = set()
    for members in groups.values():
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                same_entry.add(_canonical_pair(a, b))

    co_punched: Set[Tuple[str, str]] = set()
    for i, a in enumerate(punched):
        for b in punched[i + 1:]:
            co_punched.add(_canonical_pair(a, b))
    return same_entry, co_punched


def _relation_sets(
    interpretations: Sequence[Interpretation],
) -> Tuple[List[Set[Tuple[str, str]]], List[Set[Tuple[str, str]]]]:
    same_sets: List[Set[Tuple[str, str]]] = []
    co_sets: List[Set[Tuple[str, str]]] = []
    for interp in interpretations:
        same, co = _pairs_from_entry(interp.entry_step)
        same_sets.append(same)
        co_sets.append(co)
    return same_sets, co_sets


def _intersection(sets: Sequence[Set[Tuple[str, str]]]) -> Set[Tuple[str, str]]:
    if not sets:
        return set()
    result = set(sets[0])
    for s in sets[1:]:
        result &= s
    return result


def _union(sets: Sequence[Set[Tuple[str, str]]]) -> Set[Tuple[str, str]]:
    result: Set[Tuple[str, str]] = set()
    for s in sets:
        result |= s
    return result


def _build_pair_replays(
    ambiguous: Set[Tuple[str, str]],
    interpretations: Sequence[Interpretation],
) -> Dict[Tuple[str, str], Tuple[Replay, Replay]]:
    replays: Dict[Tuple[str, str], Tuple[Replay, Replay]] = {}
    for pair in sorted(ambiguous):
        positive: Optional[Interpretation] = None
        negative: Optional[Interpretation] = None
        for interp in interpretations:
            same, co = _pairs_from_entry(interp.entry_step)
            if positive is None and (pair in same or pair in co):
                positive = interp
            if negative is None and pair not in co:
                negative = interp
            if positive is not None and negative is not None:
                break
        if negative is None:
            # 必然共同打孔但入批批次有歧义：取“不同批进入”的解释作对照
            for interp in interpretations:
                same, _ = _pairs_from_entry(interp.entry_step)
                if pair not in same:
                    negative = interp
                    break
        if positive is not None and negative is not None:
            replays[pair] = (positive.replay, negative.replay)
    return replays
