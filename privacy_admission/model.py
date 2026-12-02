"""隐私准入模块。

把分段匿名接驳行程建模为带换乘口精确人数约束的路径覆盖流。

网络（整数单商品流，一股 S-T 流即一位乘客的完整旅程）：

* 每个行程段 a 拆成登车侧 L(a) 与下车侧 R(a)，恒等弧
  ``L(a) -> R(a)`` 为 [1,1]，强制每段恰好承载一人；
* 旅程起点 ``S -> L(a)`` [1,1] 仅首段/中途进站段拥有；
  旅程终点 ``R(a) -> T`` [1,1] 仅末段/中途出站段拥有；
* 每个换乘口 g 拆成 G1(g)、G2(g)，中间单弧
  ``G1(g) -> G2(g)`` 为 [h,h]（h=该口确切人数）；
* 步行时间窗内的可行换乘给出两条弧：
  ``R(a) -> G1(g)``（按 (a,g) 共享，容量 [0,1]）与
  ``G2(g) -> L(b)``（按 (g,b) 共享，容量 [0,1]）。

一股旅程流沿 ``S -> L(a) -> R(a) -> G1(g) -> G2(g) -> L(b) ->
R(b) -> ... -> T`` 行进。节点守恒保证：

* R(a) 的 1 股恒等流要么去 T（旅程结束），要么去某个 G1（接出一次）；
* L(b) 的 1 股恒等流要么来自 S（旅程开始），要么来自某个 G2（接入一次）；
* G1->G2 的 [h,h] 单弧迫使恰好 h 股配对流经该口。

口内“哪个换出段配哪个换入段”由二部图（时间窗可行边）完美匹配确定；
旧批次配对通过对应换乘弧下界 1 强制保留。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .flow import (
    LowerBoundResult,
    arc_flow,
    kosaraju_scc,
    lower_bound_feasible_flow,
)

FIRST = "first"
LAST = "last"
MIDDLE = "middle"
MID_ENTRY = "mid_entry"
MID_EXIT = "mid_exit"

_START_ROLES = frozenset({FIRST, MID_ENTRY})
_END_ROLES = frozenset({LAST, MID_EXIT})
_ALL_ROLES = frozenset(
    {FIRST, LAST, MIDDLE, MID_ENTRY, MID_EXIT}
)

DEFAULT_PATH_CAP = 2000


class ValidationError(ValueError):
    """输入草稿不满足建模前提。"""


@dataclass(frozen=True)
class Leg:
    leg_id: str
    role: str
    board_station: Optional[str] = None
    board_time: Optional[float] = None
    alight_station: Optional[str] = None
    alight_time: Optional[float] = None


@dataclass(frozen=True)
class Gate:
    gate_id: str
    station: str
    min_walk: float
    max_walk: float
    headcount: int


@dataclass(frozen=True)
class KnownPairing:
    outgoing_leg: str
    gate_id: str
    incoming_leg: str


@dataclass
class AdmissionProblem:
    legs: Sequence[Leg]
    gates: Sequence[Gate]
    known_pairings: Sequence[KnownPairing] = ()
    anonymity_threshold: int = 1
    path_cap: int = DEFAULT_PATH_CAP


@dataclass(frozen=True)
class Pairing:
    outgoing_leg: str
    gate_id: str
    incoming_leg: str


@dataclass
class Explanation:
    pairings: List[Pairing]
    journeys: List[List[str]]


@dataclass
class CandidateWitness:
    first_leg: str
    last_leg: str
    explanation: Explanation


@dataclass
class FirstLegReport:
    first_leg: str
    candidates: Dict[str, CandidateWitness]
    truncated: bool = False

    @property
    def anonymity_set_size(self) -> int:
        return len(self.candidates)


@dataclass
class AdmissionReport:
    feasible: bool
    releasable: bool
    anonymity_threshold: int
    min_anonymity: Optional[int]
    reports: List[FirstLegReport]
    base_explanation: Optional[Explanation]
    truncation_happened: bool


Triple = Tuple[str, str, str]
Key = Tuple[str, str]


def _leg_map(legs: Sequence[Leg]) -> Dict[str, Leg]:
    return {leg.leg_id: leg for leg in legs}


def transfer_is_feasible(a: Leg, b: Leg, g: Gate) -> bool:
    """a 在换乘口 g 下车后步行接上 b 是否在时间窗内且同站。"""
    if a.role == MID_EXIT or b.role == MID_ENTRY:
        return False
    if (a.alight_station != g.station
            or b.board_station != g.station):
        return False
    if a.alight_time is None or b.board_time is None:
        return False
    gap = b.board_time - a.alight_time
    return g.min_walk <= gap <= g.max_walk


def _validate(problem: AdmissionProblem) -> None:
    legs = problem.legs
    gates = problem.gates

    ids: Set[str] = set()
    for leg in legs:
        if leg.leg_id in ids:
            raise ValidationError(f"行程段 id 重复：{leg.leg_id}")
        ids.add(leg.leg_id)
        if leg.role not in _ALL_ROLES:
            raise ValidationError(f"未知角色 {leg.role!r}：{leg.leg_id}")
        if leg.role in _START_ROLES or leg.role == MIDDLE:
            if leg.board_station is None or leg.board_time is None:
                raise ValidationError(
                    f"{leg.leg_id} 缺少登车站点/时间")
        if leg.role in _END_ROLES or leg.role == MIDDLE:
            if leg.alight_station is None or leg.alight_time is None:
                raise ValidationError(
                    f"{leg.leg_id} 缺少下车站点/时间")
        if leg.role == MIDDLE and leg.alight_time <= leg.board_time:
            raise ValidationError(
                f"中段 {leg.leg_id} 下车时间必须晚于登车时间")

    gids: Set[str] = set()
    for g in gates:
        if g.gate_id in gids:
            raise ValidationError(f"换乘口 id 重复：{g.gate_id}")
        gids.add(g.gate_id)
        if g.min_walk < 0 or g.max_walk < g.min_walk:
            raise ValidationError(f"换乘口 {g.gate_id} 步行时间窗非法")
        if g.headcount < 0:
            raise ValidationError(f"换乘口 {g.gate_id} 人数为负")

    if problem.anonymity_threshold < 1:
        raise ValidationError("匿名人数下限必须 >= 1")
    if problem.path_cap < 1:
        raise ValidationError("path_cap 必须 >= 1")

    seen_out: Set[str] = set()
    seen_in: Set[str] = set()
    leg_by_id = _leg_map(legs)
    gate_by_id = {g.gate_id: g for g in gates}
    for kp in problem.known_pairings:
        if kp.outgoing_leg not in ids or kp.incoming_leg not in ids:
            raise ValidationError(f"旧批次配对引用了未知行程段：{kp}")
        if kp.gate_id not in gids:
            raise ValidationError(f"旧批次配对引用了未知换乘口：{kp}")
        a = leg_by_id[kp.outgoing_leg]
        b = leg_by_id[kp.incoming_leg]
        if a.role == MID_EXIT:
            raise ValidationError(f"中途出站段 {a.leg_id} 不可能再接后续")
        if b.role == MID_ENTRY:
            raise ValidationError(f"中途进站段 {b.leg_id} 不可能有前驱")
        if kp.outgoing_leg in seen_out:
            raise ValidationError(
                f"旧批次中 {kp.outgoing_leg} 被配对超过一次")
        if kp.incoming_leg in seen_in:
            raise ValidationError(
                f"旧批次中 {kp.incoming_leg} 被接入超过一次")
        seen_out.add(kp.outgoing_leg)
        seen_in.add(kp.incoming_leg)
        if not transfer_is_feasible(a, b, gate_by_id[kp.gate_id]):
            raise ValidationError(
                f"旧批次配对 {kp} 不满足站点/步行时间窗约束")


@dataclass
class _Network:
    n: int
    node: Dict[str, int]
    arcs: List[Tuple[int, int, int, int, Key]]
    lowers: List[int]
    arc_index: Dict[Key, int]
    feasible_transfers: List[Triple]
    # (a,g) -> R(a)->G1 弧；(g,b) -> G2->L(b) 弧
    out_arc: Dict[Tuple[str, str], int]
    in_arc: Dict[Tuple[str, str], int]
    s: int
    t: int
    impossible: bool = False


def _impossible_network() -> _Network:
    return _Network(
        n=0, node={}, arcs=[], lowers=[], arc_index={},
        feasible_transfers=[], out_arc={}, in_arc={},
        s=0, t=0, impossible=True)


def _build_network(
    problem: AdmissionProblem,
    forced_extra: Optional[Set[Triple]] = None,
) -> _Network:
    legs = list(problem.legs)
    gates = list(problem.gates)
    forced_pairs: Set[Triple] = set(forced_extra or set())
    for kp in problem.known_pairings:
        forced_pairs.add((kp.outgoing_leg, kp.gate_id, kp.incoming_leg))

    leg_by_id = _leg_map(legs)
    gate_by_id = {g.gate_id: g for g in gates}
    for a, gid, b in forced_pairs:
        if (a not in leg_by_id or b not in leg_by_id
                or gid not in gate_by_id):
            return _impossible_network()
        if not transfer_is_feasible(
                leg_by_id[a], leg_by_id[b], gate_by_id[gid]):
            return _impossible_network()

    forced_out: Dict[Tuple[str, str], str] = {}
    forced_in: Dict[Tuple[str, str], str] = {}
    for a, gid, b in forced_pairs:
        ko, ki = (a, gid), (gid, b)
        if ko in forced_out and forced_out[ko] != b:
            return _impossible_network()
        if ki in forced_in and forced_in[ki] != a:
            return _impossible_network()
        forced_out[ko] = b
        forced_in[ki] = a
    head_of = {g.gate_id: g.headcount for g in gates}
    out_by_gate: Dict[str, int] = {}
    in_by_gate: Dict[str, int] = {}
    for (_, gid) in forced_out:
        out_by_gate[gid] = out_by_gate.get(gid, 0) + 1
    for (gid, _) in forced_in:
        in_by_gate[gid] = in_by_gate.get(gid, 0) + 1
    if any(out_by_gate.get(gid, 0) > h for gid, h in head_of.items()):
        return _impossible_network()
    if any(in_by_gate.get(gid, 0) > h for gid, h in head_of.items()):
        return _impossible_network()

    node: Dict[str, int] = {}
    nxt = 0
    for leg in legs:
        node[f"L:{leg.leg_id}"] = nxt
        nxt += 1
        node[f"R:{leg.leg_id}"] = nxt
        nxt += 1
    for g in gates:
        node[f"G1:{g.gate_id}"] = nxt
        nxt += 1
        node[f"G2:{g.gate_id}"] = nxt
        nxt += 1

    arcs: List[Tuple[int, int, int, int, Key]] = []
    lowers: List[int] = []
    arc_index: Dict[Key, int] = {}

    def add(u: int, v: int, low: int, high: int, key: Key) -> int:
        if key in arc_index:
            raise AssertionError(f"重复弧键：{key}")
        idx = len(arcs)
        arcs.append((u, v, low, high, key))
        lowers.append(low)
        arc_index[key] = idx
        return idx

    s = nxt
    t = nxt + 1

    for leg in legs:
        add(node[f"L:{leg.leg_id}"], node[f"R:{leg.leg_id}"],
            1, 1, ("ident", leg.leg_id))
        if leg.role in _START_ROLES:
            add(s, node[f"L:{leg.leg_id}"], 1, 1,
                ("start", leg.leg_id))
        if leg.role in _END_ROLES:
            add(node[f"R:{leg.leg_id}"], t, 1, 1,
                ("end", leg.leg_id))

    for g in gates:
        add(node[f"G1:{g.gate_id}"], node[f"G2:{g.gate_id}"],
            g.headcount, g.headcount, ("gate", g.gate_id))

    feasible_transfers: List[Triple] = []
    out_arc: Dict[Tuple[str, str], int] = {}
    in_arc: Dict[Tuple[str, str], int] = {}

    for g in gates:
        for a in legs:
            if a.role == MID_EXIT:
                continue
            for b in legs:
                if b.role == MID_ENTRY:
                    continue
                if not transfer_is_feasible(a, b, g):
                    continue
                triple = (a.leg_id, g.gate_id, b.leg_id)
                feasible_transfers.append(triple)

                so_key = ("R->G1", f"{a.leg_id}|{g.gate_id}")
                if so_key not in arc_index:
                    low_out = 1 if (a.leg_id, g.gate_id) in forced_out \
                        else 0
                    out_arc[(a.leg_id, g.gate_id)] = add(
                        node[f"R:{a.leg_id}"],
                        node[f"G1:{g.gate_id}"],
                        low_out, 1, so_key)

                si_key = ("G2->L", f"{g.gate_id}|{b.leg_id}")
                if si_key not in arc_index:
                    low_in = 1 if (g.gate_id, b.leg_id) in forced_in \
                        else 0
                    in_arc[(g.gate_id, b.leg_id)] = add(
                        node[f"G2:{g.gate_id}"],
                        node[f"L:{b.leg_id}"],
                        low_in, 1, si_key)

    return _Network(
        n=t + 1, node=node, arcs=arcs, lowers=lowers,
        arc_index=arc_index, feasible_transfers=feasible_transfers,
        out_arc=out_arc, in_arc=in_arc, s=s, t=t)


def _gate_matchings(
    problem: AdmissionProblem,
    net: _Network,
    result: LowerBoundResult,
    forced_pairs: Optional[Set[Triple]] = None,
) -> Optional[Dict[str, Dict[str, str]]]:
    """检查每个口满流的换出/换入段之间存在满足时间窗的完美匹配。

    ``forced_pairs`` 中的配对作为预置固定边，必须出现在匹配里。
    流网络只在段度与口人数层面守恒，理论上可能把“D 进 G1、G2 出到 C”
    这类不可行交叉拼成可行流；二部图完美匹配是把流落实为具体配对的
    必要且充分条件，任一口失败则该流不构成完整解释。
    """
    forced_pairs = forced_pairs or set()
    gate_by_id = {g.gate_id: g for g in problem.gates}
    leg_by_id = _leg_map(problem.legs)

    gate_outs: Dict[str, List[str]] = {}
    gate_ins: Dict[str, List[str]] = {}
    for (a, gid), idx in net.out_arc.items():
        if arc_flow(result, idx, net.lowers[idx]) == 1:
            gate_outs.setdefault(gid, []).append(a)
    for (gid, b), idx in net.in_arc.items():
        if arc_flow(result, idx, net.lowers[idx]) == 1:
            gate_ins.setdefault(gid, []).append(b)

    all_matches: Dict[str, Dict[str, str]] = {}
    for g in problem.gates:
        outs = sorted(gate_outs.get(g.gate_id, []))
        ins = sorted(gate_ins.get(g.gate_id, []))
        if len(outs) != g.headcount or len(ins) != g.headcount:
            return None

        forced_here = {
            (a, b) for a, gid, b in forced_pairs
            if gid == g.gate_id
        }
        # 强制边必须可行，且其端点确实在满流集合中
        for a, b in forced_here:
            if a not in outs or b not in ins:
                return None
            if not transfer_is_feasible(
                    leg_by_id[a], leg_by_id[b], g):
                return None

        free_outs = [a for a in outs
                     if a not in {x[0] for x in forced_here}]
        free_ins = [b for b in ins
                    if b not in {x[1] for x in forced_here}]

        def feasible_edge(a: str, b: str, _g=g) -> bool:
            return transfer_is_feasible(
                leg_by_id[a], leg_by_id[b], gate_by_id[_g.gate_id])

        matching = _bipartite_match(free_outs, free_ins, feasible_edge)
        if matching is None:
            return None
        matching.update(dict(forced_here))
        all_matches[g.gate_id] = matching
    return all_matches


def _solve(
    problem: AdmissionProblem,
    forced_extra: Optional[Set[Triple]] = None,
) -> Tuple[Optional[LowerBoundResult], _Network]:
    net = _build_network(problem, forced_extra)
    if net.impossible:
        return None, net
    forced_pairs: Set[Triple] = set(forced_extra or set())
    for kp in problem.known_pairings:
        forced_pairs.add((kp.outgoing_leg, kp.gate_id, kp.incoming_leg))

    result = lower_bound_feasible_flow(
        net.n, net.arcs, net.s, net.t)
    if not result.feasible:
        return None, net
    for key in list(net.arc_index):
        if key[0] in ("ident", "start", "end", "gate"):
            idx = net.arc_index[key]
            if arc_flow(result, idx, net.lowers[idx]) != \
                    net.lowers[idx]:
                return None, net
    # 跨配拼接/违反强制配对的流无法落实为时间窗内的全员配对，判不可行
    if _gate_matchings(problem, net, result, forced_pairs) is None:
        return None, net
    return result, net


def _bipartite_match(
    left: List[str],
    right: List[str],
    feasible_edge,
) -> Optional[Dict[str, str]]:
    """二部图完美匹配（Kuhn 增广路）；失败返回 None，返回 left->right。"""
    match_r: Dict[str, str] = {}

    def augment(u: str, seen: Set[str]) -> bool:
        for v in right:
            if v in seen or not feasible_edge(u, v):
                continue
            seen.add(v)
            if v not in match_r or augment(match_r[v], seen):
                match_r[v] = u
                return True
        return False

    for u in left:
        if not augment(u, set()):
            return None
    result = {u_l: v_r for v_r, u_l in match_r.items()}
    if len(match_r) != len(right) \
            or set(result) != set(left) \
            or set(result.values()) != set(right):
        return None
    return result


def _extract_explanation(
    problem: AdmissionProblem,
    net: _Network,
    result: LowerBoundResult,
    forced_extra: Optional[Set[Triple]] = None,
) -> Explanation:
    forced_pairs: Set[Triple] = set(forced_extra or set())
    for kp in problem.known_pairings:
        forced_pairs.add((kp.outgoing_leg, kp.gate_id, kp.incoming_leg))

    # 复用求解阶段的口内完美匹配（含强制边），保证配对落在时间窗内
    matchings = _gate_matchings(problem, net, result, forced_pairs)
    if matchings is None:
        raise AssertionError("该流无法解释为满足时间窗的全员配对")

    pairings: List[Pairing] = []
    for gid, matching in matchings.items():
        for a, b in sorted(matching.items()):
            pairings.append(Pairing(a, gid, b))

    journeys = _build_journeys(problem, pairings)
    return Explanation(
        pairings=sorted(pairings,
                        key=lambda p: (p.gate_id, p.outgoing_leg,
                                       p.incoming_leg)),
        journeys=journeys)


def _build_journeys(
    problem: AdmissionProblem,
    pairings: List[Pairing],
) -> List[List[str]]:
    succ: Dict[str, str] = {
        p.outgoing_leg: p.incoming_leg for p in pairings}
    starts = sorted(leg.leg_id for leg in problem.legs
                    if leg.role in _START_ROLES)
    journeys: List[List[str]] = []
    for start in starts:
        chain = [start]
        cur = start
        while cur in succ:
            cur = succ[cur]
            chain.append(cur)
        journeys.append(chain)
    return journeys


def _residual_components(
    net: _Network,
    result: LowerBoundResult,
) -> List[int]:
    return kosaraju_scc(result.dinic.residual_adjacency())


def _arc_is_possible(
    net: _Network,
    result: LowerBoundResult,
    comp: List[int],
    key: Key,
) -> bool:
    idx = net.arc_index[key]
    u, idx_in_u = result.edge_refs[idx]
    e = result.dinic.graph[u][idx_in_u]
    if arc_flow(result, idx, net.lowers[idx]) > 0:
        return True
    return e.cap > 0 and comp[u] == comp[e.to]


def _possible_transfers(
    net: _Network,
    result: LowerBoundResult,
) -> Set[Triple]:
    comp = _residual_components(net, result)
    possible: Set[Triple] = set()
    for a, gid, b in net.feasible_transfers:
        if not _arc_is_possible(
                net, result, comp, ("R->G1", f"{a}|{gid}")):
            continue
        if not _arc_is_possible(
                net, result, comp, ("G2->L", f"{gid}|{b}")):
            continue
        possible.add((a, gid, b))
    return possible


def _enumerate_paths(
    problem: AdmissionProblem,
    possible: Set[Triple],
    start: str,
    cap: int,
) -> Tuple[Dict[str, List[List[Triple]]], bool]:
    out_map: Dict[str, List[Triple]] = {}
    for (a, gid, b) in possible:
        out_map.setdefault(a, []).append((a, gid, b))
    for triples in out_map.values():
        triples.sort(key=lambda x: (x[1], x[2]))

    by_end: Dict[str, List[List[Triple]]] = {}
    truncated = False
    total = 0

    def dfs(cur: str, path: List[Triple], on_path: Set[str]) -> None:
        nonlocal total, truncated
        role = _leg_map(problem.legs)[cur].role
        if role in _END_ROLES:
            by_end.setdefault(cur, []).append(list(path))
            total += 1
            if total >= cap:
                truncated = True
                return
        for triple in out_map.get(cur, ()):
            nxt = triple[2]
            if nxt in on_path:
                continue
            on_path.add(nxt)
            path.append(triple)
            dfs(nxt, path, on_path)
            path.pop()
            on_path.discard(nxt)
            if truncated:
                return

    dfs(start, [], {start})
    return by_end, truncated


def _analyze_first_leg(
    problem: AdmissionProblem,
    first_leg: str,
) -> FirstLegReport:
    base_result, base_net = _solve(problem)
    if base_result is None:
        return FirstLegReport(first_leg=first_leg,
                              candidates={}, truncated=False)

    possible = _possible_transfers(base_net, base_result)
    by_end, truncated = _enumerate_paths(
        problem, possible, first_leg, problem.path_cap)

    known_pairs: Set[Triple] = {
        (kp.outgoing_leg, kp.gate_id, kp.incoming_leg)
        for kp in problem.known_pairings
    }
    known_out = {(a, gid): b for a, gid, b in known_pairs}
    known_in = {(gid, b): a for a, gid, b in known_pairs}

    candidates: Dict[str, CandidateWitness] = {}
    for end_leg, paths in sorted(by_end.items()):
        witness: Optional[Explanation] = None
        for path in paths:
            conflict = False
            for a, gid, b in path:
                if (a, gid) in known_out and known_out[(a, gid)] != b:
                    conflict = True
                    break
                if (gid, b) in known_in and known_in[(gid, b)] != a:
                    conflict = True
                    break
            if conflict:
                continue
            forced = set(path) | known_pairs
            res, net2 = _solve(problem, forced)
            if res is not None:
                witness = _extract_explanation(
                    problem, net2, res, forced_extra=forced)
                break
        if witness is not None:
            candidates[end_leg] = CandidateWitness(
                first_leg=first_leg, last_leg=end_leg,
                explanation=witness)
    return FirstLegReport(
        first_leg=first_leg, candidates=candidates,
        truncated=truncated)


def evaluate_admission(problem: AdmissionProblem) -> AdmissionReport:
    _validate(problem)
    base_result, base_net = _solve(problem)
    if base_result is None:
        return AdmissionReport(
            feasible=False, releasable=False,
            anonymity_threshold=problem.anonymity_threshold,
            min_anonymity=None, reports=[],
            base_explanation=None, truncation_happened=False)

    base_forced = {
        (kp.outgoing_leg, kp.gate_id, kp.incoming_leg)
        for kp in problem.known_pairings
    }
    base_explanation = _extract_explanation(
        problem, base_net, base_result, forced_extra=base_forced)

    reports: List[FirstLegReport] = []
    truncation_happened = False
    for leg in problem.legs:
        if leg.role != FIRST:
            continue
        report = _analyze_first_leg(problem, leg.leg_id)
        reports.append(report)
        truncation_happened = truncation_happened or report.truncated

    sizes = [r.anonymity_set_size for r in reports]
    min_anon = min(sizes) if sizes else 0
    releasable = (
        not truncation_happened
        and min_anon >= problem.anonymity_threshold
    )
    return AdmissionReport(
        feasible=True, releasable=releasable,
        anonymity_threshold=problem.anonymity_threshold,
        min_anonymity=min_anon, reports=reports,
        base_explanation=base_explanation,
        truncation_happened=truncation_happened)


def find_connected_last_legs(
    problem: AdmissionProblem,
    first_leg_id: str,
) -> FirstLegReport:
    _validate(problem)
    leg_ids = {leg.leg_id for leg in problem.legs}
    if first_leg_id not in leg_ids:
        raise ValidationError(f"未知首段：{first_leg_id}")
    target = next(leg for leg in problem.legs
                  if leg.leg_id == first_leg_id)
    if target.role != FIRST:
        raise ValidationError(f"{first_leg_id} 不是首段")
    return _analyze_first_leg(problem, first_leg_id)
