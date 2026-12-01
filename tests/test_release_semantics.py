"""Release/ownership semantics and independent plan validation.

The production planner always emits validator-clean plans; these tests also
hand-build schedules to prove the validator catches a release violation
(an old-level instance consumed after its releasing transform) and accepts the
canonical interleaving where the old branch is computed before release.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from privacy_precheck import precheck, validate_plan
from privacy_precheck.model import Bound, Plan, Step

import fixtures as fx


def make_step(seq, kind, node, consumed=(), created=(), rule_id=None,
              cost=0.0, transform=False, level=0, exp=0, v=0.0, e=0.0):
    return Step(
        seq=seq, kind=kind, node=node, consumed=tuple(consumed),
        created=tuple(created), rule_id=rule_id, cost=cost,
        transform=transform, level=level, scale_exp=exp,
        value_bound=v, error_bound=e,
    )


def natural_shared_fork_plan() -> Plan:
    """Hand-written legal interleaving: branch_a uses x at level 3 BEFORE the
    d32 transform releases instance 0; branch_b uses the new level-2 instance 4."""
    steps = [
        make_step(0, "input", "x", created=(0,), level=3, exp=10, v=2.0, e=0.005),
        make_step(1, "input", "y", created=(1,), level=3, exp=10, v=1.0, e=0.005),
        make_step(2, "input", "z", created=(2,), level=2, exp=10, v=1.0, e=0.005),
        make_step(3, "compute_add", "branch_a", consumed=(0, 1), created=(3,),
                  level=3, exp=10, v=3.0, e=0.01),
        make_step(4, "transform_down", "x", consumed=(0,), created=(4,),
                  rule_id="d32", cost=4.0, transform=True,
                  level=2, exp=10, v=2.0, e=0.005),
        make_step(5, "compute_add", "branch_b", consumed=(4, 2), created=(5,),
                  level=2, exp=10, v=3.0, e=0.01),
    ]
    return Plan(
        cost=4.0, transform_count=1, steps=steps,
        output_bounds={
            "branch_a": Bound("branch_a", 3, 10, 3.0, 0.01, ("x", "y")),
            "branch_b": Bound("branch_b", 2, 10, 3.0, 0.01, ("x", "z")),
        },
        node_bounds={}, rules_used={"d32": 1},
    )


class TestReleaseRuleValidator(unittest.TestCase):
    def test_natural_interleaving_is_valid(self):
        req = fx.shared_fork_request()
        errors = validate_plan(req, natural_shared_fork_plan())
        self.assertEqual(errors, [], msg="\n".join(errors))

    def test_use_after_release_is_rejected(self):
        req = fx.shared_fork_request()
        plan = natural_shared_fork_plan()
        # Move the releasing transform before branch_a's compute and point
        # branch_a at the released uid 0.
        bad_steps = [
            plan.steps[0], plan.steps[1], plan.steps[2],
            plan.steps[4],  # transform d32 releases uid 0 (seq reassigned below)
            make_step(4, "compute_add", "branch_a", consumed=(0, 1), created=(3,),
                      level=3, exp=10, v=3.0, e=0.01),
            plan.steps[5],
        ]
        for i, s in enumerate(bad_steps):
            s.seq = i
        bad = Plan(
            cost=4.0, transform_count=1, steps=bad_steps,
            output_bounds=plan.output_bounds, node_bounds={},
            rules_used={"d32": 1},
        )
        errors = validate_plan(req, bad)
        self.assertTrue(errors, "expected validator errors for use-after-release")
        self.assertTrue(
            any("release rule violation" in e for e in errors),
            msg=f"expected release violation among: {errors}",
        )

    def test_transform_of_already_released_instance_rejected(self):
        req = fx.shared_fork_request()
        steps = [
            make_step(0, "input", "x", created=(0,), level=3, exp=10, v=2.0, e=0.005),
            make_step(1, "input", "y", created=(1,), level=3, exp=10, v=1.0, e=0.005),
            make_step(2, "input", "z", created=(2,), level=2, exp=10, v=1.0, e=0.005),
            make_step(3, "transform_down", "x", consumed=(0,), created=(4,),
                      rule_id="d32", cost=4.0, transform=True,
                      level=2, exp=10, v=2.0, e=0.005),
            # Second transform wrongly consumes the already released uid 0.
            make_step(4, "transform_down", "x", consumed=(0,), created=(6,),
                      rule_id="d32", cost=4.0, transform=True,
                      level=2, exp=10, v=2.0, e=0.005),
            make_step(5, "compute_add", "branch_b", consumed=(4, 2), created=(5,),
                      level=2, exp=10, v=3.0, e=0.01),
        ]
        plan = Plan(cost=8.0, transform_count=2, steps=steps,
                    output_bounds={
                        "branch_b": Bound("branch_b", 2, 10, 3.0, 0.01, ("x", "z")),
                    }, node_bounds={}, rules_used={"d32": 2})
        errors = validate_plan(req, plan)
        self.assertTrue(any("already released" in e for e in errors), msg=errors)

    def test_add_wrong_alignment_rejected(self):
        req = fx.basic_add_request()
        plan = natural_shared_fork_plan()  # unrelated graph; rebuild minimal
        steps = [
            make_step(0, "input", "a", created=(0,), level=3, exp=10, v=2.0, e=0.01),
            make_step(1, "input", "b", created=(1,), level=2, exp=10, v=1.5, e=0.02),
            make_step(2, "compute_add", "sum", consumed=(0, 1), created=(2,),
                      level=3, exp=10, v=3.5, e=0.03),
        ]
        p = Plan(cost=0.0, transform_count=0, steps=steps,
                 output_bounds={"sum": Bound("sum", 3, 10, 3.5, 0.03, ("a", "b"))},
                 node_bounds={})
        errors = validate_plan(req, p)
        self.assertTrue(any("not same level/scale" in e for e in errors), msg=errors)

    def test_planner_plans_all_validate_under_independent_call(self):
        for builder in (fx.basic_add_request, fx.shared_fork_request,
                        fx.reuse_same_key_request, fx.fork_branches_request,
                        fx.mul_rounding_request, fx.ten_node_request):
            req = builder()
            res = precheck(req)
            self.assertTrue(res.feasible, msg=res.failure)
            errors = validate_plan(req, res.plan)
            self.assertEqual(errors, [], msg=f"{builder.__name__}: {errors}")


if __name__ == "__main__":
    unittest.main()
