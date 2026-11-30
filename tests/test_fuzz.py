"""随机合成数据模糊测试：用独立穷举预言机交叉验证准入库。

规模刻意保持很小（F2/F3，变量 <= 4，拟发式 <= 5），
使 F_p^n 与 2^k 子集穷举可在测试时间内完成。
"""

import itertools
import random
import unittest

from cleanroom_gate import (
    GateInput,
    LinEqn,
    Measurement,
    MergeGroup,
    ProtectedCombo,
    ReleaseGate,
)
from cleanroom_gate.models import mask_var

from tests._helpers import (
    combo_value,
    satisfies,
    view_equations,
)


def brute_force_determined(variable_names, eqns, combo, p):
    """独立预言机：穷举全部赋值，返回受保护组合取值集合大小与可行赋值数。"""
    values = set()
    feasible = 0
    for vals in itertools.product(range(p), repeat=len(variable_names)):
        assignment = dict(zip(variable_names, vals))
        if all(satisfies(assignment, eqn, p) for _, eqn in eqns):
            feasible += 1
            values.add(combo_value(assignment, combo, p))
    return values, feasible


def brute_force_isolation(inp, variable_names):
    """独立预言机：穷举拟发式撤回子集，返回 (最优索引集合, 成本) 或 (None, None)。"""
    proposed_idx = [
        i for i, m in enumerate(inp.measurements) if m.release_tag == "proposed"
    ]

    def safe(withheld):
        for group in inp.merge_groups:
            counts = {}
            for i, m in enumerate(inp.measurements):
                if i in withheld:
                    continue
                for r in m.receivers:
                    counts[r] = counts.get(r, 0) + 1
            for member, need in group.min_usable.items():
                if counts.get(member, 0) < need:
                    return False
            eqns = view_equations(
                inp.measurements, inp.public_constraints, group.members, True, withheld
            )
            for combo in inp.protected_combos:
                values, feasible = brute_force_determined(
                    variable_names, eqns, combo, inp.prime
                )
                if feasible > 0 and len(values) == 1:
                    return False
        return True

    best, best_cost = None, None
    for mask in range(1 << len(proposed_idx)):
        withheld = frozenset(
            proposed_idx[j] for j in range(len(proposed_idx)) if mask & (1 << j)
        )
        if not safe(withheld):
            continue
        cost = sum(inp.measurements[i].cost for i in withheld)
        key = tuple(sorted(withheld))
        if best_cost is None or cost < best_cost or (cost == best_cost and key < best):
            best, best_cost = key, cost
    return best, best_cost


class FuzzTest(unittest.TestCase):
    def test_random_scenarios_against_brute_force(self):
        rng = random.Random(20261201)
        trials = 100
        mismatches = []
        for trial in range(trials):
            p = rng.choice((2, 3))
            n_cols = rng.randint(1, 3)
            cols = tuple(f"c{i}" for i in range(n_cols))
            n_masks = rng.randint(0, 1)
            masks = [mask_var("b1", f"r{i}") for i in range(n_masks)]
            all_vars = cols + tuple(masks)

            # 随机公开约束（只用业务列）
            constraints = []
            for _ in range(rng.randint(0, 1)):
                terms = {
                    c: rng.randrange(p)
                    for c in cols
                    if rng.random() < 0.6
                }
                if terms:
                    constraints.append(LinEqn(terms, rng.randrange(p)))

            # 随机测量式：先造 seen 再造 proposed，保证至少一条
            measurements = []
            n_seen = rng.randint(0, 2)
            n_prop = rng.randint(0, 4)
            if n_seen + n_prop == 0:
                n_prop = 1
            for k in range(n_seen + n_prop):
                tag = "seen" if k < n_seen else "proposed"
                terms = {
                    v: rng.randrange(1, p)
                    for v in all_vars
                    if rng.random() < 0.55
                }
                if not terms:
                    terms = {rng.choice(cols): 1}
                m = Measurement(
                    eqn=LinEqn(terms, rng.randrange(p)),
                    receivers=(rng.choice(("A", "B")),),
                    batch_id="b1" if masks else "",
                    release_tag=tag,
                    cost=rng.randint(1, 3),
                )
                measurements.append(m)

            # 保证每个合并组成员都至少收到一条测量式
            receivers_seen = {r for m in measurements for r in m.receivers}
            members = tuple(rng.choice((("A",), ("B",), ("A", "B"))))
            members = tuple(m for m in members if m in receivers_seen) or (
                next(iter(receivers_seen)),
            )
            quota = {}
            if rng.random() < 0.4:
                quota = {m: rng.randint(0, 2) for m in members}
            group = MergeGroup(f"g{trial}", members, quota)

            combo_kind = rng.choice(("column", "form"))
            if combo_kind == "column":
                pick = rng.sample(list(cols), rng.randint(1, min(2, len(cols))))
                combo = ProtectedCombo.of_columns("secret", pick)
            else:
                forms = []
                for _ in range(rng.randint(1, 2)):
                    form = {c: rng.randrange(1, p) for c in cols if rng.random() < 0.7}
                    if not form:
                        form = {cols[0]: 1}
                    forms.append(form)
                combo = ProtectedCombo.of_forms("secret", forms)

            inp = GateInput(
                prime=p,
                columns=cols,
                public_constraints=tuple(constraints),
                measurements=tuple(measurements),
                protected_combos=(combo,),
                merge_groups=(group,),
            )
            gate = ReleaseGate(inp)
            result = gate.evaluate()
            report = result.group_reports[0]

            # 预言机 1：追加前/后的确定性。
            # 准入库语义：determined 只看形式向量是否落行空间，与视图是否矛盾无关；
            # 矛盾视图（feasible=0）下 determined 仍按行空间判定，但不提供 witness。
            for include_prop, verdicts in (
                (False, report.before_append),
                (True, report.after_append),
            ):
                eqns = view_equations(
                    inp.measurements, inp.public_constraints, members, include_prop
                )
                values, feasible = brute_force_determined(
                    gate.variable_names, eqns, combo, p
                )
                if feasible == 0:
                    # 矛盾视图：用独立的行空间秩检查（对形式向量做增广消元）
                    from cleanroom_gate.linalg import rank
                    mat = [
                        [sum(coeff * (1 if v == name else 0)
                             for name, coeff in eqn.terms.items()) % p
                         for v in gate.variable_names]
                        for _, eqn in eqns
                    ]
                    form_vecs = [
                        [form.get(v, 0) % p for v in gate.variable_names]
                        for form in (
                            [{c: 1} for c in combo.columns]
                            if combo.columns else [dict(f) for f in combo.forms]
                        )
                    ]
                    oracle_det = all(
                        rank(mat + [fv], p) == rank(mat, p) for fv in form_vecs
                    )
                else:
                    oracle_det = len(values) == 1
                if verdicts[0].determined != oracle_det:
                    mismatches.append(
                        f"trial {trial} determination mismatch "
                        f"(prop={include_prop}, feasible={feasible}, values={values})"
                    )
                # 有 witness 时独立验证两套赋值
                w = verdicts[0].witness
                if w is not None:
                    if feasible == 0:
                        mismatches.append(f"trial {trial} witness on inconsistent view")
                        continue
                    for assignment in (w.assignment_a, w.assignment_b):
                        if not all(satisfies(assignment, e, p) for _, e in eqns):
                            mismatches.append(f"trial {trial} witness violates view")
                    if w.protected_value_a == w.protected_value_b:
                        mismatches.append(f"trial {trial} witness does not distinguish")
                elif feasible > 0 and not verdicts[0].determined:
                    mismatches.append(f"trial {trial} missing witness on feasible safe view")

            # 预言机 2：一致性（完整追加后视图可行 <=> 准入库未报矛盾）
            eqns_all = view_equations(
                inp.measurements, inp.public_constraints, members, True
            )
            _, feasible_all = brute_force_determined(
                gate.variable_names, eqns_all, combo, p
            )
            gate_says_inconsistent = bool(result.inconsistent_views)
            if (feasible_all == 0) != gate_says_inconsistent:
                mismatches.append(f"trial {trial} consistency mismatch")

            # 预言机 3：隔离方案（仅在一致且本轮新增泄露时比对；
            # 历史已泄露但本轮无新增时，准入库放行且不隔离，属设计行为）
            new_leak = any(
                after.determined and not before.determined
                for before, after in zip(report.before_append, report.after_append)
            )
            if result.feasible and new_leak:
                best, best_cost = brute_force_isolation(inp, gate.variable_names)
                isolated_ids = {id(m) for m in result.isolated}
                got = tuple(sorted(
                    i for i, m in enumerate(measurements) if id(m) in isolated_ids
                ))
                if best is None:
                    if result.admitted or result.feasible:
                        mismatches.append(f"trial {trial} expected infeasible isolation")
                else:
                    if got != best or result.isolation_cost != best_cost:
                        mismatches.append(
                            f"trial {trial} isolation mismatch got={got} oracle={best} "
                            f"cost got={result.isolation_cost} oracle={best_cost}"
                        )
                    # 撤回结果必须确实让视图安全
                    withheld = frozenset(got)
                    safe_eqns = view_equations(
                        inp.measurements, inp.public_constraints, members, True, withheld
                    )
                    values, feasible = brute_force_determined(
                        gate.variable_names, safe_eqns, combo, p
                    )
                    if feasible > 0 and len(values) == 1:
                        mismatches.append(f"trial {trial} mitigated view still leaks")
            elif result.feasible and not new_leak:
                # 无新增泄露时必须放行且不产生隔离
                if not result.admitted or result.isolated:
                    mismatches.append(
                        f"trial {trial} no new leak but gate rejected/isolated"
                    )

        self.assertEqual(mismatches, [])


if __name__ == "__main__":
    unittest.main()
