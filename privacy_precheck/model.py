"""Data model for the arithmetic-graph precision prechecker.

The prechecker works with a small, explicit domain language:

* A :class:`NodeSpec` is either a ciphertext leaf (``kind="input"``) or a
  binary ``add`` / ``mul`` node.  The graph is a DAG with at most ten nodes.
* Every ciphertext leaf carries its initial level, scaling exponent
  (scale = ``scale_base ** scale_exp``), absolute value bound and additive
  error upper bound, all in plaintext units.
* :class:`Ruleset` declares the available one-way level-down rules and scale
  rules, each with a cost, plus the exponent/level accumulation rules used by
  multiplication and the rounding constants.
* :class:`PrecheckRequest` bundles graph, rules, designated outputs and the
  published precision tolerances.

All bounds are worst-case interval bounds (triangle inequality / interval
arithmetic).  The implementation uses plain Python ``float``; synthetic
fixtures use powers of two so expected values are exact or near-exact.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Mapping, Sequence


# ---------------------------------------------------------------------------
# Rule / ciphertext specifications
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CiphertextSpec:
    """Initial state of one input ciphertext.

    Attributes:
        id: unique ciphertext/node identifier.
        level: initial HE level (non-negative integer; larger = more remaining).
        scale_exp: exponent ``e`` with scale ``S = scale_base ** e``.
        abs_value: upper bound on the absolute plaintext magnitude, ``|x| <= V``.
        error_bound: upper bound on the additive error in plaintext units.
        name: optional human readable label.
    """

    id: str
    level: int
    scale_exp: int
    abs_value: float
    error_bound: float
    name: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DownRule:
    """A one-way level-down (modulus-switch style) transformation.

    A rule is applicable to a representation whose current level equals
    ``from_level`` and moves it to ``to_level`` (must be strictly smaller).
    The scale exponent is unchanged.  ``error_factor`` multiplies the carried
    error bound; when ``round_half`` is not None a requantisation rounding
    bound ``round_half / scale_base**scale_exp`` is added at the same scale.
    """

    id: str
    from_level: int
    to_level: int
    cost: float
    error_factor: float = 1.0
    round_half: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "DownRule":
        return cls(
            id=str(d["id"]),
            from_level=int(d["from_level"]),
            to_level=int(d["to_level"]),
            cost=float(d["cost"]),
            error_factor=float(d.get("error_factor", 1.0)),
            round_half=(None if d.get("round_half") is None else float(d["round_half"])),
        )


@dataclass(frozen=True)
class ScaleRule:
    """A scaling (rescale / scale-adjustment) transformation at one level.

    Applicable when the representation is at ``at_level`` and (if given) its
    current exponent equals ``from_exp``.  It sets the exponent to
    ``to_exp`` and adds a rounding bound ``round_half / scale_base**to_exp``
    at the *new* scale (default nearest-integer half unit 0.5).
    """

    id: str
    at_level: int
    to_exp: int
    cost: float
    from_exp: int | None = None
    round_half: float | None = 0.5
    error_factor: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "ScaleRule":
        rh = d.get("round_half", 0.5)
        return cls(
            id=str(d["id"]),
            at_level=int(d["at_level"]),
            to_exp=int(d["to_exp"]),
            cost=float(d["cost"]),
            from_exp=(None if d.get("from_exp") is None else int(d["from_exp"])),
            round_half=(None if rh is None else float(rh)),
            error_factor=float(d.get("error_factor", 1.0)),
        )


@dataclass(frozen=True)
class Ruleset:
    """All transformation and accumulation rules available to the planner."""

    scale_base: int = 2
    """Base of the scale exponential (2 for power-of-two CKKS-style scales)."""

    mul_exp_delta: int = 0
    """Constant added to ``e1 + e2`` when accumulating multiplication exponents."""

    mul_exp_map: Mapping[tuple[int, int], int] | None = None
    """Optional explicit ``(e_left, e_right) -> e_out`` accumulation table."""

    mul_level_mode: str = "min"
    """How the multiplication output level is derived: ``min`` (default),
    ``max``, ``left`` or ``right``."""

    mul_round_half: float | None = 0.5
    """Half rounding unit added after multiplication at the accumulated new
    scale (``round_half / scale_base**e_out``).  ``None`` disables it."""

    down_rules: tuple[DownRule, ...] = ()
    scale_rules: tuple[ScaleRule, ...] = ()

    def scale(self, exp: int) -> float:
        return float(self.scale_base ** exp)

    def rounding_bound(self, exp: int, round_half: float | None) -> float:
        if round_half is None or round_half == 0.0:
            return 0.0
        return float(round_half) / self.scale(exp)

    def down_by_id(self, rule_id: str) -> DownRule | None:
        for r in self.down_rules:
            if r.id == rule_id:
                return r
        return None

    def scale_by_id(self, rule_id: str) -> ScaleRule | None:
        for r in self.scale_rules:
            if r.id == rule_id:
                return r
        return None

    def all_rule_ids(self) -> set[str]:
        return {r.id for r in self.down_rules} | {r.id for r in self.scale_rules}

    def to_dict(self) -> dict[str, Any]:
        return {
            "scale_base": self.scale_base,
            "mul_exp_delta": self.mul_exp_delta,
            "mul_exp_map": (
                None
                if self.mul_exp_map is None
                else {f"{a},{b}": e for (a, b), e in self.mul_exp_map.items()}
            ),
            "mul_level_mode": self.mul_level_mode,
            "mul_round_half": self.mul_round_half,
            "down": [r.to_dict() for r in self.down_rules],
            "scale": [r.to_dict() for r in self.scale_rules],
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Ruleset":
        d = d or {}
        down_raw: Sequence[Mapping[str, Any]] = list(d.get("down", ()) or ())
        scale_raw: Sequence[Mapping[str, Any]] = list(d.get("scale", ()) or ())

        # Convenience shape: {"level_rules": {"3": {"down": [...], "scale": [...]}}}
        level_rules = d.get("level_rules")
        if isinstance(level_rules, Mapping):
            for level_key, bucket in level_rules.items():
                if not isinstance(bucket, Mapping):
                    continue
                lvl = int(level_key)
                for r in bucket.get("down", ()) or ():
                    rr = dict(r)
                    rr.setdefault("from_level", lvl)
                    down_raw = (*down_raw, rr)  # type: ignore[assignment]
                for r in bucket.get("scale", ()) or ():
                    rr = dict(r)
                    rr.setdefault("at_level", lvl)
                    scale_raw = (*scale_raw, rr)  # type: ignore[assignment]

        mul_map_raw = d.get("mul_exp_map")
        mul_map: dict[tuple[int, int], int] | None = None
        if isinstance(mul_map_raw, Mapping):
            mul_map = {}
            for key, val in mul_map_raw.items():
                if isinstance(key, str) and "," in key:
                    a, b = key.split(",", 1)
                    mul_map[(int(a), int(b))] = int(val)
                elif isinstance(key, (list, tuple)) and len(key) == 2:
                    mul_map[(int(key[0]), int(key[1]))] = int(val)

        return cls(
            scale_base=int(d.get("scale_base", 2)),
            mul_exp_delta=int(d.get("mul_exp_delta", 0)),
            mul_exp_map=mul_map,
            mul_level_mode=str(d.get("mul_level_mode", "min")),
            mul_round_half=(
                None
                if d.get("mul_round_half", 0.5) is None
                else float(d.get("mul_round_half", 0.5))
            ),
            down_rules=tuple(DownRule.from_dict(r) for r in down_raw),
            scale_rules=tuple(ScaleRule.from_dict(r) for r in scale_raw),
        )


# ---------------------------------------------------------------------------
# Graph
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class NodeSpec:
    """One graph node.

    ``kind="input"`` nodes must carry :attr:`ciphertext` and have empty
    ``inputs``.  ``add``/``mul`` nodes have exactly two input node ids.
    """

    id: str
    kind: str
    inputs: tuple[str, ...] = ()
    ciphertext: CiphertextSpec | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"id": self.id, "kind": self.kind}
        if self.inputs:
            out["inputs"] = list(self.inputs)
        if self.ciphertext is not None:
            out.update(self.ciphertext.to_dict())
        return out

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "NodeSpec":
        kind = str(d["kind"])
        inputs = tuple(str(x) for x in d.get("inputs", ()) or ())
        ct = None
        if kind == "input":
            ct = CiphertextSpec(
                id=str(d.get("id")),
                level=int(d["level"]),
                scale_exp=int(d["scale_exp"]),
                abs_value=float(d["abs_value"]),
                error_bound=float(d["error_bound"]),
                name=(None if d.get("name") is None else str(d["name"])),
            )
        return cls(id=str(d["id"]), kind=kind, inputs=inputs, ciphertext=ct)


@dataclass(frozen=True)
class GraphSpec:
    nodes: tuple[NodeSpec, ...]
    outputs: tuple[str, ...]

    def node_map(self) -> dict[str, NodeSpec]:
        return {n.id: n for n in self.nodes}

    def topo_order(self) -> list[NodeSpec]:
        """Return nodes in topological order (inputs first).

        Raises ``ValueError`` if the graph contains a cycle or a dangling
        reference; :func:`validate_request` is the structured entry point.
        """
        by_id = self.node_map()
        visited: dict[str, int] = {}  # 0=visiting, 1=done
        order: list[NodeSpec] = []

        def visit(nid: str) -> None:
            if nid not in by_id:
                raise ValueError(f"unknown node reference: {nid}")
            state = visited.get(nid, 0)
            if state == 1:
                return
            if state == 0 and nid in visited:
                raise ValueError(f"cycle detected at node {nid}")
            visited[nid] = 0
            for p in by_id[nid].inputs:
                visit(p)
            visited[nid] = 1
            order.append(by_id[nid])

        for n in self.nodes:
            visit(n.id)
        return order

    def to_dict(self) -> dict[str, Any]:
        return {
            "nodes": [n.to_dict() for n in self.nodes],
            "outputs": list(self.outputs),
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "GraphSpec":
        nodes = tuple(NodeSpec.from_dict(n) for n in d.get("nodes", ()))
        outputs = tuple(str(o) for o in d.get("outputs", ()))
        return cls(nodes=nodes, outputs=outputs)


# ---------------------------------------------------------------------------
# Request / result structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PrecheckRequest:
    """A complete precheck request."""

    graph: GraphSpec
    rules: Ruleset
    tolerance: Mapping[str, float] | float | None = None
    """Published precision: a global error bound applied to every output, or a
    mapping ``output_id -> max_error``.  ``None`` means no precision gate
    (only existence of a legal plan is checked)."""

    min_output_level: int | None = None
    """Optional floor: every chosen output representation must sit at level
    >= this value."""

    max_chain: int = 40
    """Maximum number of transforms along one representation lineage."""

    max_steps: int = 800
    """Maximum number of plan steps explored along one search path."""

    max_expansions: int = 300_000
    """Safety cap on Dijkstra state expansions."""

    def tolerance_for(self, output_id: str) -> float | None:
        if self.tolerance is None:
            return None
        if isinstance(self.tolerance, Mapping):
            if output_id in self.tolerance:
                return float(self.tolerance[output_id])
            return None
        return float(self.tolerance)

    def to_dict(self) -> dict[str, Any]:
        tol: Any
        if self.tolerance is None:
            tol = None
        elif isinstance(self.tolerance, Mapping):
            tol = {k: float(v) for k, v in self.tolerance.items()}
        else:
            tol = float(self.tolerance)
        return {
            "graph": self.graph.to_dict(),
            "rules": self.rules.to_dict(),
            "tolerance": tol,
            "min_output_level": self.min_output_level,
            "max_chain": self.max_chain,
            "max_steps": self.max_steps,
            "max_expansions": self.max_expansions,
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "PrecheckRequest":
        d = d or {}
        graph_d = d.get("graph")
        if graph_d is None:
            # Allow a flat shape: {"nodes": [...], "outputs": [...], "rules": {...}}
            graph_d = {"nodes": d.get("nodes", ()), "outputs": d.get("outputs", ())}
        rules_d = d.get("rules")
        if rules_d is None:
            rules_d = {k: d[k] for k in ("down", "scale", "level_rules",
                                         "scale_base", "mul_exp_delta",
                                         "mul_exp_map", "mul_level_mode",
                                         "mul_round_half") if k in d}
        return cls(
            graph=GraphSpec.from_dict(graph_d),
            rules=Ruleset.from_dict(rules_d or {}),
            tolerance=d.get("tolerance"),
            min_output_level=(
                None if d.get("min_output_level") is None
                else int(d["min_output_level"])
            ),
            max_chain=int(d.get("max_chain", 40)),
            max_steps=int(d.get("max_steps", 800)),
            max_expansions=int(d.get("max_expansions", 300_000)),
        )


@dataclass(frozen=True)
class Bound:
    """Pointwise interval bound for one representation."""

    node: str
    level: int
    scale_exp: int
    value_bound: float
    error_bound: float
    error_sources: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "node": self.node,
            "level": self.level,
            "scale_exp": self.scale_exp,
            "value_bound": self.value_bound,
            "error_bound": self.error_bound,
            "error_sources": list(self.error_sources),
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Bound":
        return cls(
            node=str(d["node"]),
            level=int(d["level"]),
            scale_exp=int(d["scale_exp"]),
            value_bound=float(d["value_bound"]),
            error_bound=float(d["error_bound"]),
            error_sources=tuple(str(x) for x in d.get("error_sources", ())),
        )


@dataclass
class Step:
    """One ordered plan action.

    The ``level``/``scale_exp``/``value_bound``/``error_bound`` fields describe
    the representation *created* by the step (for ``fork`` this is the duplicate;
    for transforms the post-transform representation).  ``consumed`` lists the
    instance ids used as inputs (transform parent or operands) and ``created``
    lists the new instance ids.
    """

    seq: int
    kind: str
    node: str
    consumed: tuple[int, ...] = ()
    created: tuple[int, ...] = ()
    rule_id: str | None = None
    cost: float = 0.0
    transform: bool = False
    level: int = 0
    scale_exp: int = 0
    value_bound: float = 0.0
    error_bound: float = 0.0
    note: str = ""
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "kind": self.kind,
            "node": self.node,
            "rule_id": self.rule_id,
            "consumed": list(self.consumed),
            "created": list(self.created),
            "cost": self.cost,
            "transform": self.transform,
            "level": self.level,
            "scale_exp": self.scale_exp,
            "value_bound": self.value_bound,
            "error_bound": self.error_bound,
            "note": self.note,
            "detail": self.detail,
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Step":
        return cls(
            seq=int(d.get("seq", 0)),
            kind=str(d["kind"]),
            node=str(d["node"]),
            consumed=tuple(int(x) for x in d.get("consumed", ())),
            created=tuple(int(x) for x in d.get("created", ())),
            rule_id=(None if d.get("rule_id") is None else str(d["rule_id"])),
            cost=float(d.get("cost", 0.0)),
            transform=bool(d.get("transform", False)),
            level=int(d.get("level", 0)),
            scale_exp=int(d.get("scale_exp", 0)),
            value_bound=float(d.get("value_bound", 0.0)),
            error_bound=float(d.get("error_bound", 0.0)),
            note=str(d.get("note", "")),
            detail=dict(d.get("detail", {}) or {}),
        )


@dataclass
class Plan:
    """A legal minimum-cost computation plan for all designated outputs."""

    cost: float
    transform_count: int
    steps: list[Step]
    output_bounds: dict[str, Bound]
    node_bounds: dict[str, list[Bound]]
    rules_used: dict[str, int] = field(default_factory=dict)
    validation_errors: list[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not self.validation_errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "cost": self.cost,
            "transform_count": self.transform_count,
            "valid": self.valid,
            "validation_errors": list(self.validation_errors),
            "rules_used": dict(self.rules_used),
            "output_bounds": {k: b.to_dict() for k, b in self.output_bounds.items()},
            "node_bounds": {
                k: [b.to_dict() for b in v] for k, v in self.node_bounds.items()
            },
            "steps": [s.to_dict() for s in self.steps],
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Plan":
        return cls(
            cost=float(d["cost"]),
            transform_count=int(d["transform_count"]),
            steps=[Step.from_dict(s) for s in d.get("steps", ())],
            output_bounds={
                k: Bound.from_dict(v) for k, v in d.get("output_bounds", {}).items()
            },
            node_bounds={
                k: [Bound.from_dict(b) for b in v]
                for k, v in d.get("node_bounds", {}).items()
            },
            rules_used=dict(d.get("rules_used", {})),
            validation_errors=[str(x) for x in d.get("validation_errors", ())],
        )


@dataclass(frozen=True)
class ConstraintCheck:
    """One constraint evaluated while diagnosing an infeasible request."""

    name: str
    ok: bool
    detail: str
    exhausted: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FailureReport:
    """Structured explanation of why no legal precision plan exists."""

    reason: str
    message: str
    first_exhausted: str
    checks: list[ConstraintCheck]
    per_output: dict[str, dict[str, Any]] = field(default_factory=dict)
    best_effort_plan: Plan | None = None
    search_truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "reason": self.reason,
            "message": self.message,
            "first_exhausted": self.first_exhausted,
            "search_truncated": self.search_truncated,
            "checks": [c.to_dict() for c in self.checks],
            "per_output": self.per_output,
            "best_effort_plan": (
                self.best_effort_plan.to_dict() if self.best_effort_plan else None
            ),
        }


@dataclass
class PrecheckResult:
    """Top-level result of :func:`privacy_precheck.planner.precheck`."""

    feasible: bool
    plan: Plan | None = None
    failure: FailureReport | None = None
    expansions: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "feasible": self.feasible,
            "expansions": self.expansions,
            "plan": self.plan.to_dict() if self.plan is not None else None,
            "failure": self.failure.to_dict() if self.failure is not None else None,
        }

    def summary(self) -> str:
        if self.feasible and self.plan is not None:
            lines = [
                f"FEASIBLE: min transform cost={self.plan.cost:g}, "
                f"transforms={self.plan.transform_count}, "
                f"steps={len(self.plan.steps)}"
            ]
            for o, b in sorted(self.plan.output_bounds.items()):
                lines.append(
                    f"  output {o}: level={b.level} exp={b.scale_exp} "
                    f"|V|<= {b.value_bound:.12g} E<= {b.error_bound:.12g}"
                )
            return "\n".join(lines)
        if self.failure is not None:
            return (
                f"INFEASIBLE: {self.failure.reason} "
                f"(first exhausted constraint: {self.failure.first_exhausted})\n"
                f"  {self.failure.message}"
            )
        return "INFEASIBLE: no result"
