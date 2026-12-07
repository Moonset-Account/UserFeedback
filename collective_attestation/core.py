"""集体签认模块（collective attestation）。

成员可按议题（topic）把部分签字权委托给其他成员，委托权重为有理数。
结算时刻 ``at`` 的有效委托与签字决定份额流向：

* 直接签字者吸收抵达自己的全部份额（赞成 / 反对），其自身的委托出边失效；
* 弃权者（未签字成员）未委托出去的余量吸收为弃权；
* 其余份额按委托比例继续转交；
* 委托环存在出口时份额最终可流出环；封闭环（无出口、环内无签字点、
  无弃权泄漏）记作未决（undecided）。

同一个起始成员的权重在一次结算中只结算一次：先求每个成员的一单位权重
在有效委托图上的最终分布，再乘以成员权重求和，因此不存在重复计数。

所有运算基于 :class:`fractions.Fraction`，返回精确有理份额。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Iterable, Mapping, Optional, Sequence

__all__ = [
    "YES",
    "NO",
    "ABSTAIN",
    "UNDECIDED",
    "Delegation",
    "Ballot",
    "Settlement",
    "Credential",
    "CollectiveAttestation",
]

YES = "yes"
NO = "no"
ABSTAIN = "abstain"
UNDECIDED = "undecided"

_DECISIONS = (YES, NO)
_CHANNELS = (YES, NO, ABSTAIN, UNDECIDED)


def _frac(value: Any, name: str) -> Fraction:
    """把入参转为 :class:`Fraction`，失败时抛出带字段名的 ``ValueError``。"""
    if isinstance(value, Fraction):
        return value
    try:
        return Fraction(value)
    except (TypeError, ValueError, ArithmeticError) as exc:
        raise ValueError(f"{name} 必须是有理数，收到 {value!r}") from exc


@dataclass(frozen=True)
class Delegation:
    """一条按议题的委托：``delegator`` 把 ``weight`` 份额委托给 ``delegatee``。

    时间窗口为半开区间 ``[effective_from, effective_until)``，边界为 ``None``
    表示该侧无界。``weight`` 必须满足 ``0 < weight <= 1``。
    """

    topic: str
    delegator: str
    delegatee: str
    weight: Fraction
    effective_from: Any = None
    effective_until: Any = None

    def __post_init__(self) -> None:
        if not isinstance(self.topic, str) or not self.topic:
            raise ValueError("topic 必须是非空字符串")
        if not isinstance(self.delegator, str) or not self.delegator:
            raise ValueError("delegator 必须是非空字符串")
        if not isinstance(self.delegatee, str) or not self.delegatee:
            raise ValueError("delegatee 必须是非空字符串")
        if self.delegator == self.delegatee:
            # 自委托是合法图结构（自环），在结算阶段按普通边处理。
            pass
        w = _frac(self.weight, "委托权重")
        if w <= 0 or w > 1:
            raise ValueError(f"委托权重必须满足 0 < weight <= 1，收到 {w}")
        object.__setattr__(self, "weight", w)
        if (
            self.effective_from is not None
            and self.effective_until is not None
            and not self.effective_from < self.effective_until
        ):
            raise ValueError("effective_from 必须严格小于 effective_until")

    def effective_at(self, at: Any) -> bool:
        """该委托在时刻 ``at`` 是否有效（半开窗口）。"""
        if self.effective_from is not None and at < self.effective_from:
            return False
        if self.effective_until is not None and not at < self.effective_until:
            return False
        return True


@dataclass(frozen=True)
class Ballot:
    """成员对某议题的直接签字（赞成或反对）。"""

    topic: str
    member: str
    decision: str
    cast_at: Any

    def __post_init__(self) -> None:
        if not isinstance(self.topic, str) or not self.topic:
            raise ValueError("topic 必须是非空字符串")
        if not isinstance(self.member, str) or not self.member:
            raise ValueError("member 必须是非空字符串")
        if self.decision not in _DECISIONS:
            raise ValueError(f"decision 必须是 {_DECISIONS} 之一，收到 {self.decision!r}")
        if self.cast_at is None:
            raise ValueError("cast_at 不能为空")


@dataclass(frozen=True)
class Settlement:
    """一次结算的精确结果，四个渠道份额均为 :class:`Fraction`。"""

    topic: str
    at: Any
    total_weight: Fraction
    yes: Fraction
    no: Fraction
    abstain: Fraction
    undecided: Fraction

    @property
    def channels(self) -> Mapping[str, Fraction]:
        return {
            YES: self.yes,
            NO: self.no,
            ABSTAIN: self.abstain,
            UNDECIDED: self.undecided,
        }

    @property
    def decided_weight(self) -> Fraction:
        """已决定份额（赞成 + 反对 + 弃权）。"""
        return self.yes + self.no + self.abstain

    def _share(self, value: Fraction) -> Fraction:
        if self.total_weight == 0:
            return Fraction(0)
        return value / self.total_weight

    @property
    def yes_share(self) -> Fraction:
        return self._share(self.yes)

    @property
    def no_share(self) -> Fraction:
        return self._share(self.no)

    @property
    def abstain_share(self) -> Fraction:
        return self._share(self.abstain)

    @property
    def undecided_share(self) -> Fraction:
        return self._share(self.undecided)

    @property
    def quorum_share(self) -> Fraction:
        """已决定份额占总权重的比例（足票率口径）。"""
        return self._share(self.decided_weight)

    def as_strings(self) -> Mapping[str, str]:
        """以分数字符串形式返回，便于无浮点传输或断言。"""
        return {key: str(value) for key, value in self.channels.items()}


@dataclass(frozen=True)
class Credential:
    """足票后签发的凭证；不足票时模块返回 ``None`` 而不是构造此对象。"""

    credential_id: str
    topic: str
    issued_at: Any
    threshold: Fraction
    quorum: Optional[Fraction]
    settlement: Settlement


class CollectiveAttestation:
    """集体签认结算器。

    线程安全性：本对象只做内存登记与纯函数式结算，不加锁；单线程使用，
    或在外部同步后共享。
    """

    def __init__(self) -> None:
        self._members: dict[str, Fraction] = {}
        self._delegations: list[Delegation] = []
        self._ballots: list[Ballot] = []

    # ------------------------------------------------------------------ 登记

    def add_member(self, member: str, weight: Any = 1) -> None:
        """登记成员及其签字权重（非负有理数）。"""
        if not isinstance(member, str) or not member:
            raise ValueError("member 必须是非空字符串")
        w = _frac(weight, "成员权重")
        if w < 0:
            raise ValueError(f"成员权重不能为负，收到 {w}")
        if member in self._members:
            raise ValueError(f"成员 {member!r} 已登记")
        self._members[member] = w

    def add_delegation(self, delegation: Delegation) -> None:
        """登记一条委托。结构合法性立即校验，时刻有效性在结算时判定。"""
        if delegation.delegator not in self._members:
            raise ValueError(f"委托者 {delegation.delegator!r} 尚未登记")
        if delegation.delegatee not in self._members:
            raise ValueError(f"受托者 {delegation.delegatee!r} 尚未登记")
        self._delegations.append(delegation)

    def cast_ballot(self, ballot: Ballot) -> None:
        """登记一张直接签字票。"""
        if ballot.member not in self._members:
            raise ValueError(f"签字成员 {ballot.member!r} 尚未登记")
        self._ballots.append(ballot)

    @property
    def members(self) -> Mapping[str, Fraction]:
        return dict(self._members)

    def effective_ballots(self, topic: str, at: Any) -> Mapping[str, Ballot]:
        """返回时刻 ``at`` 每个成员针对议题的最新有效票（``cast_at <= at``）。"""
        latest: dict[str, Ballot] = {}
        for b in self._ballots:
            if b.topic != topic or b.cast_at > at:
                continue
            old = latest.get(b.member)
            if old is not None and old.cast_at == b.cast_at:
                raise ValueError(
                    f"成员 {b.member!r} 在同一时刻 {b.cast_at!r} 对议题 "
                    f"{topic!r} 有多张票，无法还原有效签字"
                )
            if old is None or b.cast_at > old.cast_at:
                latest[b.member] = b
        return latest

    def effective_delegations(self, topic: str, at: Any) -> Sequence[Delegation]:
        """返回时刻 ``at`` 议题 ``topic`` 上全部有效委托（半开窗口）。"""
        return [
            d
            for d in self._delegations
            if d.topic == topic and d.effective_at(at)
        ]

    # ------------------------------------------------------------------ 结算

    def settle(self, topic: str, at: Any) -> Settlement:
        """按议题和签字时刻还原有效委托并结算四种精确份额。"""
        if not isinstance(topic, str) or not topic:
            raise ValueError("topic 必须是非空字符串")

        ballots = self.effective_ballots(topic, at)
        effective_edges = self._build_effective_edges(topic, at, ballots)

        # 仅以成员 id 作为图节点；所有登记成员都入图，孤立节点自然落到弃权。
        nodes = list(self._members)
        adj: dict[str, list[tuple[str, Fraction]]] = {u: [] for u in nodes}
        for u, v, w in effective_edges:
            adj[u].append((v, w))

        sccs = _tarjan_sccs(nodes, adj)
        comp_of: dict[str, int] = {}
        for cid, comp in enumerate(sccs):
            for u in comp:
                comp_of[u] = cid

        # 分量间边与拓扑顺序（Kahn），逆序处理保证外部目标先结算。
        comp_external: list[list[tuple[int, str, str, Fraction]]] = [
            [] for _ in sccs
        ]
        comp_indegree = [0] * len(sccs)
        seen_comp_edges: set[tuple[int, int]] = set()
        for u, edges in adj.items():
            for v, w in edges:
                cu, cv = comp_of[u], comp_of[v]
                if cu != cv:
                    comp_external[cu].append((cv, u, v, w))
                    if (cu, cv) not in seen_comp_edges:
                        seen_comp_edges.add((cu, cv))
                        comp_indegree[cv] += 1
        topo = _kahn_topo(len(sccs), seen_comp_edges, comp_indegree)

        # dist[u][channel]：成员 u 的一单位权重最终落入该渠道的比例。
        dist: dict[str, dict[str, Fraction]] = {
            u: {c: Fraction(0) for c in _CHANNELS} for u in nodes
        }

        for cid in reversed(topo):
            comp = sccs[cid]
            self._settle_component(
                cid, comp, adj, ballots, comp_external[cid], comp_of, dist
            )

        totals = {c: Fraction(0) for c in _CHANNELS}
        for u, weight in self._members.items():
            for c in _CHANNELS:
                totals[c] += weight * dist[u][c]

        total_weight = sum(self._members.values(), Fraction(0))
        return Settlement(
            topic=topic,
            at=at,
            total_weight=total_weight,
            yes=totals[YES],
            no=totals[NO],
            abstain=totals[ABSTAIN],
            undecided=totals[UNDECIDED],
        )

    def issue_credential(
        self,
        topic: str,
        at: Any,
        threshold: Any = Fraction(1, 2),
        quorum: Any = None,
        credential_id: Optional[str] = None,
    ) -> Optional[Credential]:
        """结算并在足票时签发凭证，不足票返回 ``None``。

        * ``threshold``：赞成份额占总权重的严格判定比例，条件为
          ``yes >= threshold * total_weight``（等号视为通过）；
        * ``quorum``：可选的足票率下限，条件为
          ``decided_weight >= quorum * total_weight``，未决份额不计入足票；
        * 总权重为 0 时不签发。
        """
        t = _frac(threshold, "threshold")
        q = None if quorum is None else _frac(quorum, "quorum")
        settlement = self.settle(topic, at)
        if settlement.total_weight <= 0:
            return None
        if settlement.yes < t * settlement.total_weight:
            return None
        if q is not None and settlement.decided_weight < q * settlement.total_weight:
            return None
        return Credential(
            credential_id=credential_id
            if credential_id is not None
            else f"cred-{topic}-{at}",
            topic=topic,
            issued_at=at,
            threshold=t,
            quorum=q,
            settlement=settlement,
        )

    def _build_effective_edges(
        self, topic: str, at: Any, ballots: Mapping[str, Ballot]
    ) -> list[tuple[str, str, Fraction]]:
        """汇总有效委托并做守恒校验，返回 ``(委托者, 受托者, 权重)`` 列表。"""
        edges: dict[tuple[str, str], Fraction] = {}
        out_sum: dict[str, Fraction] = {}
        for d in self.effective_delegations(topic, at):
            # 签字者吸收全部抵达份额，其委托出边在该时刻失效。
            if d.delegator in ballots:
                continue
            key = (d.delegator, d.delegatee)
            if key in edges:
                raise ValueError(
                    f"成员 {d.delegator!r} 在 {at!r} 对同一受托者 "
                    f"{d.delegatee!r} 存在多条同时有效的委托"
                )
            edges[key] = d.weight
            out_sum[d.delegator] = out_sum.get(d.delegator, Fraction(0)) + d.weight
        for u, total in out_sum.items():
            if total > 1:
                raise ValueError(
                    f"成员 {u!r} 在 {at!r} 的有效委托权重之和为 {total}，超过 1"
                )
        return [(u, v, w) for (u, v), w in edges.items()]

    def _settle_component(
        self,
        cid: int,
        comp: Sequence[str],
        adj: Mapping[str, Sequence[tuple[str, Fraction]]],
        ballots: Mapping[str, Ballot],
        external: Sequence[tuple[int, str, str, Fraction]],
        comp_of: Mapping[str, int],
        dist: dict[str, dict[str, Fraction]],
    ) -> None:
        """结算一个强连通分量内每个节点的四渠道分布。"""
        index = {u: i for i, u in enumerate(comp)}
        n = len(comp)

        internal: dict[str, list[tuple[str, Fraction]]] = {u: [] for u in comp}
        row_sum: dict[str, Fraction] = {u: Fraction(0) for u in comp}
        for u in comp:
            for v, w in adj[u]:
                row_sum[u] += w
                if comp_of[v] == cid:
                    internal[u].append((v, w))

        has_ballot = any(u in ballots for u in comp)
        has_external = bool(external)

        # 封闭环判定：分量无外部出口、内部无签字点，且每个节点把全部权重
        # 都留在分量内部（无弃权泄漏），份额永远无法被吸收 -> 未决。
        closed_ring = (
            not has_ballot
            and not has_external
            and all(row_sum[u] == 1 for u in comp)
        )
        if closed_ring:
            for u in comp:
                dist[u][UNDECIDED] = Fraction(1)
            return

        # 其余情形：对 (I - P_internal) 做精确高斯消元。
        # 恒等行（签字节点）直接吸收；非签字节点方程为
        #   x[u] - Σ内部 w·x[v] = 泄漏弃权 + Σ外部 w·x[v]
        matrix = [[Fraction(0) for _ in range(n)] for _ in range(n)]
        rhs = {c: [Fraction(0) for _ in range(n)] for c in _CHANNELS}

        for u in comp:
            i = index[u]
            matrix[i][i] = Fraction(1)
            if u in ballots:
                decision = ballots[u].decision
                rhs[decision][i] = Fraction(1)
                continue
            for v, w in internal[u]:
                matrix[i][index[v]] -= w
            leak = Fraction(1) - row_sum[u]
            rhs[ABSTAIN][i] = leak
            for _cv, _eu, v, w in external:
                if _eu != u:
                    continue
                for c in _CHANNELS:
                    rhs[c][i] += w * dist[v][c]

        solutions = _gaussian_elimination(matrix, [rhs[c] for c in _CHANNELS])
        for col, c in enumerate(_CHANNELS):
            for i, u in enumerate(comp):
                dist[u][c] = solutions[col][i]


# ---------------------------------------------------------------- 图算法工具


def _tarjan_sccs(
    nodes: Sequence[str], adj: Mapping[str, Sequence[tuple[str, Fraction]]]
) -> list[list[str]]:
    """迭代版 Tarjan 强连通分量，返回顺序为汇点分量在前（逆拓扑）。"""
    idx: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: dict[str, bool] = {}
    stack: list[str] = []
    sccs: list[list[str]] = []
    counter = 0

    for root in nodes:
        if root in idx:
            continue
        counter += 1
        idx[root] = low[root] = counter - 1
        stack.append(root)
        on_stack[root] = True
        work: list[tuple[str, Iterable[tuple[str, Fraction]]]] = [
            (root, iter(adj[root]))
        ]
        while work:
            u, it = work[-1]
            advanced = False
            for v, _w in it:
                if v not in idx:
                    counter += 1
                    idx[v] = low[v] = counter - 1
                    stack.append(v)
                    on_stack[v] = True
                    work.append((v, iter(adj[v])))
                    advanced = True
                    break
                if on_stack.get(v):
                    low[u] = min(low[u], idx[v])
            if advanced:
                continue
            if low[u] == idx[u]:
                component: list[str] = []
                while True:
                    x = stack.pop()
                    on_stack[x] = False
                    component.append(x)
                    if x == u:
                        break
                sccs.append(component)
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[u])
    return sccs


def _kahn_topo(
    n: int, edges: set[tuple[int, int]], indegree: Sequence[int]
) -> list[int]:
    """分量 DAG 的 Kahn 拓扑排序，源点在前。"""
    remaining = list(indegree)
    queue = [i for i in range(n) if remaining[i] == 0]
    order: list[int] = []
    adjacency: dict[int, list[int]] = {i: [] for i in range(n)}
    for a, b in edges:
        adjacency[a].append(b)
    head = 0
    while head < len(queue):
        u = queue[head]
        head += 1
        order.append(u)
        for v in adjacency[u]:
            remaining[v] -= 1
            if remaining[v] == 0:
                queue.append(v)
    if len(order) != n:
        raise RuntimeError("内部错误：分量图存在环，无法拓扑排序")
    return order


def _gaussian_elimination(
    matrix: Sequence[Sequence[Fraction]], rhs_cols: Sequence[Sequence[Fraction]]
) -> list[list[Fraction]]:
    """基于 :class:`Fraction` 的高斯-若尔当消元，支持多个右端项。

    除调用方已识别的封闭环外，分量矩阵必可逆；遇奇异矩阵抛出运行时错误。
    """
    n = len(matrix)
    width = n + len(rhs_cols)
    work = [
        list(matrix[i]) + [col[i] for col in rhs_cols] for i in range(n)
    ]
    row = 0
    for col in range(n):
        pivot = next((r for r in range(row, n) if work[r][col] != 0), None)
        if pivot is None:
            raise RuntimeError("内部错误：结算矩阵奇异，份额无法唯一确定")
        work[row], work[pivot] = work[pivot], work[row]
        pivot_value = work[row][col]
        work[row] = [value / pivot_value for value in work[row]]
        for r in range(n):
            if r == row or work[r][col] == 0:
                continue
            factor = work[r][col]
            work[r] = [
                work[r][j] - factor * work[row][j] for j in range(width)
            ]
        row += 1

    solutions = [
        [work[i][n + k] for i in range(n)] for k in range(len(rhs_cols))
    ]
    return solutions
