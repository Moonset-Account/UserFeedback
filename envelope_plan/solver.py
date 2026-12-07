"""Exact integer-share solver for the uniform-visibility envelope problem.

Problem model
-------------
Each archive class ``k`` has a length distribution ``w_{k,l}`` over true
lengths ``l`` (positive weights; zero-probability lengths are ignored).
Purchasable envelope types ``j`` have a discrete capacity ``c_j`` and a
postage ``p_j``; envelope ``j`` can carry true length ``l`` iff ``c_j >= l``.

For every positive ``(k, l)`` the plan assigns integer shares
``n_{k,l,j} >= 0`` with ``sum_j n_{k,l,j} = D`` (``D`` is the caller-specified
denominator), so the conditional envelope probabilities are
``a_{k,l,j} = n_{k,l,j} / D``.

The capacity distribution visible to the recipient for class ``k`` is::

    q_{k,j} = sum_l w_{k,l} * n_{k,l,j} / D

The privacy constraint is that every class presents *exactly* the same visible
capacity distribution: ``q_{k,j} == q_{k',j}`` for all classes and envelopes.
Among all feasible share plans the solver minimises the expected postage
``E = sum_j q_j p_j`` (identical for every class at a feasible plan).

The algorithm is an exact dynamic program per class over accumulated integer
tallies, followed by an exact intersection of the normalized signatures across
classes. All equality and cost arithmetic uses :class:`fractions.Fraction`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from fractions import Fraction
from numbers import Integral
from typing import Any, Mapping, Sequence

__all__ = [
    "Envelope",
    "Plan",
    "VerificationReport",
    "EnvelopePlanError",
    "InputError",
    "InfeasibleError",
    "solve",
    "solve_integer",
    "build_class_models",
    "share_compositions",
    "verify_plan",
    "baseline_all_largest",
]


class EnvelopePlanError(Exception):
    """Base class for all envelope-planner errors."""


class InputError(EnvelopePlanError):
    """The caller supplied invalid input."""


class InfeasibleError(EnvelopePlanError):
    """No plan satisfies the fitting / uniformity / budget constraints."""


# ---------------------------------------------------------------------------
# Input coercion
# ---------------------------------------------------------------------------

def to_fraction(value: Any, name: str = "value") -> Fraction:
    """Coerce int/Fraction/decimal-string/float into an exact :class:`Fraction`.

    Floats are converted through their shortest decimal spelling (``str``), so
    ``0.1`` becomes ``1/10`` rather than the binary approximation.
    """
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):
        raise InputError(f"{name}: boolean is not a valid numeric value")
    if isinstance(value, Integral):
        return Fraction(int(value))
    if isinstance(value, float):
        if not math.isfinite(value):
            raise InputError(f"{name}: expected a finite number, got {value!r}")
        return Fraction(str(value))
    if isinstance(value, str):
        text = value.strip()
        try:
            return Fraction(text)
        except (ValueError, ZeroDivisionError) as exc:
            raise InputError(f"{name}: cannot parse {value!r} as a rational") from exc
    try:
        return Fraction(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise InputError(f"{name}: cannot coerce {value!r} to a rational") from exc


@dataclass(frozen=True)
class Envelope:
    """One purchasable envelope type.

    ``capacity`` is the visible total length the recipient sees; ``postage``
    is the cost of sending one archive in this envelope.
    """

    capacity: int
    postage: Fraction

    def __post_init__(self) -> None:
        if isinstance(self.capacity, bool) or not isinstance(self.capacity, Integral):
            raise InputError("envelope capacity must be an integer")
        capacity = int(self.capacity)
        if capacity <= 0:
            raise InputError("envelope capacity must be positive")
        object.__setattr__(self, "capacity", capacity)
        postage = to_fraction(self.postage, "envelope postage")
        if postage < 0:
            raise InputError("envelope postage must be non-negative")
        object.__setattr__(self, "postage", postage)

    @property
    def postage_float(self) -> float:
        return float(self.postage)


def normalize_envelopes(envelopes: Sequence[Any]) -> tuple[tuple[Envelope, ...], int]:
    """Normalise envelope specs to unique capacities sorted ascending.

    Accepted specs: :class:`Envelope`, ``(capacity, postage)`` pairs, or
    mappings with ``capacity``/``postage`` (aliases ``length``/``size`` and
    ``cost``/``price``). Duplicate capacities are merged to the cheapest
    postage because only capacity is visible and cost is minimised.
    """
    if not isinstance(envelopes, Sequence) or isinstance(envelopes, (str, bytes)):
        raise InputError("envelopes must be a sequence of envelope specs")
    if len(envelopes) == 0:
        raise InputError("at least one envelope must be supplied")

    by_capacity: dict[int, Envelope] = {}
    merged = 0
    for spec in envelopes:
        env: Envelope
        if isinstance(spec, Envelope):
            env = spec
        elif isinstance(spec, Mapping):
            capacity = spec.get("capacity", spec.get("length", spec.get("size")))
            postage = spec.get("postage", spec.get("cost", spec.get("price")))
            if capacity is None or postage is None:
                raise InputError(
                    f"envelope mapping {spec!r} needs 'capacity' and 'postage'"
                )
            env = Envelope(capacity, postage)
        elif isinstance(spec, (tuple, list)) and len(spec) == 2:
            env = Envelope(*spec)
        else:
            raise InputError(f"unsupported envelope specification: {spec!r}")

        old = by_capacity.get(env.capacity)
        if old is None:
            by_capacity[env.capacity] = env
        else:
            merged += 1
            if env.postage < old.postage:
                by_capacity[env.capacity] = env

    return tuple(by_capacity[c] for c in sorted(by_capacity)), merged


def share_compositions(denominator: int, width: int) -> list[tuple[int, ...]]:
    """All non-negative integer tuples of length ``width`` summing to ``denominator``.

    These are the possible integer-share splits of ``D`` identical shares
    among ``width`` fitting envelopes.
    """
    if not isinstance(denominator, Integral) or isinstance(denominator, bool):
        raise InputError("denominator must be an integer")
    d = int(denominator)
    if d < 0:
        raise InputError("denominator must be non-negative")
    if width <= 0:
        return [()] if d == 0 else []

    result: list[tuple[int, ...]] = []
    current: list[int] = []

    def recurse(remaining: int, position: int) -> None:
        if position == width - 1:
            current.append(remaining)
            result.append(tuple(current))
            current.pop()
            return
        for value in range(remaining + 1):
            current.append(value)
            recurse(remaining - value, position + 1)
            current.pop()

    recurse(d, 0)
    return result


# ---------------------------------------------------------------------------
# Internal model
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Group:
    """One positive-probability (class, true length) group."""

    length: int
    weight: Fraction          # normalised probability within the class (sums to 1)
    count: int                # weight * W, an integer tally multiplier
    fit: tuple[int, ...]      # envelope indices (into the sorted envelope tuple)
    profiles: tuple[tuple[int, ...], ...]  # full-J share vectors summing to D


@dataclass(frozen=True)
class ClassModel:
    cid: Any
    width_denominator: int    # W = common denominator of the class weights
    groups: tuple[Group, ...]


def _normalise_class_distribution(
    cid: Any, distribution: Mapping[Any, Any]
) -> list[tuple[int, Fraction]]:
    if not isinstance(distribution, Mapping):
        raise InputError(
            f"distribution for class {cid!r} must be a mapping length -> weight"
        )
    raw: list[tuple[int, Fraction]] = []
    total = Fraction(0)
    for length, weight in distribution.items():
        if isinstance(length, bool) or not isinstance(length, Integral):
            raise InputError(
                f"class {cid!r}: length keys must be positive integers, got {length!r}"
            )
        length_int = int(length)
        if length_int <= 0:
            raise InputError(f"class {cid!r}: lengths must be positive, got {length_int}")
        weight_f = to_fraction(weight, f"weight of class {cid!r} length {length_int}")
        if weight_f < 0:
            raise InputError(
                f"class {cid!r}: weight for length {length_int} is negative ({weight_f})"
            )
        if weight_f == 0:
            # Zero-probability true lengths are explicitly skipped.
            continue
        raw.append((length_int, weight_f))
        total += weight_f

    if not raw:
        raise InputError(
            f"class {cid!r}: distribution has no positive-probability lengths"
        )
    raw.sort(key=lambda item: item[0])
    if total != 1:
        raw = [(length, weight / total) for length, weight in raw]
    return raw


def build_class_models(
    distributions: Mapping[Any, Mapping[Any, Any]],
    envelopes: Sequence[Envelope],
    denominator: int,
) -> tuple[ClassModel, ...]:
    """Validate inputs and build the per-class DP models."""
    if not isinstance(distributions, Mapping) or len(distributions) == 0:
        raise InputError("distributions must be a non-empty mapping class_id -> distribution")
    if not isinstance(denominator, Integral) or isinstance(denominator, bool):
        raise InputError("denominator must be an integer")
    d = int(denominator)
    if d < 1:
        raise InputError("denominator must be a positive integer (e.g. 100)")

    j_count = len(envelopes)
    models: list[ClassModel] = []
    for cid, distribution in distributions.items():
        entries = _normalise_class_distribution(cid, distribution)

        width_denominator = 1
        for _, weight in entries:
            width_denominator = math.lcm(width_denominator, weight.denominator)

        groups: list[Group] = []
        for length, weight in entries:
            count = weight.numerator * (width_denominator // weight.denominator)
            fit = tuple(
                j for j, env in enumerate(envelopes) if env.capacity >= length
            )
            if not fit:
                raise InfeasibleError(
                    f"class {cid!r}: true length {length} fits no purchased "
                    f"envelope (largest capacity is {envelopes[-1].capacity})"
                )
            compositions = share_compositions(d, len(fit))
            profiles = tuple(
                _expand_profile(composition, fit, j_count)
                for composition in compositions
            )
            groups.append(
                Group(
                    length=length,
                    weight=weight,
                    count=count,
                    fit=fit,
                    profiles=profiles,
                )
            )
        models.append(ClassModel(cid=cid, width_denominator=width_denominator,
                                 groups=tuple(groups)))
    return tuple(models)


def _expand_profile(
    composition: tuple[int, ...], fit: tuple[int, ...], j_count: int
) -> tuple[int, ...]:
    full = [0] * j_count
    for index, shares in zip(fit, composition):
        full[index] = shares
    return tuple(full)


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------

@dataclass
class VerificationReport:
    ok: bool
    errors: list[str] = field(default_factory=list)
    visible: dict[Any, dict[int, Fraction]] = field(default_factory=dict)
    expected_postage: Fraction | None = None

    def raise_if_invalid(self) -> None:
        if not self.ok:
            raise EnvelopePlanError("plan verification failed: " + "; ".join(self.errors))


@dataclass
class Plan:
    """The optimal exact integer-share plan."""

    denominator: int
    envelopes: tuple[Envelope, ...]
    class_ids: tuple[Any, ...]
    # normalised weights retained for independent re-verification
    weights: dict[Any, dict[int, Fraction]]
    # shares[cid][length] = tuple of integer shares per envelope index (sum == D)
    shares: dict[Any, dict[int, tuple[int, ...]]]
    # probabilities[cid][length][j] = shares / D
    probabilities: dict[Any, dict[int, tuple[Fraction, ...]]]
    # visible[cid][capacity] = exact common capacity distribution q
    visible: dict[Any, dict[int, Fraction]]
    # signature S = D * q in envelope-index order; S_k = T_k / W_k
    signature: tuple[Fraction, ...]
    expected_postage: Fraction
    budget: Fraction | None = None
    solver: str = "integer-dp-exact"
    merged_duplicate_capacities: int = 0
    states_per_class: dict[Any, int] = field(default_factory=dict)

    @property
    def capacities(self) -> tuple[int, ...]:
        return tuple(env.capacity for env in self.envelopes)

    @property
    def expected_postage_float(self) -> float:
        return float(self.expected_postage)

    def visible_floats(self, class_id: Any) -> dict[int, float]:
        return {cap: float(q) for cap, q in self.visible[class_id].items()}

    def check(self) -> VerificationReport:
        return verify_plan(self)

    def report(self) -> dict[str, Any]:
        """JSON-safe, human-readable report (all rationals as strings)."""
        baseline = baseline_all_largest(self.envelopes)
        classes: dict[str, Any] = {}
        for cid in self.class_ids:
            cid_key = str(cid)
            assignments: dict[str, Any] = {}
            for length, n_tuple in self.shares[cid].items():
                assignments[str(length)] = {
                    "shares": list(n_tuple),
                    "probabilities": [str(Fraction(n, self.denominator)) for n in n_tuple],
                    "probabilities_float": [float(Fraction(n, self.denominator))
                                            for n in n_tuple],
                }
            classes[cid_key] = {
                "length_weights": {
                    str(length): str(weight)
                    for length, weight in self.weights[cid].items()
                },
                "assignments": assignments,
                "visible": {
                    str(cap): str(q) for cap, q in self.visible[cid].items()
                },
                "visible_float": {
                    str(cap): float(q) for cap, q in self.visible[cid].items()
                },
            }
        return {
            "solver": self.solver,
            "denominator": self.denominator,
            "envelopes": [
                {
                    "capacity": env.capacity,
                    "postage": str(env.postage),
                    "postage_float": env.postage_float,
                }
                for env in self.envelopes
            ],
            "expected_postage": str(self.expected_postage),
            "expected_postage_float": self.expected_postage_float,
            "baseline_all_largest_postage": str(baseline),
            "baseline_all_largest_postage_float": float(baseline),
            "saving_vs_all_largest": str(baseline - self.expected_postage),
            "classes": classes,
        }


def baseline_all_largest(envelopes: Sequence[Envelope]) -> Fraction:
    """Postage of putting every archive into the largest-capacity envelope."""
    return envelopes[-1].postage


# ---------------------------------------------------------------------------
# Dynamic programming + exact intersection
# ---------------------------------------------------------------------------

@dataclass
class _State:
    # choices[(group_position)] = full share vector actually chosen
    choices: tuple[tuple[int, tuple[int, ...]], ...] = ()


def _dp_class(model: ClassModel, j_count: int) -> dict[tuple[int, ...], _State]:
    """Return all achievable accumulated tallies T and one realisation each.

    T[j] = sum_l count_{k,l} * n_{k,l,j}. Every path corresponds to exactly one
    complete per-class share assignment; two paths reaching the same T have
    the same cost because cost = sum_j T[j] * p_j.
    """
    zero = (0,) * j_count
    states: dict[tuple[int, ...], _State] = {zero: _State()}
    for group_index, group in enumerate(model.groups):
        next_states: dict[tuple[int, ...], _State] = {}
        multiplier = group.count
        for tally, state in states.items():
            for shares in group.profiles:
                new_tally = tuple(
                    tally[j] + multiplier * shares[j] for j in range(j_count)
                )
                if new_tally not in next_states:
                    next_states[new_tally] = _State(
                        state.choices + ((group_index, shares),)
                    )
        states = next_states
    return states


def solve_integer(
    distributions: Mapping[Any, Mapping[Any, Any]],
    envelopes: Sequence[Any],
    *,
    denominator: int = 12,
    budget: Any = None,
) -> Plan:
    """Solve the exact denominator-``D`` integer-share problem.

    Parameters
    ----------
    distributions:
        Mapping ``class_id -> {true_length: weight}``. Weights may be ints,
        floats (decimals), ``fractions.Fraction`` or rational strings such as
        ``"1/3"``; they are normalised per class. Zero weights are skipped.
    envelopes:
        Sequence of :class:`Envelope`, ``(capacity, postage)`` pairs, or
        mappings with ``capacity``/``postage``.
    denominator:
        Positive integer ``D``; each per-length conditional choice is an
        integer split of ``D`` shares. Defaults to 12 (small instances).
    budget:
        Optional upper bound on expected postage (same rational coercion).
        Plans above it are discarded.

    Returns
    -------
    Plan
        The minimum-expected-postage feasible plan, with exact visible
        distributions for every class.

    Raises
    ------
    InputError
        If the input is malformed.
    InfeasibleError
        If a positive length fits no envelope, or no plan meets the budget.
    """
    env_tuple, merged = normalize_envelopes(envelopes)
    models = build_class_models(distributions, env_tuple, denominator)
    d = int(denominator)
    budget_f: Fraction | None = None
    if budget is not None:
        budget_f = to_fraction(budget, "budget")
        if budget_f < 0:
            raise InputError("budget must be non-negative")

    j_count = len(env_tuple)
    prices = [env.postage for env in env_tuple]

    dps = [_dp_class(model, j_count) for model in models]

    # For each class map the normalized signature S = T / W to its tally T.
    key_maps: list[dict[tuple[Fraction, ...], tuple[int, ...]]] = []
    state_counts: dict[Any, int] = {}
    for model, states in zip(models, dps):
        key_map: dict[tuple[Fraction, ...], tuple[int, ...]] = {}
        w = model.width_denominator
        for tally in states:
            signature = tuple(Fraction(component, w) for component in tally)
            key_map[signature] = tally
        key_maps.append(key_map)
        state_counts[model.cid] = len(states)

    common_keys = set(key_maps[0])
    for key_map in key_maps[1:]:
        common_keys &= set(key_map)

    if not common_keys:  # pragma: no cover - the all-largest fallback prevents this
        raise InfeasibleError(
            f"no common visible distribution exists at denominator D={d}"
        )

    def signature_cost(signature: tuple[Fraction, ...]) -> Fraction:
        return sum(
            (signature[j] * prices[j] for j in range(j_count)),
            Fraction(0),
        )

    feasible: list[tuple[Fraction, tuple[Fraction, ...]]] = []
    for signature in common_keys:
        expected = signature_cost(signature) / d
        if budget_f is not None and expected > budget_f:
            continue
        feasible.append((signature_cost(signature), signature))

    if not feasible:
        raise InfeasibleError(
            f"no plan satisfies budget {budget_f} for denominator D={d}; "
            "raising the budget or using the largest envelope may help"
        )

    # Exact optimum: minimise sum_j S_j p_j (the /D factor is common).
    feasible.sort(key=lambda item: (item[0], item[1]))
    best_objective, best_signature = feasible[0]
    expected_postage = best_objective / d

    # Reconstruct the per-class assignments for the winning signature.
    shares: dict[Any, dict[int, tuple[int, ...]]] = {}
    probabilities: dict[Any, dict[int, tuple[Fraction, ...]]] = {}
    visible: dict[Any, dict[int, Fraction]] = {}
    weights_out: dict[Any, dict[int, Fraction]] = {}

    for model, states, key_map in zip(models, dps, key_maps):
        cid = model.cid
        target_tally = key_map[best_signature]
        state = states[target_tally]
        chosen: dict[int, tuple[int, ...]] = dict(state.choices)

        class_shares: dict[int, tuple[int, ...]] = {}
        class_probs: dict[int, tuple[Fraction, ...]] = {}
        class_weights: dict[int, Fraction] = {}
        for group_index, group in enumerate(model.groups):
            n_tuple = chosen[group_index]
            class_shares[group.length] = n_tuple
            class_probs[group.length] = tuple(Fraction(n, d) for n in n_tuple)
            class_weights[group.length] = group.weight

        class_visible = {
            env.capacity: best_signature[j] / d for j, env in enumerate(env_tuple)
        }
        shares[cid] = class_shares
        probabilities[cid] = class_probs
        visible[cid] = class_visible
        weights_out[cid] = class_weights

    return Plan(
        denominator=d,
        envelopes=env_tuple,
        class_ids=tuple(model.cid for model in models),
        weights=weights_out,
        shares=shares,
        probabilities=probabilities,
        visible=visible,
        signature=best_signature,
        expected_postage=expected_postage,
        budget=budget_f,
        merged_duplicate_capacities=merged,
        states_per_class=state_counts,
    )


# ---------------------------------------------------------------------------
# Independent verification
# ---------------------------------------------------------------------------

def verify_plan(plan: Plan) -> VerificationReport:
    """Recompute every constraint of ``plan`` from its stored shares/weights.

    Returns a :class:`VerificationReport`; ``report.ok`` is True exactly when
    the share rows are valid, envelopes fit, and every class presents the same
    exact capacity distribution with the stated expected postage.
    """
    errors: list[str] = []
    d = plan.denominator
    envelopes = plan.envelopes
    j_count = len(envelopes)
    prices = [env.postage for env in envelopes]

    if d < 1:
        errors.append(f"denominator must be positive, got {d}")
    capacities = [env.capacity for env in envelopes]
    if capacities != sorted(capacities) or len(set(capacities)) != len(capacities):
        errors.append("envelope capacities must be unique and sorted ascending")

    recomputed_visible: dict[Any, dict[int, Fraction]] = {}
    recomputed_costs: dict[Any, Fraction] = {}

    for cid in plan.class_ids:
        class_shares = plan.shares.get(cid)
        class_weights = plan.weights.get(cid)
        if class_shares is None or class_weights is None:
            errors.append(f"class {cid!r}: missing shares or weights")
            continue

        q_vector = [Fraction(0) for _ in range(j_count)]
        for length, weight in class_weights.items():
            n_tuple = class_shares.get(length)
            if n_tuple is None:
                errors.append(f"class {cid!r}: no shares for length {length}")
                continue
            if len(n_tuple) != j_count:
                errors.append(
                    f"class {cid!r} length {length}: share vector length "
                    f"{len(n_tuple)} != envelope count {j_count}"
                )
                continue
            if any(not isinstance(n, Integral) or isinstance(n, bool) or n < 0
                   for n in n_tuple):
                errors.append(
                    f"class {cid!r} length {length}: shares must be non-negative "
                    f"integers, got {n_tuple!r}"
                )
                continue
            if sum(n_tuple) != d:
                errors.append(
                    f"class {cid!r} length {length}: shares sum to "
                    f"{sum(n_tuple)} != denominator {d}"
                )
            for j, n in enumerate(n_tuple):
                if n > 0 and envelopes[j].capacity < length:
                    errors.append(
                        f"class {cid!r} length {length}: {n} shares assigned to "
                        f"capacity {envelopes[j].capacity} which does not fit"
                    )
                q_vector[j] += weight * Fraction(n, d)

            stored_probs = plan.probabilities.get(cid, {}).get(length)
            expected_probs = tuple(Fraction(n, d) for n in n_tuple)
            if stored_probs is None or tuple(stored_probs) != expected_probs:
                errors.append(
                    f"class {cid!r} length {length}: stored probabilities do not "
                    f"equal shares/{d}"
                )

        q_by_capacity = {
            envelopes[j].capacity: q_vector[j] for j in range(j_count)
        }
        recomputed_visible[cid] = q_by_capacity
        recomputed_costs[cid] = sum(
            (q_vector[j] * prices[j] for j in range(j_count)), Fraction(0)
        )

        stored_visible = plan.visible.get(cid)
        if stored_visible is None:
            errors.append(f"class {cid!r}: missing visible distribution")
        elif stored_visible != q_by_capacity:
            errors.append(
                f"class {cid!r}: stored visible distribution {dict(stored_visible)} "
                f"does not match recomputed {q_by_capacity}"
            )

    if recomputed_visible:
        first_cid = plan.class_ids[0]
        reference = recomputed_visible.get(first_cid)
        if reference is not None:
            for cid in plan.class_ids[1:]:
                other = recomputed_visible.get(cid)
                if other != reference:
                    errors.append(
                        f"visible distributions differ: class {first_cid!r}="
                        f"{reference} vs class {cid!r}={other}"
                    )
            if recomputed_costs.get(first_cid) != plan.expected_postage:
                errors.append(
                    f"stated expected postage {plan.expected_postage} does not "
                    f"match recomputed {recomputed_costs[first_cid]}"
                )
            for cid, cost in recomputed_costs.items():
                if cost != plan.expected_postage:
                    errors.append(
                        f"class {cid!r} expected postage {cost} differs from "
                        f"plan-level {plan.expected_postage} despite common visibility"
                    )

    if plan.budget is not None and plan.expected_postage > plan.budget:
        errors.append(
            f"expected postage {plan.expected_postage} exceeds budget {plan.budget}"
        )

    return VerificationReport(
        ok=not errors,
        errors=errors,
        visible=recomputed_visible,
        expected_postage=plan.expected_postage,
    )


def solve(
    distributions: Mapping[Any, Mapping[Any, Any]],
    envelopes: Sequence[Any],
    *,
    mode: str = "integer",
    denominator: int = 12,
    budget: Any = None,
) -> Any:
    """Unified entry point.

    ``mode="integer"`` (default) runs the exact denominator-share DP.
    ``mode="continuous"`` solves the unconstrained probability LP via scipy
    (optional dependency; used for larger instances / cross-checks).
    """
    if mode == "integer":
        return solve_integer(
            distributions, envelopes, denominator=denominator, budget=budget
        )
    if mode == "continuous":
        from .continuous import solve_continuous

        return solve_continuous(distributions, envelopes, budget=budget)
    raise InputError(f"unknown mode {mode!r}; expected 'integer' or 'continuous'")
