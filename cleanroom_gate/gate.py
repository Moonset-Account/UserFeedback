"""发布准入库核心判定。

判定原理（有限域 F_p 上的线性代数）：

1. 每个协作方视图 = 公开线性约束 + 该协作方可见的测量式，构成线性方程组 ``A x = b``。
2. 合并组视图 = 组内所有协作方视图的并集。
3. 受保护组合写成若干线性形式 ``v_j``。组合的联合取值被唯一确定，当且仅当每个
   ``v_j`` 都属于视图矩阵的行空间（否则存在零空间方向使取值改变，可据此构造两套赋值）。
4. 隔离 = 撤回拟追加测量式的一个子集，在满足各协作方最低可用测量数的前提下，
   使所有组合不再泄露，并以撤回成本最小为目标（成本相同取索引最小集合）。
"""

from __future__ import annotations

from dataclasses import dataclass

from . import linalg
from .field import is_prime
from .models import (
    MASK_PREFIX,
    GateInput,
    LinEqn,
    Measurement,
    MergeGroup,
    ProtectedCombo,
    is_mask_var,
)


@dataclass(frozen=True)
class Witness:
    """两套公开视图一致、受保护结果不同的合成赋值。

    - ``assignment_a`` / ``assignment_b``：变量名 -> F_p 取值，覆盖全部业务列与掩码未知量；
    - ``protected_value_a`` / ``protected_value_b``：受保护形式的联合取值（形式顺序）；
    - ``view_equation_ids``：该视图实际包含的测量式 id（含公开约束占位）。
    """

    assignment_a: dict[str, int]
    assignment_b: dict[str, int]
    protected_value_a: tuple[int, ...]
    protected_value_b: tuple[int, ...]
    view_equation_ids: tuple[str, ...]


@dataclass(frozen=True)
class ComboVerdict:
    """单个受保护组合在某个视图下的判定结果。"""

    combo_name: str
    determined: bool
    witness: Witness | None = None


@dataclass(frozen=True)
class GroupReport:
    """单个合并组的判定报告。"""

    group_name: str
    members: tuple[str, ...]
    before_append: tuple[ComboVerdict, ...]
    after_append: tuple[ComboVerdict, ...]
    view_consistent: bool

    @property
    def leaks_after(self) -> bool:
        return any(v.determined for v in self.after_append)

    @property
    def leaks_before(self) -> bool:
        return any(v.determined for v in self.before_append)


@dataclass(frozen=True)
class GateResult:
    """完整准入库结果。"""

    admitted: bool
    reason: str
    variable_names: tuple[str, ...]
    group_reports: tuple[GroupReport, ...]
    isolated: tuple[Measurement, ...] = ()
    isolation_cost: int = 0
    kept: tuple[Measurement, ...] = ()
    feasible: bool = True
    mitigated_reports: tuple[GroupReport, ...] = ()
    inconsistent_views: tuple[str, ...] = ()

    @property
    def leaked_combos(self) -> tuple[str, ...]:
        out: list[str] = []
        for report in self.group_reports:
            if report.leaks_after:
                for v in report.after_append:
                    if v.determined and v.combo_name not in out:
                        out.append(v.combo_name)
        return tuple(out)


class ReleaseGate:
    """发布准入库。

    用法::

        gate = ReleaseGate(gate_input)
        result = gate.evaluate()
        if not result.admitted:
            ...
    """

    def __init__(self, inp: GateInput):
        self.inp = inp
        self._validate()
        # 给测量式补稳定 id：按输入顺序编号 m0, m1, ...，witness 与隔离结果均用该编号追溯
        self._measurements: tuple[Measurement, ...] = inp.measurements
        self._ids: tuple[str, ...] = tuple(f"m{i}" for i in range(len(inp.measurements)))
        # 变量空间：业务列在前、掩码未知量在后，各自保持确定顺序
        mask_names: list[str] = []
        seen_masks: set[str] = set()
        for m in inp.measurements:
            for name in m.eqn.terms:
                if is_mask_var(name) and name not in seen_masks:
                    seen_masks.add(name)
                    mask_names.append(name)
        self.columns: tuple[str, ...] = inp.columns
        self.variable_names: tuple[str, ...] = tuple(inp.columns) + tuple(mask_names)
        self._index = {name: i for i, name in enumerate(self.variable_names)}
        self.p = inp.prime

    # ------------------------------------------------------------------ 校验

    def _validate(self) -> None:
        inp = self.inp
        if not is_prime(inp.prime):
            raise ValueError(f"prime 必须是素数，收到 {inp.prime!r}")
        if len(set(inp.columns)) != len(inp.columns):
            raise ValueError("业务列名存在重复")
        col_set = set(inp.columns)
        if not inp.columns:
            raise ValueError("至少需要一个业务列")

        seen_ids: set[int] = set()
        for idx, m in enumerate(inp.measurements):
            if m.release_tag not in ("seen", "proposed"):
                raise ValueError(f"测量式 {idx} 的 release_tag 非法: {m.release_tag!r}")
            if not m.receivers:
                raise ValueError(f"测量式 {idx} 至少需要一个接收方")
            if len(set(m.receivers)) != len(m.receivers):
                raise ValueError(f"测量式 {idx} 的 receivers 存在重复")
            if id(m) in seen_ids:
                raise ValueError("测量式对象存在重复")
            seen_ids.add(id(m))
            if m.cost < 0:
                raise ValueError(f"测量式 {idx} 的成本不能为负")
            for name, coeff in m.eqn.terms.items():
                if not isinstance(name, str) or not name:
                    raise ValueError(f"测量式 {idx} 存在空变量名")
                if is_mask_var(name):
                    # 掩码变量名自带批次与标签；测量式的 batch_id 必须与其掩码前缀一致，
                    # 一条式可同时引用同批次的多个标签
                    if not name.startswith(MASK_PREFIX + m.batch_id + "::"):
                        raise ValueError(
                            f"测量式 {idx} 的掩码变量 {name!r} 不属于批次 "
                            f"{m.batch_id!r}"
                        )
                elif name not in col_set:
                    raise ValueError(f"测量式 {idx} 引用了未知业务列 {name!r}")
                if not isinstance(coeff, int):
                    raise ValueError(f"测量式 {idx} 的系数必须为整数")

        for c_idx, con in enumerate(inp.public_constraints):
            for name in con.terms:
                if is_mask_var(name):
                    raise ValueError(f"公开约束 {c_idx} 不允许引用掩码变量")
                if name not in col_set:
                    raise ValueError(f"公开约束 {c_idx} 引用了未知业务列 {name!r}")

        for pc in inp.protected_combos:
            if pc.columns and pc.forms:
                raise ValueError(f"受保护组合 {pc.name!r} 只能用 columns 或 forms 之一描述")
            if not pc.columns and not pc.forms:
                raise ValueError(f"受保护组合 {pc.name!r} 为空")
            for name in pc.columns:
                if name not in col_set:
                    raise ValueError(f"受保护组合 {pc.name!r} 引用了未知业务列 {name!r}")
            for form in pc.forms:
                for name in form:
                    if name not in col_set:
                        raise ValueError(
                            f"受保护组合 {pc.name!r} 的线性式引用了未知业务列 {name!r}"
                        )

        all_members: set[str] = set()
        for g in inp.merge_groups:
            if not g.members:
                raise ValueError(f"合并组 {g.name!r} 为空")
            if len(set(g.members)) != len(g.members):
                raise ValueError(f"合并组 {g.name!r} 成员存在重复")
            for member in g.members:
                if member in all_members:
                    raise ValueError(f"协作方 {member!r} 出现在多个合并组中")
                all_members.add(member)
            for member, need in g.min_usable.items():
                if member not in g.members:
                    raise ValueError(f"合并组 {g.name!r} 的 min_usable 含非成员 {member!r}")
                if need < 0:
                    raise ValueError(f"合并组 {g.name!r} 的最低可用测量数不能为负")
        known_receivers = {r for m in inp.measurements for r in m.receivers}
        unknown = all_members - known_receivers
        if unknown:
            raise ValueError(f"合并组包含从未收到任何测量式的协作方: {sorted(unknown)}")

    # ------------------------------------------------------------- 视图构造

    def _row(self, eqn: LinEqn) -> list[int]:
        row = [0] * len(self.variable_names)
        for name, coeff in eqn.terms.items():
            if coeff % self.p:
                row[self._index[name]] = coeff % self.p
        return row

    def _constraint_rows(self) -> tuple[list[list[int]], list[int], tuple[str, ...]]:
        rows, rhs, ids = [], [], []
        for i, con in enumerate(self.inp.public_constraints):
            rows.append(self._row(con))
            rhs.append(con.value % self.p)
            ids.append(f"pub{i}")
        return rows, rhs, tuple(ids)

    def _view(
        self,
        members: tuple[str, ...],
        include_proposed: bool,
        withheld: frozenset[int] | None = None,
    ) -> tuple[list[list[int]], list[int], tuple[str, ...]]:
        """构造合并组视图 ``(A, b, 方程id列表)``。"""
        rows, rhs, ids = self._constraint_rows()
        ids = list(ids)
        member_set = set(members)
        withheld = withheld or frozenset()
        for i, m in enumerate(self._measurements):
            if i in withheld:
                continue
            if m.release_tag == "proposed" and not include_proposed:
                continue
            if member_set.isdisjoint(m.receivers):
                continue
            rows.append(self._row(m.eqn))
            rhs.append(m.eqn.value % self.p)
            ids.append(self._ids[i])
        return rows, rhs, tuple(ids)

    # ------------------------------------------------------------- 组合判定

    def _combo_forms(self, combo: ProtectedCombo) -> list[dict[str, int]]:
        if combo.columns:
            return [{c: 1} for c in combo.columns]
        return [dict(f) for f in combo.forms]

    def _form_vector(self, form: dict[str, int]) -> list[int]:
        vec = [0] * len(self.variable_names)
        for name, coeff in form.items():
            vec[self._index[name]] = coeff % self.p
        return vec

    def _eval(self, assignment: list[int], form: dict[str, int]) -> int:
        total = 0
        for name, coeff in form.items():
            total += coeff * assignment[self._index[name]]
        return total % self.p

    def _verdict(
        self,
        combo: ProtectedCombo,
        matrix: list[list[int]],
        rhs: list[int],
        eq_ids: tuple[str, ...],
        consistent: bool,
    ) -> ComboVerdict:
        # 唯一确定性只取决于形式向量是否落在视图矩阵的行空间，与右端项是否矛盾无关。
        forms = self._combo_forms(combo)
        vectors = [self._form_vector(f) for f in forms]
        determined = all(linalg.in_rowspace(v, matrix, self.p) for v in vectors)
        if determined:
            return ComboVerdict(combo.name, determined=True, witness=None)
        if not consistent:
            # 矛盾视图没有任何赋值，无法构造两套合成赋值
            return ComboVerdict(combo.name, determined=False, witness=None)

        x0, basis = linalg.affine_solution(
            matrix, rhs, self.p, n_vars=len(self.variable_names)
        )
        # 找一个能改变至少一个受保护形式的零空间方向
        direction = next(
            (z for z in basis if any(self._eval(z, f) != 0 for f in forms)),
            None,
        )
        if direction is None:  # 理论上不可达：行空间判定与零空间判定互为对偶
            raise RuntimeError("内部错误：行空间判定与零空间判定不一致")
        a = x0
        b = [(x0[j] + direction[j]) % self.p for j in range(len(x0))]
        witness = Witness(
            assignment_a={n: a[j] for j, n in enumerate(self.variable_names)},
            assignment_b={n: b[j] for j, n in enumerate(self.variable_names)},
            protected_value_a=tuple(self._eval(a, f) for f in forms),
            protected_value_b=tuple(self._eval(b, f) for f in forms),
            view_equation_ids=eq_ids,
        )
        return ComboVerdict(combo.name, determined=False, witness=witness)

    def _group_report(
        self,
        group: MergeGroup,
        include_proposed: bool,
        withheld: frozenset[int] | None = None,
    ) -> GroupReport:
        rows, rhs, ids = self._view(group.members, include_proposed, withheld)
        consistent = linalg.is_consistent(rows, rhs, self.p) if rows else True
        before_rows, before_rhs, before_ids = self._view(group.members, False, withheld)
        before_consistent = (
            linalg.is_consistent(before_rows, before_rhs, self.p) if before_rows else True
        )
        before = tuple(
            self._verdict(combo, before_rows, before_rhs, before_ids, before_consistent)
            for combo in self.inp.protected_combos
        )
        after = tuple(
            self._verdict(combo, rows, rhs, ids, consistent)
            for combo in self.inp.protected_combos
        )
        return GroupReport(
            group_name=group.name,
            members=group.members,
            before_append=before,
            after_append=after,
            view_consistent=consistent,
        )

    # ------------------------------------------------------------- 隔离搜索

    def _usable_counts(self, withheld: frozenset[int]) -> dict[str, int]:
        counts: dict[str, int] = {}
        for i, m in enumerate(self._measurements):
            if i in withheld:
                continue
            for r in m.receivers:
                counts[r] = counts.get(r, 0) + 1
        return counts

    def _quotas_met(self, group: MergeGroup, withheld: frozenset[int]) -> bool:
        counts = self._usable_counts(withheld)
        return all(counts.get(member, 0) >= need for member, need in group.min_usable.items())

    def _is_safe(self, withheld: frozenset[int]) -> bool:
        """撤回 ``withheld`` 后，所有合并组在追加后视图下都不再泄露。

        一个受保护组合被唯一确定，当且仅当它的全部受保护线性形式都落在视图行空间中。
        """
        for group in self.inp.merge_groups:
            rows, rhs, _ = self._view(group.members, True, withheld)
            for combo in self.inp.protected_combos:
                if all(
                    linalg.in_rowspace(self._form_vector(form), rows, self.p)
                    for form in self._combo_forms(combo)
                ):
                    return False
        return True

    def _search_isolation(self) -> tuple[frozenset[int] | None, int]:
        """分支定界搜索成本最小的撤回集合；成本相同取索引最小集合。

        拟追加测量式数量按题目规模为小规模，最坏 2^k 次可行性检查，
        每次检查为有限域高斯消元。
        """
        proposed = [i for i, m in enumerate(self._measurements) if m.release_tag == "proposed"]
        best: frozenset[int] | None = None
        best_cost: int | None = None

        def feasible(chosen: list[int]) -> bool:
            withheld = frozenset(chosen)
            for group in self.inp.merge_groups:
                if not self._quotas_met(group, withheld):
                    return False
            return self._is_safe(withheld)

        def dfs(pos: int, chosen: list[int], cost: int) -> None:
            nonlocal best, best_cost
            if best_cost is not None and cost > best_cost:
                return
            if pos == len(proposed):
                if not feasible(chosen):
                    return
                key = tuple(sorted(chosen))
                if (
                    best_cost is None
                    or cost < best_cost
                    or (cost == best_cost and key < tuple(sorted(best)))  # type: ignore[arg-type]
                ):
                    best, best_cost = frozenset(chosen), cost
                return
            idx = proposed[pos]
            # 分支 1：保留该式（优先找到撤回数更少的方案）
            dfs(pos + 1, chosen, cost)
            # 分支 2：撤回该式
            chosen.append(idx)
            dfs(pos + 1, chosen, cost + self._measurements[idx].cost)
            chosen.pop()

        dfs(0, [], 0)
        return best, (best_cost if best is not None else -1)

    # ------------------------------------------------------------- 主入口

    def evaluate(self) -> GateResult:
        """执行准入判定，返回 :class:`GateResult`。"""
        reports: list[GroupReport] = []
        inconsistent: list[str] = []
        for group in self.inp.merge_groups:
            report = self._group_report(group, include_proposed=True)
            reports.append(report)
            if not report.view_consistent:
                inconsistent.append(group.name)

        if inconsistent:
            return GateResult(
                admitted=False,
                reason="inconsistent_view: 存在矛盾的公开视图（0 = 非零），输入测量式不相容",
                variable_names=self.variable_names,
                group_reports=tuple(reports),
                feasible=False,
                inconsistent_views=tuple(inconsistent),
            )

        # 本轮新增泄露：追加后确定、但追加前尚不确定的组合
        new_leak = any(
            after.determined and not before.determined
            for r in reports
            for before, after in zip(r.before_append, r.after_append)
        )
        prior_leak = any(r.leaks_before for r in reports)
        if not new_leak:
            reason = (
                "admitted_with_prior_leak: 追加本身未新增泄露，但历史发布已确定受保护组合"
                if prior_leak
                else "admitted: 追加后受保护组合均无法被唯一确定"
            )
            return GateResult(
                admitted=True,
                reason=reason,
                variable_names=self.variable_names,
                group_reports=tuple(reports),
            )

        withheld, cost = self._search_isolation()
        if withheld is None:
            return GateResult(
                admitted=False,
                reason="isolation_infeasible: 无法在满足各协作方最低可用测量数的前提下阻止泄露",
                variable_names=self.variable_names,
                group_reports=tuple(reports),
                feasible=False,
            )

        isolated = [m for i, m in enumerate(self._measurements) if i in withheld]
        kept = [
            m
            for i, m in enumerate(self._measurements)
            if i not in withheld and m.release_tag == "proposed"
        ]
        mitigated = tuple(
            self._group_report(g, include_proposed=True, withheld=withheld)
            for g in self.inp.merge_groups
        )
        return GateResult(
            admitted=False,
            reason="isolated: 本轮发布越界，已隔离成本最小的拟发布式子集",
            variable_names=self.variable_names,
            group_reports=tuple(reports),
            isolated=tuple(isolated),
            isolation_cost=cost,
            kept=tuple(kept),
            feasible=True,
            mitigated_reports=mitigated,
        )
