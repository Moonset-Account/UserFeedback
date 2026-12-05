"""A compact, fully synthetic two-plan comparison used by the CLI, examples
and the test-suite golden values.

The numbers below are hand-derived (all probabilities are exact rationals)
and are asserted in ``tests/test_demo_golden.py`` against both engines.

Environment (ten-minute horizon, roles are the Chinese labels from the
statement):

* A 陈甲 can serve 主责; response delay ``{1: 1/2, 3: 1/2}``;
  its calls are blocked by shared switch ``S_A`` (fault prob ``1/5``).
* C 赵丙 can serve 主责 (backup); delay deterministic 0; switch ``S_C``
  fault prob ``1/4``.
* B 李乙 can serve 独立复核; delay ``{0: 1/3, 2: 2/3}``; switch ``S_B``
  fault prob ``1/4``.  Its delay-2 receipt lands exactly on the minute-2
  escalation and is therefore processed first (tie rule).
* D 周丁 can serve 独立复核 (backup); delay ``{1: 1/2, 3: 1/2}``;
  switch ``S_D`` fault prob ``1/3``.

方案甲 calls A and B at minute 0 and escalates to C / D at minute 2 only
when the corresponding person has no receipt by then.

方案乙 calls A at 0, escalates to C at minute 1, calls B at minute 3 and
escalates to D at minute 5 (the minute-5 B receipt is a same-minute
receipt/escalation tie that suppresses D).
"""

from __future__ import annotations

from .engine import Comparison, compare_plans
from .io import spec_from_dict

DEMO_SPEC: dict = {
    "horizon": 10,
    "required_roles": ["主责", "独立复核"],
    "members": {
        "A": ["主责"],
        "C": ["主责"],
        "B": ["独立复核"],
        "D": ["独立复核"],
    },
    "delays": {
        "A": {"1": "1/2", "3": "1/2"},
        "C": {"0": "1"},
        "B": {"0": "1/3", "2": "2/3"},
        "D": {"1": "1/2", "3": "1/2"},
    },
    "switches": [
        {"id": "S_A", "fault_probability": "1/5", "affects": [["*", "A"]]},
        {"id": "S_C", "fault_probability": "1/4", "affects": [["*", "C"]]},
        {"id": "S_B", "fault_probability": "1/4", "affects": [["*", "B"]]},
        {"id": "S_D", "fault_probability": "1/3", "affects": [["*", "D"]]},
    ],
    "plans": [
        {
            "name": "方案甲-并行早升级",
            "rounds": [
                {"name": "jia-r1", "at": 0, "contacts": ["A", "B"]},
                {
                    "name": "jia-bA",
                    "at": 2,
                    "contacts": ["C"],
                    "backup": {"watch": ["A"]},
                },
                {
                    "name": "jia-bB",
                    "at": 2,
                    "contacts": ["D"],
                    "backup": {"watch": ["B"]},
                },
            ],
        },
        {
            "name": "方案乙-串行错峰",
            "rounds": [
                {"name": "yi-r1", "at": 0, "contacts": ["A"]},
                {
                    "name": "yi-bA",
                    "at": 1,
                    "contacts": ["C"],
                    "backup": {"watch": ["A"]},
                },
                {"name": "yi-r2", "at": 3, "contacts": ["B"]},
                {
                    "name": "yi-bB",
                    "at": 5,
                    "contacts": ["D"],
                    "backup": {"watch": ["B"]},
                },
            ],
        },
    ],
}


def demo_spec():
    return spec_from_dict(DEMO_SPEC)


def demo_comparison(method: str = "dp") -> Comparison:
    spec = demo_spec()
    plan_a = spec.plans["方案甲-并行早升级"]
    plan_b = spec.plans["方案乙-串行错峰"]
    return compare_plans(
        plan_a,
        plan_b,
        members=spec.members,
        delays=spec.delays,
        switches=spec.switches,
        horizon=spec.horizon,
        required_roles=spec.required_roles,
        basis=spec.basis,
        method=method,
        name_a=plan_a.name,
        name_b=plan_b.name,
    )


def demo_text() -> str:
    comp = demo_comparison()
    parts = [
        "合成演示：两套呼叫方案（离线、本地、纯合成数据）",
        "",
        comp.result_a.table(),
        "",
        comp.result_b.table(),
        "",
        comp.table(),
    ]
    return "\n".join(parts)


if __name__ == "__main__":  # pragma: no cover
    print(demo_text())
