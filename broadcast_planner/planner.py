"""封装规划核心：精确子集 DP + 规范化剥离搜索 + 不可安排诊断。

算法概览（n <= 16）：

1. 把终端按编号升序映射到位位置 ``0..n-1``；预计算每个子集作为
   “一个包”的可行性与最小字节成本 ``block_cost[mask]`` 以及所选版本。
   一个子集可行当且仅当：内部无冲突对、所有成员支持版本的交集非空、
   交集中存在某个版本满足 ``接收者数 <= max_slots`` 且有档可容纳。
2. 以“包含当前剩余集合最小编号终端的块”为每个划分的首个规范块
   （规范包顺序正是按包内最小编号升序），用记忆化搜索
   ``solve(mask, budget)`` 求 ``mask`` 在至多 ``budget`` 个包下的
   最优键 ``(总字节, 包数, 编号序键)``。预算按 ``popcount(mask)``
   归一化，避免同一状态因上层预算不同而重复展开。
3. 若搜索返回空（包数上限不可行），用记忆化最少包数 DP 找最小不可
   安排组，并计算“两两不能同包”图的最大团与见证分组，生成
   :class:`~broadcast_planner.model.Diagnosis`。

所有搜索都是精确枚举，不使用启发式；n=16 的最坏情况在本机秒级完成。
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Mapping, Sequence

from .model import (
    BroadcastProblem,
    Diagnosis,
    InfeasiblePlanError,
    MAX_TERMINALS,
    Packet,
    Plan,
    PlanningResult,
    PlannerError,
    ProblemValidationError,
    TerminalSpec,
    VersionSpec,
)

_INF = 10**18


@dataclass(frozen=True)
class _Prepared:
    ids: tuple[int, ...]
    n: int
    id_to_pos: Mapping[int, int]
    version_ids: tuple[str, ...]
    versions: Mapping[str, VersionSpec]
    support_mask: tuple[int, ...]
    conflict_mask: tuple[int, ...]
    position_pairs: tuple[tuple[int, int], ...]
    cap: int  # 用户给定上限（可能大于 n）；None 已归一为 n
    tie_break: str


@dataclass(frozen=True)
class _KeyResult:
    cost: int
    count: int
    tie_key: Any
    blocks: tuple[int, ...]  # 规范剥离顺序的块位掩码


# ---------------------------------------------------------------------------
# 输入规范化与校验
# ---------------------------------------------------------------------------

def _is_real_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _normalize_version(vid: str, raw: Any) -> VersionSpec:
    if isinstance(raw, VersionSpec):
        header = raw.header_len
        slot = raw.slot_cost
        tiers = list(raw.tiers)
        max_slots = raw.max_slots
    elif isinstance(raw, Mapping):
        try:
            header = raw["header_len"]
            slot = raw["slot_cost"]
            tiers = list(raw["tiers"])
            max_slots = raw["max_slots"]
        except KeyError as exc:
            raise ProblemValidationError(
                f"版本 {vid!r} 缺少字段 {exc}（需要 header_len/slot_cost/tiers/max_slots）"
            ) from exc
    else:
        raise ProblemValidationError(
            f"版本 {vid!r} 的规格必须是 VersionSpec 或包含四个字段的映射"
        )

    if not isinstance(vid, str) or not vid:
        raise ProblemValidationError("版本 id 必须是非空字符串")
    if not _is_real_int(header) or header < 0:
        raise ProblemValidationError(f"版本 {vid!r} 的 header_len 必须是非负整数")
    if not _is_real_int(slot) or slot < 0:
        raise ProblemValidationError(f"版本 {vid!r} 的 slot_cost 必须是非负整数")
    if not _is_real_int(max_slots) or max_slots < 1:
        raise ProblemValidationError(f"版本 {vid!r} 的 max_slots 必须是 >= 1 的整数")
    if not isinstance(tiers, Sequence) or isinstance(tiers, (str, bytes)) or not tiers:
        raise ProblemValidationError(f"版本 {vid!r} 的 tiers 必须是非空整数序列")
    norm_tiers: set[int] = set()
    for tier in tiers:
        if not _is_real_int(tier) or tier <= 0:
            raise ProblemValidationError(f"版本 {vid!r} 的密文总长档必须是正整数：{tier!r}")
        norm_tiers.add(tier)
    return VersionSpec(
        id=vid,
        header_len=header,
        slot_cost=slot,
        tiers=tuple(sorted(norm_tiers)),
        max_slots=max_slots,
    )


def prepare(problem: BroadcastProblem) -> _Prepared:
    """校验并规范化 :class:`BroadcastProblem`，供求解与诊断共用。"""
    if not isinstance(problem, BroadcastProblem):
        raise ProblemValidationError("solve/plan_broadcast 需要 BroadcastProblem 实例")

    raw_terms = list(problem.terminals)
    normalized_terms: list[tuple[int, tuple[str, ...]]] = []
    seen_ids: set[int] = set()
    for index, term in enumerate(raw_terms):
        if isinstance(term, TerminalSpec):
            tid = term.id
            supported = list(term.supported_versions)
        elif isinstance(term, (tuple, list)) and len(term) == 2:
            tid, supported_raw = term
            supported = list(supported_raw)
        elif isinstance(term, Mapping) and "id" in term and "supported_versions" in term:
            tid = term["id"]
            supported = list(term["supported_versions"])
        else:
            raise ProblemValidationError(
                f"第 {index} 个终端格式非法：应为 TerminalSpec 或 (编号, 版本列表) 二元组"
            )
        if not _is_real_int(tid):
            raise ProblemValidationError(f"终端编号必须是整数，收到 {tid!r}")
        if tid in seen_ids:
            raise ProblemValidationError(f"终端编号重复：{tid}")
        seen_ids.add(tid)
        if isinstance(supported, (str, bytes)) or not isinstance(supported, Sequence):
            raise ProblemValidationError(f"终端 {tid} 的 supported_versions 必须是版本 id 序列")
        normalized_terms.append((tid, tuple(str(v) for v in supported)))

    n = len(normalized_terms)
    if n > MAX_TERMINALS:
        raise ProblemValidationError(
            f"班组规模上限为 {MAX_TERMINALS} 台，当前有 {n} 台；子集规划是 2^n 精确搜索"
        )

    versions: dict[str, VersionSpec] = {}
    if not isinstance(problem.versions, Mapping) or not problem.versions:
        raise ProblemValidationError("versions 必须是非空映射：版本 id -> 版本规格")
    for vid, raw_spec in problem.versions.items():
        if not isinstance(vid, str) or not vid:
            raise ProblemValidationError(f"版本 id 必须是非空字符串，收到 {vid!r}")
        versions[vid] = _normalize_version(vid, raw_spec)

    ids = tuple(sorted(tid for tid, _ in normalized_terms))
    id_to_pos = {tid: i for i, tid in enumerate(ids)}

    version_ids = tuple(sorted(versions))
    version_index = {vid: i for i, vid in enumerate(version_ids)}
    support_mask = [0] * n
    for tid, supported in normalized_terms:
        mask = 0
        for vid in supported:
            if vid not in version_index:
                raise ProblemValidationError(
                    f"终端 {tid} 登记了未在 versions 中定义的封装版本 {vid!r}"
                )
            mask |= 1 << version_index[vid]
        support_mask[id_to_pos[tid]] = mask

    conflict_mask = [0] * n
    position_pairs: list[tuple[int, int]] = []
    for pair_index, pair in enumerate(problem.conflict_pairs):
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            raise ProblemValidationError(f"第 {pair_index} 个冲突对必须是 (终端A, 终端B)")
        a, b = pair
        if not _is_real_int(a) or not _is_real_int(b):
            raise ProblemValidationError(f"冲突对 {pair!r} 的终端编号必须是整数")
        if a == b:
            raise ProblemValidationError(f"冲突对包含终端自身：{a}（冲突必须是两台不同终端）")
        if a not in id_to_pos or b not in id_to_pos:
            raise ProblemValidationError(f"冲突对 {pair!r} 引用了未登记的终端编号")
        pa, pb = id_to_pos[a], id_to_pos[b]
        if pa > pb:
            pa, pb = pb, pa
        conflict_mask[pa] |= 1 << pb
        conflict_mask[pb] |= 1 << pa
        position_pairs.append((pa, pb))

    cap = problem.max_packets
    if cap is None:
        cap = n
    elif not _is_real_int(cap) or cap < 1:
        raise ProblemValidationError("max_packets 必须是 >= 1 的整数或 None")

    if problem.tie_break not in ("assignment", "blocks"):
        raise ProblemValidationError(
            f"tie_break 只能是 'assignment' 或 'blocks'，收到 {problem.tie_break!r}"
        )

    return _Prepared(
        ids=ids,
        n=n,
        id_to_pos=id_to_pos,
        version_ids=version_ids,
        versions=versions,
        support_mask=tuple(support_mask),
        conflict_mask=tuple(conflict_mask),
        position_pairs=tuple(position_pairs),
        cap=cap,
        tie_break=problem.tie_break,
    )


# ---------------------------------------------------------------------------
# 子集（候选包）预计算
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _BlockTable:
    cost: tuple[int, ...]
    version_index: tuple[int, ...]
    independent: tuple[int, ...]
    common_versions: tuple[int, ...]


def build_block_table(prep: _Prepared) -> _BlockTable:
    """计算每个子集作为单个包的最小字节成本与所选版本。"""
    n = prep.n
    size = 1 << n
    cost = [_INF] * size
    chosen_version = [-1] * size
    independent = bytearray(size)
    independent[0] = 1
    all_versions = (1 << len(prep.version_ids)) - 1
    common = [0] * size
    common[0] = all_versions

    for mask in range(1, size):
        low = mask & -mask
        pos = low.bit_length() - 1
        rest = mask ^ low

        independent[mask] = (
            independent[rest] and (prep.conflict_mask[pos] & rest) == 0
        )
        common[mask] = common[rest] & prep.support_mask[pos]

        if not independent[mask] or common[mask] == 0:
            continue

        recipients = mask.bit_count()
        best_bytes = _INF
        best_version = -1
        version_bits = common[mask]
        while version_bits:
            bit = version_bits & -version_bits
            vi = bit.bit_length() - 1
            version_bits ^= bit
            spec = prep.versions[prep.version_ids[vi]]
            wire = spec.fitted_tier(recipients)
            if wire is not None and wire < best_bytes:
                best_bytes = wire
                best_version = vi

        if best_version >= 0:
            cost[mask] = best_bytes
            chosen_version[mask] = best_version

    return _BlockTable(
        cost=tuple(cost),
        version_index=tuple(chosen_version),
        independent=tuple(independent),
        common_versions=tuple(common),
    )


# ---------------------------------------------------------------------------
# 精确优化搜索
# ---------------------------------------------------------------------------

class _KeySolver:
    """记忆化规范剥离搜索，返回给定包数上限下的最优键方案。"""

    def __init__(self, prep: _Prepared, table: _BlockTable):
        self.prep = prep
        self.n = prep.n
        self.cost = table.cost
        self.mode = prep.tie_break

    def _position_tuple(self, mask: int) -> tuple[int, ...]:
        out: list[int] = []
        m = mask
        while m:
            low = m & -m
            out.append(low.bit_length() - 1)
            m ^= low
        return tuple(out)

    def _merge_assignment(
        self, mask: int, block: int, remainder_assignment: Sequence[int]
    ) -> tuple[int, ...]:
        """把首个规范块 ``block``（标签 0）与剩余子问题的分配序列合并。

        合并序列按 ``mask`` 内位置升序；``block`` 成员标签为 0，
        其余位置取 ``1 + remainder_assignment``（剩余规范块整体后移一位）。
        """
        out: list[int] = []
        remainder_index = 0
        m = mask
        while m:
            low = m & -m
            if block & low:
                out.append(0)
            else:
                out.append(remainder_assignment[remainder_index] + 1)
                remainder_index += 1
            m ^= low
        return tuple(out)

    def run(self, packet_limit: int) -> _KeyResult | None:
        n = self.n
        full = (1 << n) - 1
        root_budget = min(packet_limit, n)

        @lru_cache(maxsize=None)
        def solve(mask: int, budget: int) -> _KeyResult | None:
            if mask == 0:
                return _KeyResult(0, 0, (), ())
            if budget == 0:
                return None
            # 调用方保证 budget <= popcount(mask)
            anchor = mask & -mask
            rest = mask ^ anchor
            best: _KeyResult | None = None

            submask = rest
            while True:
                block = submask | anchor
                block_bytes = self.cost[block]
                if block_bytes < _INF:
                    remainder = mask ^ block
                    child_budget = budget - 1
                    remainder_count = remainder.bit_count()
                    if child_budget > remainder_count:
                        child_budget = remainder_count
                    sub_result = solve(remainder, child_budget)
                    if sub_result is not None:
                        total_bytes = block_bytes + sub_result.cost
                        packet_count = 1 + sub_result.count

                        if best is not None and (
                            total_bytes, packet_count
                        ) > (best.cost, best.count):
                            pass
                        else:
                            if self.mode == "assignment":
                                tie_key = self._merge_assignment(
                                    mask, block, sub_result.tie_key
                                )
                            else:
                                tie_key = (
                                    self._position_tuple(block),
                                ) + sub_result.tie_key
                            candidate = _KeyResult(
                                total_bytes,
                                packet_count,
                                tie_key,
                                (block,) + sub_result.blocks,
                            )
                            if best is None or (
                                candidate.cost,
                                candidate.count,
                                candidate.tie_key,
                            ) < (best.cost, best.count, best.tie_key):
                                best = candidate

                if submask == 0:
                    break
                submask = (submask - 1) & rest

            return best

        if n == 0:
            return _KeyResult(0, 0, (), ())
        return solve(full, root_budget)


# ---------------------------------------------------------------------------
# 结果构造
# ---------------------------------------------------------------------------

def _build_plan(prep: _Prepared, table: _BlockTable, result: _KeyResult) -> Plan:
    packets: list[Packet] = []
    assignment = [0] * prep.n

    for label, block_mask in enumerate(result.blocks):
        version_index = table.version_index[block_mask]
        if version_index < 0:  # 理论上不会发生：blocks 全部来自可行子集
            raise PlannerError(f"内部错误：可行块 {block_mask} 缺少版本选择")
        spec = prep.versions[prep.version_ids[version_index]]
        recipients = block_mask.bit_count()
        raw_length = spec.required_length(recipients)
        wire_bytes = spec.fitted_tier(recipients)
        if wire_bytes is None:  # 与预计算一致性防御
            raise PlannerError(
                f"内部错误：版本 {spec.id} 无法容纳 {recipients} 个接收者"
            )
        members = tuple(
            prep.ids[pos] for pos in range(prep.n) if block_mask & (1 << pos)
        )
        packets.append(
            Packet(
                version=spec.id,
                members=members,
                recipient_count=recipients,
                header_len=spec.header_len,
                slot_cost=spec.slot_cost,
                raw_length=raw_length,
                wire_bytes=wire_bytes,
                tier=wire_bytes,
            )
        )
        m = block_mask
        while m:
            low = m & -m
            assignment[low.bit_length() - 1] = label
            m ^= low

    return Plan(
        packets=tuple(packets),
        total_bytes=result.cost,
        packet_count=result.count,
        canonical_assignment=tuple(assignment),
        tie_break=prep.tie_break,
    )


# ---------------------------------------------------------------------------
# 诊断：最少包数 DP、最小不可安排组、互斥团
# ---------------------------------------------------------------------------

def _singleton_failure_reason(prep: _Prepared, table: _BlockTable, pos: int) -> dict[str, Any]:
    tid = prep.ids[pos]
    supported_bits = prep.support_mask[pos]
    if supported_bits == 0:
        return {"terminal": tid, "reason": "no_supported_version",
                "message": f"终端 {tid} 没有登记任何封装版本"}
    reasons: list[str] = []
    bits = supported_bits
    while bits:
        bit = bits & -bits
        vi = bit.bit_length() - 1
        bits ^= bit
        vid = prep.version_ids[vi]
        spec = prep.versions[vid]
        tier = spec.fitted_tier(1)
        if spec.max_slots < 1:
            reasons.append(f"版本 {vid} 最大槽数 {spec.max_slots}")
        elif tier is None:
            need = spec.required_length(1)
            reasons.append(
                f"版本 {vid} 单接收者需要 {need} 字节，超过最大档 {max(spec.tiers)}"
            )
    return {
        "terminal": tid,
        "reason": "no_tier_fits_singleton",
        "message": f"终端 {tid} 单独收包也无法被任何登记版本承载：" + "；".join(reasons),
    }


def _min_packet_choices(prep: _Prepared, table: _BlockTable):
    """记忆化最少包数 DP。

    返回 ``mp(mask)`` 与 ``choice[mask]``（该状态选定的规范首块）。
    所有终端单包可行是调用前提。
    """
    cost = table.cost
    choice: dict[int, int] = {}

    @lru_cache(maxsize=None)
    def mp(mask: int) -> int:
        if mask == 0:
            return 0
        anchor = mask & -mask
        rest = mask ^ anchor
        best_count = prep.n + 1
        best_block = 0
        submask = rest
        while True:
            block = submask | anchor
            if cost[block] < _INF:
                value = 1 + mp(mask ^ block)
                if value < best_count:
                    best_count = value
                    best_block = block
            if submask == 0:
                break
            submask = (submask - 1) & rest
        choice[mask] = best_block
        return best_count

    return mp, choice


def _bits_to_id_tuple(prep: _Prepared, mask: int) -> tuple[int, ...]:
    return tuple(prep.ids[p] for p in range(prep.n) if mask & (1 << p))


def _bits_to_pos_tuple(mask: int) -> tuple[int, ...]:
    out: list[int] = []
    m = mask
    while m:
        low = m & -m
        out.append(low.bit_length() - 1)
        m ^= low
    return tuple(out)


def _max_separation_clique(
    prep: _Prepared, table: _BlockTable
) -> tuple[tuple[int, ...], tuple[dict[str, Any], ...]]:
    """在“两两不能同包”图上找编号元组字典序最小的最大团。

    边定义：一对终端的两元子集作为一个包不可行
    （冲突，或无共同可用版本/档长）。
    """
    n = prep.n
    pair_infeasible = [0] * n  # adjacency bitmask of separated peers
    pair_reason: dict[tuple[int, int], str] = {}
    for p in range(n):
        for q in range(p + 1, n):
            pair_mask = (1 << p) | (1 << q)
            if table.cost[pair_mask] >= _INF:
                pair_infeasible[p] |= 1 << q
                pair_infeasible[q] |= 1 << p
                if prep.conflict_mask[p] & (1 << q):
                    reason = "conflict_pair"
                elif table.common_versions[pair_mask] == 0:
                    reason = "no_common_version"
                else:
                    reason = "version_capacity_or_tier"
                pair_reason[(p, q)] = reason

    size = 1 << n
    is_clique = bytearray(size)
    is_clique[0] = 1
    best_mask = 0
    best_key: tuple[int, tuple[int, ...]] | None = None
    for mask in range(1, size):
        low = mask & -mask
        anchor = low.bit_length() - 1
        rest = mask ^ low
        is_clique[mask] = (
            is_clique[rest] and (pair_infeasible[anchor] & rest) == rest
        )
        if is_clique[mask]:
            id_tuple = _bits_to_id_tuple(prep, mask)
            key = (-mask.bit_count(), id_tuple)  # 规模大者优先，同规模编号序小者优先
            if best_key is None or key < best_key:
                best_key = key
                best_mask = mask

    clique_ids = _bits_to_id_tuple(prep, best_mask) if best_mask else ()
    reasons: list[dict[str, Any]] = []
    positions = _bits_to_pos_tuple(best_mask)
    for i, p in enumerate(positions):
        for q in positions[i + 1 :]:
            reason = pair_reason.get((p, q), "unknown")
            reasons.append(
                {"a": prep.ids[p], "b": prep.ids[q], "reason": reason}
            )
    return clique_ids, tuple(reasons)


def analyze_diagnosis(
    prep: _Prepared, table: _BlockTable
) -> Diagnosis:
    """构造当前问题在 ``prep.cap`` 下的可行性诊断。"""
    n = prep.n
    full = (1 << n) - 1
    effective_cap = min(prep.cap, n)

    unreachable = tuple(
        prep.ids[p] for p in range(n) if table.cost[1 << p] >= _INF
    )
    if unreachable:
        details_reasons = [
            _singleton_failure_reason(prep, table, p)
            for p in range(n)
            if table.cost[1 << p] >= _INF
        ]
        message = (
            f"终端 {list(unreachable)} 中存在单独收包也不可行的设备，"
            "因此无论包数上限多大都无法完成广播；请核对其支持版本登记、"
            "固定头/槽位成本与密文总长档。"
        )
        return Diagnosis(
            code="no_singleton",
            feasible=False,
            message=message,
            packet_limit=prep.cap,
            obstruction_group=unreachable,
            unreachable_terminals=unreachable,
            details={"terminal_reasons": details_reasons},
        )

    mp, choice = _min_packet_choices(prep, table)
    minimum_packets = mp(full)

    if minimum_packets <= effective_cap:
        witness_positions = []
        m = full
        while m:
            block = choice[m]
            witness_positions.append(_bits_to_id_tuple(prep, block))
            m ^= block
        return Diagnosis(
            code="feasible",
            feasible=True,
            message=(
                f"全部 {n} 台终端单独均可收，最少需要 {minimum_packets} 个包，"
                f"未超过上限 {prep.cap}。"
            ),
            packet_limit=prep.cap,
            minimum_packets=minimum_packets,
            witness_partition=tuple(witness_positions),
        )

    # 找规模最小、同规模编号元组字典序最小的不可安排组 G（mp(G) > cap）。
    best_group_mask = 0
    best_group_key: tuple[int, tuple[int, ...]] | None = None
    for mask in range(1, size_of(n)):
        if mp(mask) > effective_cap:
            id_tuple = _bits_to_id_tuple(prep, mask)
            key = (mask.bit_count(), id_tuple)
            if best_group_key is None or key < best_group_key:
                best_group_key = key
                best_group_mask = mask

    group_ids = _bits_to_id_tuple(prep, best_group_mask)
    required = mp(best_group_mask)

    # 见证分组（最少包）。
    witness: list[tuple[int, ...]] = []
    m = best_group_mask
    while m:
        block = choice[m]
        witness.append(_bits_to_id_tuple(prep, block))
        m ^= block

    group_positions = set(_bits_to_pos_tuple(best_group_mask))
    conflict_within: list[tuple[int, int]] = []
    for pa, pb in prep.position_pairs:
        if pa in group_positions and pb in group_positions:
            conflict_within.append((prep.ids[pa], prep.ids[pb]))
    conflict_within_tuple = tuple(sorted(conflict_within))

    clique_ids, clique_reasons = _max_separation_clique(prep, table)
    clique_size = len(clique_ids)

    notes: list[str] = []
    if clique_size > effective_cap:
        clique_names = "、".join(str(x) for x in clique_ids)
        message = (
            f"包数上限为 {prep.cap}（实际生效 {effective_cap}），但终端组 "
            f"[{', '.join(str(x) for x in group_ids)}] 已经无法安排：该组至少需要 "
            f"{required} 个包。其中终端 {clique_names} 共 {clique_size} 台两两不能同包"
            "（存在直接冲突对，或没有共同可用且档长/槽数足够的版本），"
            f"它们必须各自占用一个包，仅这个互斥组就需要 {clique_size} 个包，"
            f"超过上限 {effective_cap}。"
        )
        notes.append("obstruction_is_pairwise_clique")
    else:
        witness_text = "；".join("{" + ", ".join(str(x) for x in part) + "}" for part in witness)
        message = (
            f"包数上限为 {prep.cap}（实际生效 {effective_cap}），但最小不可安排终端组 "
            f"[{', '.join(str(x) for x in group_ids)}]（{len(group_ids)} 台）无论如何分组"
            f"都至少需要 {required} 个包。其一个最少包见证分组为：{witness_text}。"
            "该限制由冲突对、版本支持交集以及最大槽数/密文档长容量共同造成；"
            "可放宽包数上限、解除部分冲突，或为相关终端登记更宽松的封装版本。"
        )
        notes.append("obstruction_is_capacity_or_combined")

    details: dict[str, Any] = {
        "effective_packet_limit": effective_cap,
        "obstruction_kind": notes[0] if notes else None,
        "minimal_obstruction": {
            "group": list(group_ids),
            "required_packets": required,
            "witness_partition": [list(p) for p in witness],
        },
        "pairwise_separation": [
            dict(r) for r in clique_reasons
        ],
    }

    return Diagnosis(
        code="packet_limit_exceeded",
        feasible=False,
        message=message,
        packet_limit=prep.cap,
        minimum_packets=minimum_packets,
        obstruction_group=group_ids,
        obstruction_required_packets=required,
        conflict_pairs_within=conflict_within_tuple,
        forced_separation_clique=clique_ids,
        forced_separation_reasons=clique_reasons,
        witness_partition=tuple(witness),
        unreachable_terminals=(),
        details=details,
    )


def size_of(n: int) -> int:
    return 1 << n


# ---------------------------------------------------------------------------
# 公开入口
# ---------------------------------------------------------------------------

def solve(problem: BroadcastProblem) -> PlanningResult:
    """精确求解。成功返回 ``ok=True`` 的 :class:`PlanningResult`；
    不可安排返回 ``ok=False`` 且带 :class:`Diagnosis`（不抛异常）。"""
    prep = prepare(problem)
    table = build_block_table(prep)

    if prep.n == 0:
        empty_plan = Plan(
            packets=(),
            total_bytes=0,
            packet_count=0,
            canonical_assignment=(),
            tie_break=prep.tie_break,
        )
        return PlanningResult(ok=True, plan=empty_plan, diagnosis=None)

    # 提前识别“单独都不可收”，给出更精确的诊断。
    unreachable = [
        prep.ids[p] for p in range(prep.n) if table.cost[1 << p] >= _INF
    ]
    if unreachable:
        return PlanningResult(
            ok=False,
            plan=None,
            diagnosis=analyze_diagnosis(prep, table),
        )

    solver = _KeySolver(prep, table)
    result = solver.run(prep.cap)
    if result is None:
        diagnosis = analyze_diagnosis(prep, table)
        return PlanningResult(ok=False, plan=None, diagnosis=diagnosis)

    plan = _build_plan(prep, table, result)

    # 一致性自检（成本求和必须等于键值；规范分配与块顺序一致）。
    assert plan.total_bytes == sum(p.wire_bytes for p in plan.packets)
    assert plan.packet_count == len(plan.packets)
    assert plan.packet_count == result.count

    return PlanningResult(ok=True, plan=plan, diagnosis=None)


def plan_broadcast(problem: BroadcastProblem) -> Plan:
    """精确求解并返回 :class:`Plan`；不可安排时抛 :class:`InfeasiblePlanError`。"""
    result = solve(problem)
    if result.ok and result.plan is not None:
        return result.plan
    assert result.diagnosis is not None
    raise InfeasiblePlanError(result.diagnosis)


def diagnose(problem: BroadcastProblem) -> Diagnosis:
    """返回当前问题在给定包数上限下的 :class:`Diagnosis`（可行时 code='feasible'）。"""
    prep = prepare(problem)
    table = build_block_table(prep)
    return analyze_diagnosis(prep, table)
