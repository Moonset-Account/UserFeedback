"""独立解释校验器。

不依赖求解器内部表示，仅依据问题输入和一份配对列表，逐条核对题面约束：

1. 每个换乘口人数与给定确切人数完全一致；
2. 每个确实换乘的行程段（非中途出站）恰有一次接出，
   每个被接入的行程段（非中途进站）恰有一次接入；
3. 每条配对都满足同站与步行时间窗；
4. 旧批次已公开配对全部保留；
5. 旅程链从首段/中途进站开始，到末段/中途出站结束且互不交叠，
   所有行程段恰好被覆盖一次。
"""

from __future__ import annotations

from collections import Counter
from typing import List, Sequence

from .model import (
    FIRST,
    LAST,
    MIDDLE,
    MID_ENTRY,
    MID_EXIT,
    AdmissionProblem,
    Explanation,
    Pairing,
    transfer_is_feasible,
)


def verify_explanation(problem: AdmissionProblem,
                       explanation: Explanation) -> List[str]:
    """返回问题描述列表；空列表代表解释完全合法。"""
    problems: List[str] = []
    leg_by_id = {leg.leg_id: leg for leg in problem.legs}
    gate_by_id = {g.gate_id: g for g in problem.gates}
    pairings: Sequence[Pairing] = explanation.pairings

    out_counter: Counter = Counter()
    in_counter: Counter = Counter()
    gate_counter: Counter = Counter()

    for p in pairings:
        if p.outgoing_leg not in leg_by_id:
            problems.append(f"配对引用未知行程段：{p}")
            continue
        if p.incoming_leg not in leg_by_id:
            problems.append(f"配对引用未知行程段：{p}")
            continue
        if p.gate_id not in gate_by_id:
            problems.append(f"配对引用未知换乘口：{p}")
            continue
        a = leg_by_id[p.outgoing_leg]
        b = leg_by_id[p.incoming_leg]
        g = gate_by_id[p.gate_id]
        if not transfer_is_feasible(a, b, g):
            problems.append(f"配对违反站点/步行时间窗：{p}")
        out_counter[p.outgoing_leg] += 1
        in_counter[p.incoming_leg] += 1
        gate_counter[p.gate_id] += 1

    # 1) 口人数
    for g in problem.gates:
        if gate_counter[g.gate_id] != g.headcount:
            problems.append(
                f"换乘口 {g.gate_id} 人数 "
                f"{gate_counter[g.gate_id]} != 确切人数 {g.headcount}")

    # 2) 度约束：中段前后各接一次；首段/中途进站只接出；末段/中途出站只接入
    for leg in problem.legs:
        if leg.role == MIDDLE:
            if out_counter[leg.leg_id] != 1:
                problems.append(
                    f"中段 {leg.leg_id} 接出次数 "
                    f"{out_counter[leg.leg_id]} != 1")
            if in_counter[leg.leg_id] != 1:
                problems.append(
                    f"中段 {leg.leg_id} 接入次数 "
                    f"{in_counter[leg.leg_id]} != 1")
        elif leg.role in (FIRST, MID_ENTRY):
            if out_counter[leg.leg_id] != 1:
                problems.append(
                    f"{leg.leg_id} 接出次数 "
                    f"{out_counter[leg.leg_id]} != 1")
            if in_counter[leg.leg_id] != 0:
                problems.append(
                    f"{leg.leg_id} 不应有前驱，实际接入 "
                    f"{in_counter[leg.leg_id]} 次")
        elif leg.role in (LAST, MID_EXIT):
            if in_counter[leg.leg_id] != 1:
                problems.append(
                    f"{leg.leg_id} 接入次数 "
                    f"{in_counter[leg.leg_id]} != 1")
            if out_counter[leg.leg_id] != 0:
                problems.append(
                    f"{leg.leg_id} 不应有后继，实际接出 "
                    f"{out_counter[leg.leg_id]} 次")

    # 3) 旧批次保留
    for kp in problem.known_pairings:
        if Pairing(kp.outgoing_leg, kp.gate_id, kp.incoming_leg) \
                not in pairings:
            problems.append(f"旧批次配对未保留：{kp}")

    # 4) 旅程链覆盖
    succ = {}
    for p in pairings:
        succ[p.outgoing_leg] = p.incoming_leg
    covered = []
    seen = set()
    starts = [leg.leg_id for leg in problem.legs
              if leg.role in (FIRST, MID_ENTRY)]
    for start in starts:
        chain = [start]
        cur = start
        while cur in succ:
            cur = succ[cur]
            if cur in seen:
                problems.append("旅程链出现环/重复覆盖")
                break
            chain.append(cur)
        end_role = leg_by_id[chain[-1]].role
        if end_role not in (LAST, MID_EXIT):
            problems.append(
                f"旅程链 {chain} 未在末段/中途出站处结束")
        for x in chain:
            if x in seen:
                problems.append(f"行程段 {x} 被多条链覆盖")
            seen.add(x)
            covered.append(x)
    if sorted(seen) != sorted(leg_by_id):
        problems.append("旅程链未覆盖全部行程段")

    if sorted([list(c) for c in explanation.journeys]) != \
            sorted([list(c) for c in _rebuild(problem, pairings)]):
        problems.append("journeys 与 pairings 推导出的链不一致")

    return problems


def _rebuild(problem: AdmissionProblem, pairings: Sequence[Pairing]):
    succ = {p.outgoing_leg: p.incoming_leg for p in pairings}
    chains = []
    for leg in problem.legs:
        if leg.role not in (FIRST, MID_ENTRY):
            continue
        chain = [leg.leg_id]
        cur = leg.leg_id
        while cur in succ:
            cur = succ[cur]
            chain.append(cur)
        chains.append(chain)
    return sorted(chains)


def assert_valid(problem: AdmissionProblem,
                 explanation: Explanation) -> None:
    """校验失败时抛 AssertionError，测试辅助。"""
    problems = verify_explanation(problem, explanation)
    if problems:
        raise AssertionError("解释不合法：\n  - " +
                             "\n  - ".join(problems))
