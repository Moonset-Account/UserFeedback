"""发布审核模块：保留排序的假名索引外借前审核。

题面模型
--------
- 真实记录与假名一一对应（双射）。
- 外借版按排序组（并列组）给出假名行顺序；组间严格先后，组内并列。
- 已知的公开顺序约束是实名记录上的偏序：约束 (a, b) 表示 a 排在 b 之前。
- 未明确比较的记录不规定先后。
- 一个"全局对应"是 假名行 -> 实名记录 的双射，且按行顺序读出的实名序列
  是该偏序的分组线性扩展：若 a < b 是公开约束，则 a 所在组必须严格早于
  b 所在组；并列组内顺序任意。
- 若干实名锚点（假名 -> 实名）已经公开，对应关系必须与之相容。

审核输出
--------
- 每一行（假名）仍可能对应的实名集合（出现在至少一个可行全局对应中的实名）。
- 若某一行候选数少于规定人数 min_candidates，则阻止发布（approved=False）。
- 三种情形分别处理：
    * "infeasible"：没有任何可行全局对应（含约束成环、锚点冲突等）；
    * "unique"：全局对应唯一（每行候选均唯一），即可被唯一识别；
    * "ambiguous"：存在多个可行全局对应，此时输出两个可复核的不同
      全局对应示例来说明该歧义。

求解方法：n <= 14，以"已放置记录集合"的位掩码为状态做前向/后向动态规划，
精确枚举所有可达状态，候选集合与状态判定均为精确结果（非采样、非近似）。
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

MAX_RECORDS = 14

STATUS_INFEASIBLE = "infeasible"
STATUS_UNIQUE = "unique"
STATUS_AMBIGUOUS = "ambiguous"

__all__ = [
    "MAX_RECORDS",
    "STATUS_INFEASIBLE",
    "STATUS_UNIQUE",
    "STATUS_AMBIGUOUS",
    "ReviewResult",
    "review_release",
    "check_correspondence",
]


@dataclass(frozen=True)
class ReviewResult:
    """审核结果。

    status:        "infeasible" | "unique" | "ambiguous"
    approved:      是否放行。infeasible 一律不放行；否则要求每行候选数
                   均 >= min_candidates。
    candidates:    {假名: 仍可能对应的实名元组（按记录输入顺序）}；
                   infeasible 时各行为空元组。
    examples:      可复核的全局对应示例（{假名: 实名}）。ambiguous 时给出
                   两个不同示例；unique 时给出唯一对应；infeasible 时为空。
    blocking_rows: 候选数少于规定人数、导致阻止发布的行（假名）。
    min_candidates: 本次审核使用的规定人数。
    """

    status: str
    approved: bool
    candidates: Dict[str, Tuple[str, ...]]
    examples: Tuple[Dict[str, str], ...]
    blocking_rows: Tuple[str, ...]
    min_candidates: int


class _Solver:
    """一次审核的内部求解器（位掩码前向/后向 DP）。"""

    def __init__(
        self,
        records: Sequence[str],
        order_constraints: Iterable[Tuple[str, str]],
        groups: Sequence[Sequence[str]],
        anchors: Optional[Mapping[str, str]],
    ) -> None:
        self.records: List[str] = list(records)
        self.n = len(self.records)
        self.index = {name: i for i, name in enumerate(self.records)}

        # ---- 结构校验（输入畸形一律 ValueError）----
        if self.n > MAX_RECORDS:
            raise ValueError(f"记录数 {self.n} 超过上限 {MAX_RECORDS}")
        if len(self.index) != self.n:
            raise ValueError("实名记录存在重复")

        edges: List[Tuple[int, int]] = []
        self._raw_constraints: List[Tuple[str, str]] = []
        for pair in order_constraints:
            before, after = pair
            if before not in self.index or after not in self.index:
                raise ValueError(f"顺序约束引用了未知记录: {pair!r}")
            edges.append((self.index[before], self.index[after]))
            self._raw_constraints.append((before, after))

        self.groups: List[List[str]] = [list(g) for g in groups]
        self.rows: List[str] = [p for g in self.groups for p in g]
        if len(self.rows) != self.n or len(set(self.rows)) != len(self.rows):
            raise ValueError("假名行必须与实名记录一一对应（数量一致且不重复）")

        self.anchors: Dict[str, str] = dict(anchors or {})
        row_set = set(self.rows)
        for pseudo, real in self.anchors.items():
            if pseudo not in row_set:
                raise ValueError(f"锚点引用了未知假名: {pseudo!r}")
            if real not in self.index:
                raise ValueError(f"锚点引用了未知实名: {real!r}")
        if len(set(self.anchors.values())) != len(self.anchors):
            raise ValueError("锚点不是一一对应：多个假名锚定到同一实名")

        # ---- 偏序前驱闭包（位掩码）----
        pred = [0] * self.n
        for a, b in edges:
            pred[b] |= 1 << a
        # 传递闭包（n <= 14，迭代至不动点即可）
        for _ in range(self.n):
            changed = False
            for a, b in edges:
                add = pred[a] & ~pred[b]
                if add:
                    pred[b] |= add
                    changed = True
            if not changed:
                break
        self.pred = pred
        # 成环（含自环 a<a）：无任何线性扩展，属不可行而非输入畸形
        self.has_cycle = any(pred[e] >> e & 1 for e in range(self.n))

        # ---- 行 -> 组、行允许集合、组内锚定需求 ----
        self.row_group: List[int] = []
        for gi, g in enumerate(self.groups):
            self.row_group.extend([gi] * len(g))
        self.row_pos = {p: i for i, p in enumerate(self.rows)}

        full = (1 << self.n) - 1
        self.full = full
        self.allowed: List[int] = []  # 每行允许的记录位掩码
        for p in self.rows:
            if p in self.anchors:
                self.allowed.append(1 << self.index[self.anchors[p]])
            else:
                self.allowed.append(full)

        # 每组：锚定要求的记录位掩码、以及"某记录被哪一行锚定"
        self.group_req: List[int] = []
        self.group_req_owner: List[Dict[int, int]] = []
        for g in self.groups:
            req = 0
            owner: Dict[int, int] = {}
            for p in g:
                if p in self.anchors:
                    e = self.index[self.anchors[p]]
                    req |= 1 << e
                    owner[e] = self.row_pos[p]
            self.group_req.append(req)
            self.group_req_owner.append(owner)

    # ------------------------------------------------------------------
    def _avail(self, mask: int) -> int:
        """在已放置集合 mask 下，当前可放置（前驱均已放置）的记录位掩码。"""
        avail = 0
        for e in range(self.n):
            if not mask >> e & 1 and (self.pred[e] & ~mask) == 0:
                avail |= 1 << e
        return avail

    def _transitions(self, mask: int, gi: int) -> List[int]:
        """从状态 mask 出发，第 gi 组所有合法放置集合 T（位掩码）。"""
        s = len(self.groups[gi])
        req = self.group_req[gi]
        avail = self._avail(mask)
        if req & ~avail:
            return []
        rest = [e for e in range(self.n) if avail >> e & 1 and not req >> e & 1]
        need = s - bin(req).count("1")
        if need < 0 or need > len(rest):
            return []
        out = []
        for combo in combinations(rest, need):
            t = req
            for e in combo:
                t |= 1 << e
            out.append(t)
        return out

    def solve(self) -> None:
        """计算前向/后向可达状态与每行候选。"""
        g_count = len(self.groups)
        # 前向：forward[gi] = 填满前 gi 组后可达的已放置集合
        forward: List[set] = [{0}]
        for gi in range(g_count):
            nxt: set = set()
            for mask in forward[-1]:
                for t in self._transitions(mask, gi):
                    nxt.add(mask | t)
            forward.append(nxt)
        # 后向：backward[gi] = 从该状态出发能填满第 gi 组及之后所有组
        backward: List[set] = [set() for _ in range(g_count + 1)]
        backward[g_count] = {self.full}
        for gi in range(g_count - 1, -1, -1):
            cur: set = set()
            # 由 backward[gi+1] 反推前驱状态
            for nxt_mask in backward[gi + 1]:
                # 枚举 T ⊆ nxt_mask，|T| = 组大小，且前驱 mask = nxt_mask \ T 合法
                elems = [e for e in range(self.n) if nxt_mask >> e & 1]
                s = len(self.groups[gi])
                req = self.group_req[gi]
                for combo in combinations(elems, s):
                    t = 0
                    for e in combo:
                        t |= 1 << e
                    if req & ~t:
                        continue
                    prev = nxt_mask ^ t
                    avail = self._avail(prev)
                    if t & ~avail:
                        continue
                    cur.add(prev)
            backward[gi] = cur

        self._forward = forward
        self._backward = backward
        self.feasible = (not self.has_cycle) and (self.full in forward[g_count])

        # ---- 每行候选 ----
        # cand[row] = 出现在某个可行全局对应中的记录集合
        self.cand: List[int] = [0] * self.n
        if self.feasible:
            for gi in range(g_count):
                good_ts_per_mask: List[Tuple[int, List[int]]] = []
                for mask in forward[gi]:
                    good = [
                        t
                        for t in self._transitions(mask, gi)
                        if (mask | t) in backward[gi + 1]
                    ]
                    if good:
                        good_ts_per_mask.append((mask, good))
                for p in self.groups[gi]:
                    ri = self.row_pos[p]
                    allowed = self.allowed[ri]
                    c = 0
                    for _mask, good in good_ts_per_mask:
                        for t in good:
                            # t 中能放到该行的记录：在允许集内，且若该记录被
                            # 锚定，则锚定它的必须就是本行
                            bits = t & allowed
                            for e in range(self.n):
                                if not bits >> e & 1:
                                    continue
                                owner = self.group_req_owner[gi].get(e)
                                if owner is not None and owner != ri:
                                    continue
                                c |= 1 << e
                    self.cand[ri] = c

    # ------------------------------------------------------------------
    def build_example(self, extra_anchor: Optional[Tuple[str, str]] = None) -> Dict[str, str]:
        """前向重建一个可行全局对应；可附加一个额外锚点以得到不同示例。"""
        anchors = dict(self.anchors)
        if extra_anchor is not None:
            anchors[extra_anchor[0]] = extra_anchor[1]
        sub = _Solver(self.records, self._raw_constraints, self.groups, anchors)
        sub.solve()
        if not sub.feasible:
            raise ValueError("附加锚点后不存在可行对应")
        return sub._reconstruct()

    def _reconstruct(self) -> Dict[str, str]:
        """沿前向/后向状态贪心重建一个可行全局对应。"""
        assignment: Dict[str, str] = {}
        mask = 0
        for gi in range(len(self.groups)):
            t = None
            for cand_t in self._transitions(mask, gi):
                if (mask | cand_t) in self._backward[gi + 1]:
                    t = cand_t
                    break
            if t is None:  # 不可达（调用方应保证 feasible）
                raise ValueError("重建失败：状态不可达")
            # 组内分配：先锚定行，其余任意
            remaining = [e for e in range(self.n) if t >> e & 1]
            for p in self.groups[gi]:
                if p in self.anchors:
                    e = self.index[self.anchors[p]]
                    assignment[p] = self.records[e]
                    remaining.remove(e)
            for p in self.groups[gi]:
                if p not in assignment:
                    e = remaining.pop()
                    assignment[p] = self.records[e]
            mask |= t
        return assignment


def check_correspondence(
    records: Sequence[str],
    order_constraints: Iterable[Tuple[str, str]],
    groups: Sequence[Sequence[str]],
    anchors: Optional[Mapping[str, str]],
    assignment: Mapping[str, str],
) -> bool:
    """复核一个全局对应是否满足：双射、锚点、全部公开顺序约束。"""
    records = list(records)
    index = {r: i for i, r in enumerate(records)}
    rows = [p for g in groups for p in g]
    # 双射
    if set(assignment.keys()) != set(rows):
        return False
    if set(assignment.values()) != set(records):
        return False
    # 锚点
    for p, r in (anchors or {}).items():
        if assignment.get(p) != r:
            return False
    # 顺序约束：a<b 要求 a 所在组严格早于 b 所在组
    group_of_row: Dict[str, int] = {}
    for gi, g in enumerate(groups):
        for p in g:
            group_of_row[p] = gi
    group_of_record = {assignment[p]: group_of_row[p] for p in rows}
    for before, after in order_constraints:
        if before not in index or after not in index:
            return False
        if group_of_record[before] >= group_of_record[after]:
            return False
    return True


def review_release(
    records: Sequence[str],
    order_constraints: Iterable[Tuple[str, str]],
    groups: Sequence[Sequence[str]],
    anchors: Optional[Mapping[str, str]] = None,
    min_candidates: int = 2,
) -> ReviewResult:
    """审核一份保留排序的假名索引是否可以外借发布。

    参数
    ----
    records:           实名记录（最多 14 条），顺序即候选输出顺序。
    order_constraints: 公开顺序约束 [(之前, 之后), ...]，构成偏序；
                       未明确比较的记录不规定先后。
    groups:            外借版的排序组 [[假名, ...], ...]，组间严格先后、
                       组内并列；全部假名与实名一一对应。
    anchors:           已公开的实名锚点 {假名: 实名}。
    min_candidates:    规定人数；任一行候选少于此数即阻止发布。

    返回
    ----
    ReviewResult：status 区分 "infeasible"（无可行对应）/ "unique"
    （唯一可识别）/ "ambiguous"（存在歧义，附两个可复核示例）。
    """
    if min_candidates < 1:
        raise ValueError("min_candidates 必须 >= 1")

    constraints = [tuple(p) for p in order_constraints]
    solver = _Solver(records, constraints, groups, anchors)
    solver.solve()

    if not solver.feasible:
        return ReviewResult(
            status=STATUS_INFEASIBLE,
            approved=False,
            candidates={p: () for p in solver.rows},
            examples=(),
            blocking_rows=tuple(solver.rows),
            min_candidates=min_candidates,
        )

    cand_map: Dict[str, Tuple[str, ...]] = {}
    for ri, p in enumerate(solver.rows):
        bits = solver.cand[ri]
        cand_map[p] = tuple(
            solver.records[e] for e in range(solver.n) if bits >> e & 1
        )

    sizes = [len(cand_map[p]) for p in solver.rows]
    if all(s == 1 for s in sizes):
        status = STATUS_UNIQUE
    else:
        status = STATUS_AMBIGUOUS

    blocking = tuple(p for p in solver.rows if len(cand_map[p]) < min_candidates)
    approved = not blocking

    # 示例：unique 给唯一对应；ambiguous 给两个不同的可复核对应
    examples: List[Dict[str, str]] = []
    first = solver._reconstruct()
    examples.append(first)
    if status == STATUS_AMBIGUOUS:
        second = None
        for p in solver.rows:
            if len(cand_map[p]) < 2:
                continue
            for real in cand_map[p]:
                if real == first[p]:
                    continue
                try:
                    second = solver.build_example((p, real))
                except ValueError:
                    continue
                break
            if second is not None:
                break
        if second is None:  # 理论上不可达：候选均来自某个可行对应
            raise AssertionError("歧义状态但无法构造第二个示例")
        examples.append(second)

    return ReviewResult(
        status=status,
        approved=approved,
        candidates=cand_map,
        examples=tuple(examples),
        blocking_rows=blocking,
        min_candidates=min_candidates,
    )
