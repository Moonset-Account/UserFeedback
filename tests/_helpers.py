"""测试辅助：独立于实现的赋值校验与小规模枚举预言机。"""

from __future__ import annotations

import itertools

from cleanroom_gate.models import LinEqn, Measurement, ProtectedCombo, is_mask_var


def view_equations(
    measurements: tuple[Measurement, ...],
    public_constraints: tuple[LinEqn, ...],
    members: tuple[str, ...],
    include_proposed: bool,
    withheld_indices: frozenset[int] = frozenset(),
):
    """按题目语义独立重建某合并组看到的 (方程, id) 列表。"""
    member_set = set(members)
    eqns = [(f"pub{i}", con) for i, con in enumerate(public_constraints)]
    for i, m in enumerate(measurements):
        if i in withheld_indices:
            continue
        if m.release_tag == "proposed" and not include_proposed:
            continue
        if member_set.isdisjoint(m.receivers):
            continue
        eqns.append((f"m{i}", m.eqn))
    return eqns


def satisfies(assignment: dict[str, int], eqn: LinEqn, p: int) -> bool:
    total = sum(coeff * assignment[name] for name, coeff in eqn.terms.items())
    return total % p == eqn.value % p


def combo_forms(combo: ProtectedCombo) -> list[dict[str, int]]:
    if combo.columns:
        return [{c: 1} for c in combo.columns]
    return [dict(f) for f in combo.forms]


def combo_value(assignment: dict[str, int], combo: ProtectedCombo, p: int):
    return tuple(
        sum(coeff * assignment[name] for name, coeff in form.items()) % p
        for form in combo_forms(combo)
    )


def enumerate_determined(
    variable_names: tuple[str, ...],
    eqns,
    combo: ProtectedCombo,
    p: int,
) -> tuple[bool, int]:
    """穷举 F_p^n（仅小规模使用），返回 (组合是否被唯一确定, 可行赋值数)。"""
    values = set()
    feasible = 0
    for vals in itertools.product(range(p), repeat=len(variable_names)):
        assignment = dict(zip(variable_names, vals))
        if all(satisfies(assignment, eqn, p) for _, eqn in eqns):
            feasible += 1
            values.add(combo_value(assignment, combo, p))
    return (len(values) <= 1 if feasible else True), feasible


def assert_valid_witness(testcase, witness, eqns, combo, p: int):
    """校验 witness 两套赋值都满足视图方程、且受保护结果不同。"""
    testcase.assertIsNotNone(witness)
    for assignment in (witness.assignment_a, witness.assignment_b):
        for _, eqn in eqns:
            testcase.assertTrue(satisfies(assignment, eqn, p))
    testcase.assertNotEqual(witness.protected_value_a, witness.protected_value_b)
    testcase.assertEqual(
        witness.protected_value_a,
        combo_value(witness.assignment_a, combo, p),
    )
    testcase.assertEqual(
        witness.protected_value_b,
        combo_value(witness.assignment_b, combo, p),
    )
    # id 列表与独立重建一致
    testcase.assertEqual(
        witness.view_equation_ids,
        tuple(eid for eid, _ in eqns),
    )


def mask_names(measurements) -> list[str]:
    out, seen = [], set()
    for m in measurements:
        for name in m.eqn.terms:
            if is_mask_var(name) and name not in seen:
                seen.add(name)
                out.append(name)
    return out
