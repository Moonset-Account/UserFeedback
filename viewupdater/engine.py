"""视图删除预演引擎。

算法（包语义，等值连接）：

1. 由至多三张基表与等值连接条件枚举全部连接见证（witness），同一基表行
   可以出现在多个见证中；每个见证投影出一个投影值。
2. 每个可删基表行对应一个位掩码，记录它一旦删除会摧毁哪些见证。
3. 可删行不超过 16 个，因此枚举全部 ``2^n`` 个子集；对每个子集精确重算
   视图各投影值的重数，校验请求值被精确消去、其余值与重数保持原样。
4. 可行集合中先最小化总代价，代价相同再按被删主键序列的字典序选解。
5. 无可行集合时给出结构化证据（无法触及的见证、必然波及的未请求值、
   请求超过现有重数）以及最接近可行的尝试。
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Mapping, Sequence

from .model import (
    BaseTable,
    ClosestAttempt,
    DeletePlan,
    DeleteRequest,
    DeletableRow,
    DeletionItem,
    Infeasibility,
    InfeasibilityEvidence,
    JoinCondition,
    MultiplicityRow,
    ProjectionColumn,
    Witness,
    STATUS_DEFICIT,
    STATUS_MISSING,
    STATUS_OK,
    STATUS_OVER_REDUCED,
    STATUS_REQUESTED,
    STATUS_SIDE_EFFECT,
)

#: 无解原因代码。
REASON_UNCOVERABLE_WITNESS = "uncoverable_witness"
REASON_FORCED_SIDE_EFFECT = "forced_side_effect"
REASON_REQUEST_EXCEEDS_AVAILABLE = "request_exceeds_available"
REASON_MISSING_REQUESTED_VALUE = "missing_requested_value"
REASON_EXACTNESS_CONFLICT = "exactness_conflict"

MAX_DELETABLE_ROWS = 16


# --------------------------------------------------------------------------- #
# 输入校验
# --------------------------------------------------------------------------- #
def _validate_inputs(
    tables: Sequence[BaseTable],
    joins: Sequence[JoinCondition],
    projections: Sequence[ProjectionColumn],
    requests: Sequence[DeleteRequest],
    deletable: Sequence[DeletableRow],
) -> None:
    if not 1 <= len(tables) <= 3:
        raise ValueError("基表数量必须在 1 到 3 张之间")
    names = [t.name for t in tables]
    if len(set(names)) != len(names):
        raise ValueError(f"基表重名: {names}")
    table_by_name = {t.name: t for t in tables}

    # 连接条件引用合法、连接图连通。
    adjacency: dict[str, set[str]] = {n: set() for n in names}
    for jc in joins:
        if jc.left_table not in table_by_name or jc.right_table not in table_by_name:
            raise ValueError(f"连接条件引用了未知表: {jc}")
        if jc.left_table == jc.right_table:
            raise ValueError(f"不支持自连接: {jc}")
        adjacency[jc.left_table].add(jc.right_table)
        adjacency[jc.right_table].add(jc.left_table)
    if len(tables) > 1:
        seen = {names[0]}
        stack = [names[0]]
        while stack:
            cur = stack.pop()
            for nxt in adjacency[cur]:
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        if seen != set(names):
            raise ValueError("连接条件必须把所有基表连成一个连通图")

    # 连接列在表上存在（空表无法检查，跳过）。
    for jc in joins:
        lt = table_by_name[jc.left_table]
        rt = table_by_name[jc.right_table]
        if lt.rows and jc.left_column not in lt.rows[0]:
            raise ValueError(f"表 {lt.name!r} 上不存在连接列 {jc.left_column!r}")
        if rt.rows and jc.right_column not in rt.rows[0]:
            raise ValueError(f"表 {rt.name!r} 上不存在连接列 {jc.right_column!r}")

    # 投影列合法、别名唯一。
    if not projections:
        raise ValueError("至少需要一个投影列")
    aliases = [p.alias for p in projections]
    if len(set(aliases)) != len(aliases):
        raise ValueError(f"投影别名重复: {aliases}")
    for pc in projections:
        if pc.table not in table_by_name:
            raise ValueError(f"投影列引用了未知表: {pc}")
        tbl = table_by_name[pc.table]
        if tbl.rows and pc.column not in tbl.rows[0]:
            raise ValueError(f"表 {tbl.name!r} 上不存在投影列 {pc.column!r}")

    # 请求本身合法，且同一投影值只能有一条请求。
    if not requests:
        raise ValueError("删除请求不能为空（无请求时应直接得到空修改清单）")
    req_values: set[tuple[Any, ...]] = set()
    for req in requests:
        if len(req.value) != len(projections):
            raise ValueError(
                f"请求值 {req.value!r} 的维度与投影列数 {len(projections)} 不一致"
            )
        if req.value in req_values:
            raise ValueError(f"同一投影值存在重复请求: {req.value!r}")
        req_values.add(req.value)

    # 可删行引用合法。
    for dr in deletable:
        if dr.table not in table_by_name:
            raise ValueError(f"可删行引用了未知表: {dr}")


# --------------------------------------------------------------------------- #
# 连接见证构建
# --------------------------------------------------------------------------- #
def build_witnesses(
    tables: Sequence[BaseTable],
    joins: Sequence[JoinCondition],
    projections: Sequence[ProjectionColumn],
) -> tuple[Witness, ...]:
    """枚举全部连接见证并完成投影。

    表按 ``tables`` 的给定顺序逐张生长；每加入一张表，就检查所有两端都已
    出现的等值条件。空基表自然产生空见证集合。
    """
    table_by_name = {t.name: t for t in tables}
    conds_between: dict[frozenset[str], list[JoinCondition]] = defaultdict(list)
    for jc in joins:
        conds_between[frozenset((jc.left_table, jc.right_table))].append(jc)

    # partials: list[dict[table_name -> row_index]]
    partials: list[dict[str, int]] = [{tables[0].name: i} for i in range(len(tables[0].rows))]
    for tbl in tables[1:]:
        grown: list[dict[str, int]] = []
        for partial in partials:
            for idx, _row in enumerate(tbl.rows):
                candidate = dict(partial)
                candidate[tbl.name] = idx
                ok = True
                for other_name, other_idx in partial.items():
                    for jc in conds_between.get(frozenset((tbl.name, other_name)), ()):
                        if tbl.name == jc.left_table:
                            new_col, old_col, old_table = (
                                jc.left_column,
                                jc.right_column,
                                jc.right_table,
                            )
                        else:
                            new_col, old_col, old_table = (
                                jc.right_column,
                                jc.left_column,
                                jc.left_table,
                            )
                        if tbl.rows[idx][new_col] != table_by_name[old_table].rows[other_idx][old_col]:
                            ok = False
                            break
                    if not ok:
                        break
                if ok:
                    grown.append(candidate)
        partials = grown

    witnesses: list[Witness] = []
    for wid, partial in enumerate(partials):
        projected = tuple(
            table_by_name[pc.table].rows[partial[pc.table]][pc.column]
            for pc in projections
        )
        witnesses.append(Witness(witness_id=wid, rows=dict(partial), projected_value=projected))
    return tuple(witnesses)


# --------------------------------------------------------------------------- #
# 重算
# --------------------------------------------------------------------------- #
def recompute_view(
    tables: Sequence[BaseTable],
    joins: Sequence[JoinCondition],
    projections: Sequence[ProjectionColumn],
    deleted_rows: Mapping[str, set[tuple[Any, ...]]] | None = None,
) -> dict[tuple[Any, ...], int]:
    """独立重算连接视图的包：``投影值 -> 重数``。

    deleted_rows 为 ``表名 -> 被删主键集合``，被删行不参与连接。该函数走
    完整的构建流程，可用于与引擎的位掩码增量结果交叉核对。
    """
    deleted_rows = deleted_rows or {}
    kept_tables: list[BaseTable] = []
    for tbl in tables:
        removed = deleted_rows.get(tbl.name, set())
        if removed:
            kept_rows = [
                row
                for row in tbl.rows
                if tuple(row[c] for c in tbl.key_columns) not in removed
            ]
            kept_tables.append(BaseTable(tbl.name, kept_rows, tbl.key_columns))
        else:
            kept_tables.append(tbl)
    witnesses = build_witnesses(kept_tables, joins, projections)
    bag: dict[tuple[Any, ...], int] = defaultdict(int)
    for w in witnesses:
        bag[w.projected_value] += 1
    return dict(bag)


# --------------------------------------------------------------------------- #
# 主入口
# --------------------------------------------------------------------------- #
def plan_view_deletion(
    tables: Sequence[BaseTable],
    joins: Sequence[JoinCondition],
    projections: Sequence[ProjectionColumn],
    requests: Sequence[DeleteRequest],
    deletable: Sequence[DeletableRow],
) -> DeletePlan:
    """预演实现视图删除效果的基表修改，返回 :class:`DeletePlan`。"""
    _validate_inputs(tables, joins, projections, requests, deletable)
    table_by_name = {t.name: t for t in tables}
    witnesses = build_witnesses(tables, joins, projections)

    # 可删行按全局限定主键（表名 + 主键值）排序，得到稳定的全局次序。
    ordered = sorted(deletable, key=lambda d: d.qualified_id)
    if len(ordered) > MAX_DELETABLE_ROWS:
        raise ValueError(
            f"可删行数量 {len(ordered)} 超过上限 {MAX_DELETABLE_ROWS}"
        )
    n = len(ordered)

    # (table, row_index) -> 可删行全局下标。
    index_of: dict[tuple[str, int], int] = {}
    for idx, dr in enumerate(ordered):
        tbl = table_by_name[dr.table]
        matches = [
            i
            for i, row in enumerate(tbl.rows)
            if tuple(row[c] for c in tbl.key_columns) == dr.key
        ]
        if not matches:
            raise ValueError(f"可删行在基表中不存在: {dr.qualified_id}")
        index_of[(dr.table, matches[0])] = idx

    # 每个见证被哪些可删行覆盖（位掩码）。
    witness_masks: list[int] = []
    for w in witnesses:
        mask = 0
        for table_name, row_idx in w.rows.items():
            pos = index_of.get((table_name, row_idx))
            if pos is not None:
                mask |= 1 << pos
        witness_masks.append(mask)

    # 每个可删行删除后会摧毁哪些见证。
    destroy_masks = [0] * n
    for wid, mask in enumerate(witness_masks):
        bits = mask
        while bits:
            low = bits & -bits
            pos = low.bit_length() - 1
            destroy_masks[pos] |= 1 << wid
            bits ^= low

    costs = [dr.cost for dr in ordered]
    original: dict[tuple[Any, ...], int] = defaultdict(int)
    for w in witnesses:
        original[w.projected_value] += 1

    request_by_value = {req.value: req.eliminate for req in requests}
    requested_values = set(request_by_value)

    # ---------------- 枚举全部子集（n <= 16，最多 65536 个） --------------- #
    best_feasible: tuple[Any, ...] | None = None  # (cost, bits, mask)
    best_any: tuple[Any, ...] | None = None       # (remaining, side, cost, bits, mask)
    total_subsets = 1 << n
    for subset in range(total_subsets):
        # 并集掩码：同一见证被多个被删行支撑时只摧毁一次。
        union_mask = 0
        cost = 0.0
        bits = subset
        while bits:
            low = bits & -bits
            pos = low.bit_length() - 1
            union_mask |= destroy_masks[pos]
            cost += costs[pos]
            bits ^= low

        destroyed: dict[tuple[Any, ...], int] = defaultdict(int)
        wbits = union_mask
        while wbits:
            wlow = wbits & -wbits
            wid = wlow.bit_length() - 1
            destroyed[witnesses[wid].projected_value] += 1
            wbits ^= wlow

        remaining = 0
        side_effects = 0
        over_reduced = False
        for value, removed in destroyed.items():
            old = original[value]
            if removed > old:  # 防御：删除只能摧毁已存在的见证
                over_reduced = True
            if value in requested_values:
                want = request_by_value[value]
                # 欠账按“请求量”与“实际可消去量”之差计；即使把现有副本
                # 全部摧毁，超过现有重数的请求部分仍然无法满足。
                if want > removed:
                    remaining += want - removed
                if removed > want:
                    side_effects += removed - want
            else:
                side_effects += removed
        for value, want in request_by_value.items():
            if value not in destroyed and want > 0:
                remaining += want
        bit_count = subset.bit_count()

        if remaining == 0 and side_effects == 0 and not over_reduced:
            rank = (cost, bit_count, subset)
            if best_feasible is None or rank < best_feasible:
                best_feasible = rank
        any_rank = (remaining, side_effects, cost, bit_count, subset)
        if best_any is None or any_rank < best_any:
            best_any = any_rank

    # ---------------- 组装结果 --------------------------------------------- #
    if best_feasible is not None:
        chosen_mask = best_feasible[2]
        deletions = _build_deletions(chosen_mask, ordered, destroy_masks, witnesses)
        total_cost = float(best_feasible[0])
        destroyed = _destroyed_of(chosen_mask, destroy_masks, witnesses)
        recomputed = _all_multiplicity_rows(destroyed, original, request_by_value)
        return DeletePlan(True, deletions, total_cost, recomputed, witnesses)

    evidence = _build_evidence(
        witnesses,
        witness_masks,
        destroy_masks,
        ordered,
        original,
        request_by_value,
    )
    closest = _build_closest(best_any, ordered, destroy_masks, witnesses, original, request_by_value)
    reason_codes = tuple(sorted({e.reason for e in evidence} or {REASON_EXACTNESS_CONFLICT}))
    return DeletePlan(
        feasible=False,
        deletions=(),
        total_cost=0.0,
        recomputed=closest.differences,
        witnesses=witnesses,
        infeasibility=Infeasibility(reason_codes, evidence, closest),
    )


# --------------------------------------------------------------------------- #
# 内部辅助
# --------------------------------------------------------------------------- #
def _destroyed_of(
    subset: int,
    destroy_masks: Sequence[int],
    witnesses: Sequence[Witness],
) -> dict[tuple[Any, ...], int]:
    """子集删除后每个投影值被摧毁的见证数。

    关键：先把各行的摧毁掩码取**并集**再统计，确保同一见证即使被多个
    被删行共同支撑，也只计数一次（见证只存在一份，摧毁一次即消失）。
    """
    union_mask = 0
    bits = subset
    while bits:
        low = bits & -bits
        pos = low.bit_length() - 1
        union_mask |= destroy_masks[pos]
        bits ^= low
    destroyed: dict[tuple[Any, ...], int] = defaultdict(int)
    for wid in _iter_set_bits(union_mask):
        destroyed[witnesses[wid].projected_value] += 1
    return dict(destroyed)


def _build_deletions(
    subset: int,
    ordered: Sequence[DeletableRow],
    destroy_masks: Sequence[int],
    witnesses: Sequence[Witness],
) -> tuple[DeletionItem, ...]:
    items: list[DeletionItem] = []
    bits = subset
    while bits:
        low = bits & -bits
        pos = low.bit_length() - 1
        dr = ordered[pos]
        destroyed_ids = tuple(
            witnesses[wid].witness_id
            for wid in _iter_set_bits(destroy_masks[pos])
        )
        items.append(
            DeletionItem(
                table=dr.table,
                key=dr.key,
                cost=dr.cost,
                witnesses_destroyed=destroyed_ids,
            )
        )
        bits ^= low
    return tuple(items)


def _iter_set_bits(mask: int):
    while mask:
        low = mask & -mask
        yield low.bit_length() - 1
        mask ^= low


def _all_multiplicity_rows(
    destroyed: Mapping[tuple[Any, ...], int],
    original: Mapping[tuple[Any, ...], int],
    request_by_value: Mapping[tuple[Any, ...], int],
) -> tuple[MultiplicityRow, ...]:
    """全量重算对照：原视图中的每个值一行，按投影值排序。"""
    rows: list[MultiplicityRow] = []
    for value in sorted(original.keys(), key=lambda v: tuple(map(repr, v))):
        old = original[value]
        removed = destroyed.get(value, 0)
        new = old - removed
        want = request_by_value.get(value, 0)
        if value in request_by_value:
            status = STATUS_REQUESTED if removed == want else STATUS_OVER_REDUCED
        else:
            status = STATUS_OK if removed == 0 else STATUS_SIDE_EFFECT
        rows.append(
            MultiplicityRow(
                value=value,
                old_multiplicity=old,
                new_multiplicity=new,
                requested_elimination=want,
                status=status,
            )
        )
    return tuple(rows)


def _build_closest(
    best_any: tuple[Any, ...] | None,
    ordered: Sequence[DeletableRow],
    destroy_masks: Sequence[int],
    witnesses: Sequence[Witness],
    original: Mapping[tuple[Any, ...], int],
    request_by_value: Mapping[tuple[Any, ...], int],
) -> ClosestAttempt:
    assert best_any is not None
    _remaining, _side, cost, _bits, subset = best_any
    destroyed = _destroyed_of(subset, destroy_masks, witnesses)

    differences: list[MultiplicityRow] = []
    remaining_total = 0
    side_total = 0
    all_values = set(original) | set(request_by_value)
    for value in sorted(all_values, key=lambda v: tuple(map(repr, v))):
        old = original.get(value, 0)
        removed = destroyed.get(value, 0)
        new = old - removed
        want = request_by_value.get(value, 0)
        if value in request_by_value:
            if old == 0:
                status = STATUS_MISSING
            elif removed == want:
                status = STATUS_REQUESTED
            elif removed > want:
                status = STATUS_OVER_REDUCED
            else:
                # 请求了但实际消去量不足：仍归入过度/不足大类，
                # 报告渲染按 status 文案区分；这里用专用状态。
                status = STATUS_DEFICIT
            # 欠账按请求量与实际消去量之差计（见枚举循环中的同一口径）。
            if want > removed:
                remaining_total += want - removed
            if removed > want:
                side_total += removed - want
        else:
            status = STATUS_OK if removed == 0 else STATUS_SIDE_EFFECT
            side_total += removed
        if old != new or (value in request_by_value and removed < want):
            differences.append(
                MultiplicityRow(
                    value=value,
                    old_multiplicity=old,
                    new_multiplicity=new,
                    requested_elimination=want,
                    status=status,
                )
            )

    selected = tuple(ordered[pos].qualified_id for pos in _iter_set_bits(subset))
    return ClosestAttempt(
        selected=selected,
        differences=tuple(differences),
        remaining_deficit=remaining_total,
        side_effects=side_total,
        total_cost=float(cost),
    )


def _build_evidence(
    witnesses: Sequence[Witness],
    witness_masks: Sequence[int],
    destroy_masks: Sequence[int],
    ordered: Sequence[DeletableRow],
    original: Mapping[tuple[Any, ...], int],
    request_by_value: Mapping[tuple[Any, ...], int],
) -> tuple[InfeasibilityEvidence, ...]:
    evidence: list[InfeasibilityEvidence] = []

    # 1) 请求超过现有重数 / 请求的值不存在。
    for value in sorted(request_by_value, key=lambda v: tuple(map(repr, v))):
        want = request_by_value[value]
        have = original.get(value, 0)
        if have == 0:
            evidence.append(
                InfeasibilityEvidence(
                    reason=REASON_MISSING_REQUESTED_VALUE,
                    projected_value=value,
                    witness_id=None,
                    detail=f"投影值 {value!r} 在原视图中不存在，无法消去 {want} 份",
                )
            )
        elif want > have:
            evidence.append(
                InfeasibilityEvidence(
                    reason=REASON_REQUEST_EXCEEDS_AVAILABLE,
                    projected_value=value,
                    witness_id=None,
                    detail=(
                        f"投影值 {value!r} 现有重数 {have}，"
                        f"请求消去 {want} 份，最多只能消去 {have} 份"
                    ),
                )
            )

    # 2) 见证级证据：不可触及的见证、必然改变其他结果的见证。
    for w, mask in zip(witnesses, witness_masks):
        if w.projected_value not in request_by_value:
            continue
        if mask == 0:
            evidence.append(
                InfeasibilityEvidence(
                    reason=REASON_UNCOVERABLE_WITNESS,
                    projected_value=w.projected_value,
                    witness_id=w.witness_id,
                    detail=(
                        f"见证 {w.witness_id}（投影值 {w.projected_value!r}）"
                        f"不含任何可删基表行，任何删除都无法消去它"
                    ),
                )
            )
            continue

        illegal_choices: list[
            tuple[int, dict[tuple[Any, ...], int], dict[tuple[Any, ...], int]]
        ] = []
        for pos in _iter_set_bits(mask):
            full = _full_destruction(pos, destroy_masks, witnesses)
            unwanted = _unwanted_from_full(full, request_by_value)
            if unwanted:
                illegal_choices.append((pos, full, unwanted))
        if len(illegal_choices) == mask.bit_count():
            # 选“最温和”的非法候选报告其必然造成的改变，避免跨候选夸大。
            mildest_pos, mildest_full, _mildest_unwanted = min(
                illegal_choices,
                key=lambda pc: (
                    sum(pc[2].values()),
                    tuple(map(repr, pc[2].keys())),
                    ordered[pc[0]].qualified_id,
                ),
            )
            forced_rows = tuple(
                MultiplicityRow(
                    value=value,
                    old_multiplicity=original[value],
                    new_multiplicity=original[value] - count,
                    requested_elimination=request_by_value.get(value, 0),
                    status=(
                        STATUS_OVER_REDUCED
                        if value in request_by_value
                        else STATUS_SIDE_EFFECT
                    ),
                )
                for value, count in sorted(
                    mildest_full.items(), key=lambda kv: tuple(map(repr, kv[0]))
                )
            )
            row_ids = [ordered[pos].qualified_id for pos, _f, _u in illegal_choices]
            evidence.append(
                InfeasibilityEvidence(
                    reason=REASON_FORCED_SIDE_EFFECT,
                    projected_value=w.projected_value,
                    witness_id=w.witness_id,
                    detail=(
                        f"要消去见证 {w.witness_id}（投影值 {w.projected_value!r}）"
                        f"只能删除 {row_ids}，而每个选择都会改变其他结果"
                        f"（波及未请求投影值，或使该请求值的消去量超出请求重数）；"
                        f"其中最温和的选择 {ordered[mildest_pos].qualified_id} "
                        f"的必然改变见 forced_changes"
                    ),
                    forced_changes=forced_rows,
                )
            )

    return tuple(evidence)


def _full_destruction(
    pos: int,
    destroy_masks: Sequence[int],
    witnesses: Sequence[Witness],
) -> dict[tuple[Any, ...], int]:
    """删除第 pos 个可删行时，每个投影值被摧毁的见证总数。"""
    destroyed: dict[tuple[Any, ...], int] = defaultdict(int)
    for wid in _iter_set_bits(destroy_masks[pos]):
        destroyed[witnesses[wid].projected_value] += 1
    return dict(destroyed)


def _unwanted_from_full(
    full: Mapping[tuple[Any, ...], int],
    request_by_value: Mapping[tuple[Any, ...], int],
) -> dict[tuple[Any, ...], int]:
    """从完整摧毁计数中筛出违反精确性约束的部分。

    * 未请求投影值：被摧毁的每份见证都是多余改变；
    * 请求投影值 v：该行摧毁 d 份 v 的见证，若 d 超过请求量，超出部分
      （d - request(v)）属于无法避免的过度消去。
    """
    unwanted: dict[tuple[Any, ...], int] = {}
    for value, count in full.items():
        if value in request_by_value:
            overflow = count - request_by_value[value]
            if overflow > 0:
                unwanted[value] = overflow
        else:
            unwanted[value] = count
    return unwanted
