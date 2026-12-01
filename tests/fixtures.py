"""Synthetic request builders shared by the test modules.

All numbers are simple powers of two / decimals so hand-computed bounds are
exact or near-exact.  These are local synthetic data only.
"""

from __future__ import annotations

from typing import Any

from privacy_precheck.model import (
    CiphertextSpec,
    DownRule,
    GraphSpec,
    NodeSpec,
    PrecheckRequest,
    Ruleset,
    ScaleRule,
)


def ct(id_: str, level: int, exp: int, value: float, err: float,
       name: str | None = None) -> NodeSpec:
    return NodeSpec(
        id=id_, kind="input", inputs=(),
        ciphertext=CiphertextSpec(id=id_, level=level, scale_exp=exp,
                                  abs_value=value, error_bound=err, name=name),
    )


def add(id_: str, a: str, b: str) -> NodeSpec:
    return NodeSpec(id=id_, kind="add", inputs=(a, b))


def mul(id_: str, a: str, b: str) -> NodeSpec:
    return NodeSpec(id=id_, kind="mul", inputs=(a, b))


def rules(down=(), scale=(), **kw) -> Ruleset:
    return Ruleset(
        down_rules=tuple(down),
        scale_rules=tuple(scale),
        **kw,
    )


def down(id_: str, fl: int, tl: int, cost: float, **kw) -> DownRule:
    return DownRule(id=id_, from_level=fl, to_level=tl, cost=cost, **kw)


def scale(id_: str, at_level: int, to_exp: int, cost: float,
          from_exp: int | None = None, round_half: float | None = 0.5, **kw) -> ScaleRule:
    return ScaleRule(id=id_, at_level=at_level, to_exp=to_exp, cost=cost,
                     from_exp=from_exp, round_half=round_half, **kw)


def request(nodes, outputs, ruleset: Ruleset, tolerance=None, **kw) -> PrecheckRequest:
    return PrecheckRequest(
        graph=GraphSpec(nodes=tuple(nodes), outputs=tuple(outputs)),
        rules=ruleset,
        tolerance=tolerance,
        **kw,
    )


# --- Canonical scenarios ---------------------------------------------------

def basic_add_request(tol=0.05) -> PrecheckRequest:
    return request(
        [ct("a", 3, 10, 2.0, 0.01), ct("b", 3, 10, 1.5, 0.02),
         add("sum", "a", "b")],
        ["sum"],
        rules([down("d32", 3, 2, 5.0)], [scale("s10_9", 3, 9, 1.0, from_exp=10)]),
        tolerance={"sum": tol},
    )


def shared_fork_request(tol=0.05) -> PrecheckRequest:
    """Shared x at level 3 feeds branch_a at (3,10) and branch_b at (2,10)."""
    return request(
        [ct("x", 3, 10, 2.0, 0.005),
         ct("y", 3, 10, 1.0, 0.005),
         ct("z", 2, 10, 1.0, 0.005),
         add("branch_a", "x", "y"),
         add("branch_b", "x", "z")],
        ["branch_a", "branch_b"],
        rules([down("d32", 3, 2, 4.0)]),
        tolerance={"branch_a": tol, "branch_b": tol},
    )


def reuse_same_key_request(tol=0.05) -> PrecheckRequest:
    """Two outputs both need x at (2,10); one transform must serve both."""
    return request(
        [ct("x", 3, 10, 2.0, 0.005),
         ct("y", 2, 10, 1.0, 0.005),
         ct("z", 2, 10, 1.0, 0.005),
         add("out1", "x", "y"),
         add("out2", "x", "z")],
        ["out1", "out2"],
        rules([down("d32", 3, 2, 4.0)]),
        tolerance={"out1": tol, "out2": tol},
    )


def fork_branches_request(tol=0.05) -> PrecheckRequest:
    """Shared x needs two different first-hop transforms."""
    return request(
        [ct("x", 3, 10, 2.0, 0.005),
         ct("y", 2, 10, 1.0, 0.005),
         ct("w", 3, 9, 1.0, 0.005),
         add("branch_a", "x", "y"),
         add("branch_b", "x", "w")],
        ["branch_a", "branch_b"],
        rules([down("d32", 3, 2, 4.0)],
              [scale("s10_9", 3, 9, 1.0, from_exp=10, round_half=0.0)]),
        tolerance={"branch_a": tol, "branch_b": tol},
    )


def mul_rounding_request(tol=0.01) -> PrecheckRequest:
    return request(
        [ct("a", 2, 8, 2.0, 0.001), ct("b", 2, 8, 3.0, 0.002),
         mul("prod", "a", "b")],
        ["prod"],
        rules(scale=[scale("s16_12", 2, 12, 2.0, from_exp=16)]),
        tolerance={"prod": tol},
    )


def infeasible_precision_request() -> PrecheckRequest:
    return request(
        [ct("a", 3, 10, 2.0, 0.01), ct("b", 3, 10, 1.5, 0.02),
         add("sum", "a", "b")],
        ["sum"],
        rules([down("d32", 3, 2, 5.0)],
              [scale("s10_9", 3, 9, 1.0, from_exp=10)]),
        tolerance={"sum": 0.001},
    )


def infeasible_alignment_request() -> PrecheckRequest:
    return request(
        [ct("x", 3, 10, 2.0, 0.01), ct("z", 1, 10, 1.0, 0.01),
         add("aligned_add", "x", "z")],
        ["aligned_add"],
        rules([down("d32", 3, 2, 4.0)]),
        tolerance={"aligned_add": 1.0},
    )


def ten_node_request(tol_a2=0.02, tol_a3=0.01, tol_a4=0.01) -> PrecheckRequest:
    return request(
        [ct("in1", 4, 12, 2.0, 0.001),
         ct("in2", 4, 12, 3.0, 0.001),
         ct("in3", 3, 12, 1.0, 0.001),
         ct("in4", 4, 10, 1.0, 0.001),
         ct("in5", 3, 10, 1.0, 0.001),
         add("a1", "in1", "in2"),
         mul("m1", "a1", "in1"),
         add("a2", "m1", "in3"),
         add("a3", "a1", "in4"),
         add("a4", "in4", "in5")],
        ["a2", "a3", "a4"],
        rules(
            down=[down("d43", 4, 3, 3.0), down("d32", 3, 2, 3.0)],
            scale=[scale("s24_12_l4", 4, 12, 2.0, from_exp=24),
                   scale("s24_12_l3", 3, 12, 2.0, from_exp=24),
                   scale("s12_10_l4", 4, 10, 1.0, from_exp=12)],
        ),
        tolerance={"a2": tol_a2, "a3": tol_a3, "a4": tol_a4},
    )


def root_dir() -> str:
    import os
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_example(name: str) -> dict[str, Any]:
    import json
    import os
    path = os.path.join(root_dir(), "examples", name)
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)
