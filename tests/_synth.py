"""测试共享的合成数据工厂（不以 test_ 开头，不会被 unittest 收集）。"""

from __future__ import annotations

from deid import (
    AssignmentRequest,
    ChecksumRule,
    NumberPlan,
    Segment,
    TableRecord,
)


def mini_plan() -> NumberPlan:
    """4 位迷你规划：每号段仅 1 个自由位，便于穷举交叉验证。

    结构：位置 0 为号段前缀（1/2），位置 1 为自由位，
    位置 2 为校验 B（3*d1 mod 10），位置 3 为校验 A
    （(7*d1 + 5*d2) mod 10，依赖 B）。每号段恰好 10 个合法号码。
    """
    return NumberPlan(
        length=4,
        segments=(
            Segment(code="M1", prefix="1", length=4),
            Segment(code="M2", prefix="2", length=4),
        ),
        checksum_rules=(
            ChecksumRule(
                name="A",
                check_position=3,
                weights=(7, 5),
                positions=(1, 2),
                modulus=10,
            ),
            ChecksumRule(
                name="B",
                check_position=2,
                weights=(3,),
                positions=(1,),
                modulus=10,
            ),
        ),
    )


def records(person_tables: dict[str, list[str]]) -> tuple[TableRecord, ...]:
    return tuple(
        TableRecord(table=table, person_id=person)
        for person, tables in person_tables.items()
        for table in tables
    )


def make_request(
    person_tables: dict[str, list[str]],
    plan: NumberPlan,
    **kwargs: object,
) -> AssignmentRequest:
    return AssignmentRequest(records=records(person_tables), plan=plan, **kwargs)


def assert_valid_assignment(testcase, result, request, plan):
    """通用断言：全覆盖、互异、结构合法、号段路由合规。"""
    persons = sorted({r.person_id for r in request.records})
    testcase.assertEqual(sorted(result.mapping), persons)
    numbers = list(result.mapping.values())
    testcase.assertEqual(len(set(numbers)), len(numbers))
    # 内部样本任何情况下都不可使用；活动签出中仅“他人旧号”构成阻塞，
    # 本人保留的旧映射允许继续占用其历史假名。
    retained = result.retained
    foreign_active = {
        c.pseudonym
        for c in request.checkouts
        if c.active and c.person_id not in retained
    }
    blocked = set(request.internal_samples) | foreign_active
    routing = request.allowed_segments or {}
    person_tables: dict[str, set[str]] = {}
    for r in request.records:
        person_tables.setdefault(r.person_id, set()).add(r.table)
    for person, number in result.mapping.items():
        testcase.assertTrue(
            plan.segment_of(number) is not None,
            f"{person} 的假名 {number} 不属于任何号段",
        )
        from deid import is_structurally_valid

        testcase.assertTrue(
            is_structurally_valid(number, plan),
            f"{person} 的假名 {number} 未通过结构/校验位检查",
        )
        testcase.assertNotIn(number, blocked)
        allowed_codes = set()
        for table in person_tables[person]:
            if table in routing:
                allowed_codes.update(routing[table])
        if allowed_codes:
            testcase.assertIn(plan.segment_of(number).code, allowed_codes)
