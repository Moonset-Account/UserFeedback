"""Worst-case interval bound propagation.

Every quantity is described by two bounds in plaintext units:

* ``value_bound V`` with ``|x| <= V``;
* ``error_bound E`` with ``|x_hat - x| <= E`` for the represented value.

The propagation rules are the standard interval / error-arithmetic rules:

* addition: ``V = V1 + V2``, ``E = E1 + E2``;
* multiplication: ``V = V1 * V2`` and
  ``E = E1*V2 + V1*E2 + E1*E2`` (the cross term keeps the bound valid when the
  same shared representation feeds both ports);
* a rounding event at scale exponent ``e`` with half-unit ``h`` adds
  ``h / scale_base**e`` to the error bound.

All functions are pure so they can be reused by the search and the independent
plan validator.
"""

from __future__ import annotations

import math
from typing import Any, Mapping

from .model import PrecheckRequest, NodeSpec


def add_bounds(v1: float, e1: float, v2: float, e2: float) -> tuple[float, float]:
    """Propagate bounds through addition."""
    return v1 + v2, e1 + e2


def mul_bounds(v1: float, e1: float, v2: float, e2: float) -> tuple[float, float]:
    """Propagate bounds through multiplication including the E1*E2 term."""
    v_out = v1 * v2
    e_out = e1 * v2 + v1 * e2 + e1 * e2
    return v_out, e_out


def rounding_addition(scale_base: int, exp: int, round_half: float | None) -> float:
    """Rounding error bound introduced by quantisation at exponent ``exp``."""
    if round_half is None or round_half == 0.0:
        return 0.0
    return float(round_half) / (float(scale_base) ** exp)


def close_enough(a: float, b: float, rel_tol: float = 1e-9, abs_tol: float = 1e-12) -> bool:
    """Float comparison used by the plan validator."""
    return math.isclose(a, b, rel_tol=rel_tol, abs_tol=abs_tol)


# ---------------------------------------------------------------------------
# Request / graph validation
# ---------------------------------------------------------------------------

MAX_NODES = 10


def validate_request(req: PrecheckRequest) -> list[str]:
    """Return a list of structural/semantic validation errors (empty = ok)."""
    errors: list[str] = []
    graph = req.graph
    nodes = graph.nodes

    if len(nodes) == 0:
        errors.append("graph has no nodes")
    if len(nodes) > MAX_NODES:
        errors.append(f"graph has {len(nodes)} nodes; limit is {MAX_NODES}")

    ids = [n.id for n in nodes]
    if len(set(ids)) != len(ids):
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        errors.append(f"duplicate node ids: {dupes}")

    by_id = graph.node_map()

    for n in nodes:
        if n.kind not in ("input", "add", "mul"):
            errors.append(f"node {n.id!r}: unknown kind {n.kind!r}")
            continue
        if n.kind == "input":
            if n.ciphertext is None:
                errors.append(f"input node {n.id!r} missing ciphertext parameters")
            else:
                c = n.ciphertext
                if c.level < 0:
                    errors.append(f"input {n.id!r}: negative initial level {c.level}")
                if not math.isfinite(c.abs_value) or c.abs_value < 0:
                    errors.append(f"input {n.id!r}: abs_value must be finite and >= 0")
                if not math.isfinite(c.error_bound) or c.error_bound < 0:
                    errors.append(f"input {n.id!r}: error_bound must be finite and >= 0")
                if not isinstance(c.scale_exp, int):
                    errors.append(f"input {n.id!r}: scale_exp must be an integer")
        else:
            if len(n.inputs) != 2:
                errors.append(
                    f"{n.kind} node {n.id!r} must have exactly 2 inputs, got {len(n.inputs)}"
                )
            for p in n.inputs:
                if p not in by_id:
                    errors.append(f"node {n.id!r} references unknown input {p!r}")
                elif by_id[p].kind == n.kind and n.kind == "input":
                    pass

    for out in graph.outputs:
        if out not in by_id:
            errors.append(f"output {out!r} is not a graph node")
    if len(graph.outputs) == 0:
        errors.append("no designated outputs")

    # DAG / cycle check (only when references resolve enough to walk).
    if not any("unknown input" in e for e in errors):
        state: dict[str, int] = {}

        def visit(nid: str, stack: list[str]) -> None:
            st = state.get(nid, 0)
            if st == 1:
                return
            if st == 2:
                errors.append(f"cycle in graph involving {' -> '.join(stack + [nid])}")
                return
            state[nid] = 2
            for p in by_id[nid].inputs:
                visit(p, stack + [nid])
            state[nid] = 1

        for n in nodes:
            visit(n.id, [])

    rules = req.rules
    if rules.scale_base <= 0:
        errors.append(f"rules.scale_base must be positive, got {rules.scale_base}")
    if rules.mul_level_mode not in ("min", "max", "left", "right"):
        errors.append(f"invalid mul_level_mode {rules.mul_level_mode!r}")
    for r in rules.down_rules:
        if r.from_level <= r.to_level:
            errors.append(
                f"down rule {r.id!r}: to_level={r.to_level} must be strictly below "
                f"from_level={r.from_level} (level-down is one-way)"
            )
        if r.cost < 0 or not math.isfinite(r.cost):
            errors.append(f"down rule {r.id!r}: cost must be finite and >= 0")
        if r.error_factor < 0:
            errors.append(f"down rule {r.id!r}: error_factor must be >= 0")
    for r in rules.scale_rules:
        if r.cost < 0 or not math.isfinite(r.cost):
            errors.append(f"scale rule {r.id!r}: cost must be finite and >= 0")
        if r.error_factor < 0:
            errors.append(f"scale rule {r.id!r}: error_factor must be >= 0")
    rule_ids = [r.id for r in (*rules.down_rules, *rules.scale_rules)]
    if len(set(rule_ids)) != len(rule_ids):
        errors.append(f"duplicate rule ids: {sorted({r for r in rule_ids if rule_ids.count(r) > 1})}")

    if req.tolerance is not None and not isinstance(req.tolerance, (int, float)):
        tol_map = req.tolerance
        if isinstance(tol_map, Mapping):
            for o, t in tol_map.items():
                if t is None or t < 0 or not math.isfinite(float(t)):
                    errors.append(f"tolerance for output {o!r} must be finite and >= 0")
        else:
            errors.append("tolerance must be a number or a mapping of output id -> number")
    if req.min_output_level is not None and req.min_output_level < 0:
        errors.append("min_output_level must be >= 0")
    if req.max_chain < 1 or req.max_steps < 1 or req.max_expansions < 1:
        errors.append("search limits must all be positive")

    return errors


def graph_node_summary(req: PrecheckRequest) -> dict[str, Any]:
    """Small helper used by CLI/reports."""
    return {
        "node_count": len(req.graph.nodes),
        "outputs": list(req.graph.outputs),
        "input_nodes": [n.id for n in req.graph.nodes if n.kind == "input"],
        "add_nodes": [n.id for n in req.graph.nodes if n.kind == "add"],
        "mul_nodes": [n.id for n in req.graph.nodes if n.kind == "mul"],
    }
