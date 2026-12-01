"""Global type resolution and overload selection.

This module is the heart of the task.  Given

* a :class:`TypeSystem` (built-in scalar types + array construction depth),
* a weighted :class:`~type_resolver.graph.ConversionGraph`,
* a collection of :class:`~type_resolver.signatures.Signature` overloads
  (each with at most one repeatable type variable), and
* a nested :class:`~type_resolver.expressions.Expr` call tree containing
  named placeholders and typeless nulls,

it enumerates the finite decision space and returns every optimal resolution
under the *sum of costs of all conversions actually inserted across the
whole expression*.

Global consistency rules enforced here
--------------------------------------
1. **One source type per placeholder name** across every occurrence in the
   query.  An untyped placeholder may take any type in the candidate universe;
   a pinned placeholder keeps its declared type.
2. **One instantiation per signature variable** for every occurrence of that
   variable in the signature -- including occurrences nested inside
   :class:`~type_resolver.types.Array` constructors.
3. **Typeless nulls are deferred**: a ``NULL`` leaf imposes no type and no
   conversion cost; it adapts to the instantiated formal type.  When the
   whole root has an ``expected_return`` (the outer context), the root return
   is converted to it and that boundary cost participates in the optimum, so
   the outer expectation decides otherwise-free variables.
4. **Numbered path tie-break**: equal-cost conversion routes are collapsed to
   the deterministic numbered path chosen by
   :meth:`ConversionGraph.shortest_path`; ambiguity is only retained when
   distinct signatures / instantiated types / placeholder assignments tie
   at the minimum total cost.

The intentionally naive :func:`greedy_resolve_by_subtrees` reproduces the
left/right-subtree greedy failure used as the required cross-check.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from itertools import product
from typing import Any, Mapping

from .errors import (
    AmbiguousResolutionError,
    GreedySharedParameterConflict,
    NoFeasibleSignatureError,
    QueryShapeError,
    SignatureDefinitionError,
)
from .expressions import (
    Call,
    Expr,
    NullLiteral,
    Placeholder,
    TypedLiteral,
    collect_placeholders,
    iter_call_occurrences,
)
from .graph import ConversionGraph, ConversionPath
from .signatures import Signature
from .types import Array, Type, is_concrete, parse_type, substitute, type_key, type_vars


# --------------------------------------------------------------------------- #
# Configuration and result model
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class TypeSystem:
    """The concrete-type universe for placeholder source types and T instantiations.

    ``builtin_types`` are the named scalar types.  ``array_depth`` controls how
    many array-construction levels are generated over them (``0`` = scalars
    only, ``1`` = ``T[]`` for every scalar, ``2`` = also ``T[][]``).
    ``extra_types`` adds ground types that should also be candidates (for
    example array types that only appear as graph endpoints).
    """

    builtin_types: tuple[Type, ...]
    array_depth: int = 1
    extra_types: tuple[Type, ...] = ()

    def __post_init__(self) -> None:
        if isinstance(self.builtin_types, list):
            object.__setattr__(self, "builtin_types", tuple(self.builtin_types))
        if isinstance(self.extra_types, list):
            object.__setattr__(self, "extra_types", tuple(self.extra_types))
        if not isinstance(self.array_depth, int) or isinstance(self.array_depth, bool):
            raise QueryShapeError("array_depth must be an int")
        if self.array_depth < 0:
            raise QueryShapeError("array_depth must be >= 0")
        if not self.builtin_types:
            raise QueryShapeError("TypeSystem requires at least one built-in type")

    def candidate_types(self) -> tuple[Type, ...]:
        """All finite concrete candidate types, de-duplicated by rendering."""
        result: list[Type] = []
        seen: set[str] = set()

        def _add(t: Type) -> None:
            key = type_key(t)
            if key not in seen:
                seen.add(key)
                result.append(t)

        for t in self.builtin_types:
            _add(t)
        level = list(self.builtin_types)
        for _ in range(self.array_depth):
            level = [Array(t) for t in level]
            for t in level:
                _add(t)
        for t in self.extra_types:
            _add(t)
        return tuple(result)


class ResolutionStatus(str, Enum):
    """Outcome classification of a resolution attempt."""

    NO_FEASIBLE = "no_feasible"
    UNIQUE = "unique"
    AMBIGUOUS = "ambiguous"


@dataclass(frozen=True)
class ConversionInsertion:
    """One conversion actually inserted at an argument / root-expected boundary."""

    key: str
    """Occurrence key of the call the argument belongs to; ``"$expected"``
    for the outer expected-return boundary."""
    arg_index: int | None
    """Argument index, or ``None`` for the root expected boundary."""
    from_type: Type | None
    """Actual source type; ``None`` for a deferred typeless null."""
    to_type: Type
    """Instantiated formal (or expected) target type."""
    cost: Any
    """Path cost (0 for a deferred null adaptation)."""
    path: ConversionPath | None = None
    """The selected numbered conversion path; ``None`` for null adaptation."""
    deferred_null: bool = False
    """True when this record adapts a typeless NULL to the expected type."""

    @property
    def path_numbers(self) -> tuple[int, ...]:
        return self.path.numbers if self.path is not None else ()

    def render(self) -> str:
        if self.deferred_null:
            return f"{self.key}[arg={self.arg_index}]: NULL -> {type_key(self.to_type)} (deferred, cost 0)"
        route = self.path.render() if self.path is not None else f"{type_key(self.from_type)} -> {type_key(self.to_type)}"
        return f"{self.key}[arg={self.arg_index}]: {route} (cost={self.cost})"


@dataclass(frozen=True)
class CallResolution:
    """The selected overload and its instantiated types for one call occurrence."""

    key: str
    call: Call
    signature: Signature
    variable: str | None
    instantiation: Type | None
    substitution: tuple[tuple[str, Type], ...]
    formal_types: tuple[Type, ...]
    actual_types: tuple[Type | None, ...]
    return_type: Type

    def parameter_types(self) -> tuple[Type, ...]:
        """Instantiated formal parameter types (the requested "参数类型")."""
        return self.formal_types


@dataclass(frozen=True)
class Resolution:
    """One complete optimal (or candidate) resolution of the whole query."""

    total_cost: Any
    placeholder_types: Mapping[str, Type]
    calls: tuple[CallResolution, ...]
    conversions: tuple[ConversionInsertion, ...]
    expected_conversion: ConversionInsertion | None
    root_type: Type | None
    fingerprint: str

    def selected_signatures(self) -> tuple[Signature, ...]:
        """Selected signatures in tree occurrence (preorder) order."""
        return tuple(cr.signature for cr in self.calls)

    def conversion_paths(self) -> tuple[ConversionPath, ...]:
        """Selected numbered conversion paths for real (non-null) insertions."""
        return tuple(cv.path for cv in self.conversions if cv.path is not None)

    def render_report(self) -> str:
        lines = [
            f"total_cost={self.total_cost}",
            "placeholder source types: "
            + ", ".join(f"{name}: {type_key(t)}" for name, t in sorted(self.placeholder_types.items())),
        ]
        for cr in self.calls:
            lines.append(
                f"call {cr.key} {cr.call.func}: selected {cr.signature} "
                f"| T={type_key(cr.instantiation) if cr.instantiation is not None else '-'} "
                f"| params=({', '.join(type_key(t) for t in cr.formal_types)}) "
                f"| returns={type_key(cr.return_type)}"
            )
        for cv in self.conversions:
            lines.append("  conversion: " + cv.render())
        return "\n".join(lines)


@dataclass
class ResolutionResult:
    """The full result of :meth:`TypeResolver.resolve`.

    ``solutions`` contains every distinct minimum-cost resolution, sorted by
    fingerprint for deterministic output.  ``status`` distinguishes a unique
    optimum, retained ambiguity, and total infeasibility.
    """

    status: ResolutionStatus
    best_cost: Any
    solutions: list[Resolution] = field(default_factory=list)
    diagnostics: list[str] = field(default_factory=list)

    @property
    def is_feasible(self) -> bool:
        return self.status is not ResolutionStatus.NO_FEASIBLE

    @property
    def unique_solution(self) -> Resolution:
        """Return the single solution when the optimum is unique.

        Raises :class:`NoFeasibleSignatureError` /
        :class:`AmbiguousResolutionError` otherwise.
        """
        if self.status is ResolutionStatus.NO_FEASIBLE:
            raise NoFeasibleSignatureError(
                "no feasible signature for the query; diagnostics: " + "; ".join(self.diagnostics)
            )
        if self.status is ResolutionStatus.AMBIGUOUS:
            raise AmbiguousResolutionError(
                f"{len(self.solutions)} distinct optimal resolutions tie at cost {self.best_cost}",
                solutions=list(self.solutions),
            )
        return self.solutions[0]

    def best(self) -> Resolution:
        """Return the first (deterministically ordered) optimal solution."""
        if not self.solutions:
            raise NoFeasibleSignatureError(
                "no feasible signature for the query; diagnostics: " + "; ".join(self.diagnostics)
            )
        return self.solutions[0]


# --------------------------------------------------------------------------- #
# Internal decision record
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class _Option:
    signature: Signature
    variable: str | None
    instantiation: Type | None


class _Infeasible(Exception):
    """Internal control-flow signal: one enumerated assignment is impossible."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# --------------------------------------------------------------------------- #
# Resolver
# --------------------------------------------------------------------------- #


class TypeResolver:
    """Global optimizer over a fixed type system, graph and overload set."""

    def __init__(
        self,
        type_system: TypeSystem,
        graph: ConversionGraph,
        signatures: list[Signature] | tuple[Signature, ...],
    ):
        self.type_system = type_system
        self.graph = graph
        self.signatures: tuple[Signature, ...] = tuple(signatures)

        by_name: dict[str, list[Signature]] = {}
        for sig in self.signatures:
            variables = sig.variables
            if len(set(variables)) > 1:
                raise SignatureDefinitionError(
                    f"signature {sig.canonical()} contains multiple type variables "
                    f"{variables!r}; this module supports one repeatable variable per signature"
                )
            by_name.setdefault(sig.name, []).append(sig)
        self._by_name = by_name
        self._candidates: tuple[Type, ...] = self._build_candidates()

    def _build_candidates(self) -> tuple[Type, ...]:
        """Candidate universe = TypeSystem universe plus every ground type that
        appears as a conversion-graph endpoint or as a concrete signature
        type.  This keeps resolution complete when a synthetic fixture names
        a type through the graph/signatures without listing it as a builtin."""
        candidates = list(self.type_system.candidate_types())
        seen = {type_key(t) for t in candidates}

        def _add(t: Type) -> None:
            if not is_concrete(t):
                return
            key = type_key(t)
            if key not in seen:
                seen.add(key)
                candidates.append(t)

        for edge in self.graph.edges:
            _add(edge.src)
            _add(edge.dst)
        for sig in self.signatures:
            for t in (*sig.params, sig.returns):
                _add(t)
        return tuple(candidates)

    # -- public API --------------------------------------------------------- #

    def candidate_types(self) -> tuple[Type, ...]:
        return self._candidates

    def resolve(
        self,
        root: Expr,
        *,
        expected_return: Type | str | None = None,
        placeholder_types: Mapping[str, Type] | None = None,
    ) -> ResolutionResult:
        """Resolve ``root`` and return all optimal resolutions.

        Parameters
        ----------
        root:
            The nested call expression (or a leaf expression).
        expected_return:
            Optional outer expected type.  The root return type is converted
            to it and that conversion's cost is included in the total; this is
            how outer context decides otherwise-deferred null / free variable
            instantiations.
        placeholder_types:
            Optional pinned global source types (used by the greedy baseline
            after merging subtree bindings).  Entries must name placeholders
            occurring in ``root``.
        """
        expected = self._as_type_optional(expected_return)

        ph_reps = collect_placeholders(root)
        pinned: dict[str, Type] = dict(placeholder_types or {})
        unknown_pins = sorted(set(pinned) - set(ph_reps))
        if unknown_pins:
            raise QueryShapeError(
                "placeholder_types pins unknown placeholder(s): " + ", ".join(unknown_pins)
            )

        domains: dict[str, tuple[Type, ...]] = {}
        for name in sorted(ph_reps):
            ph = ph_reps[name]
            if name in pinned:
                domains[name] = (pinned[name],)
            elif ph.source_type is not None:
                domains[name] = (ph.source_type,)
            elif ph.candidates:
                domains[name] = tuple(ph.candidates)
            else:
                domains[name] = self._candidates

        occurrences = list(iter_call_occurrences(root))
        missing = sorted({call.func for _, call in occurrences} - set(self._by_name))
        if missing:
            return ResolutionResult(
                status=ResolutionStatus.NO_FEASIBLE,
                best_cost=None,
                solutions=[],
                diagnostics=[f"no signature registered for function name(s): {', '.join(missing)}"],
            )

        # One option list per call occurrence: every overload, and for a
        # variable signature every concrete instantiation candidate.
        option_lists: list[list[_Option]] = []
        for _key, call in occurrences:
            options: list[_Option] = []
            for sig in self._by_name[call.func]:
                vars_ = sig.variables
                if vars_:
                    var_name = vars_[0]
                    for tau in self._candidates:
                        options.append(_Option(sig, var_name, tau))
                else:
                    options.append(_Option(sig, None, None))
            option_lists.append(options)

        ph_names = sorted(domains)
        feasible: list[Resolution] = []
        reason_counts: dict[str, int] = {}

        for assignment in product(*(domains[name] for name in ph_names)):
            ph_map = dict(zip(ph_names, assignment))
            for combo in product(*option_lists):
                choices = {key: option for (key, _call), option in zip(occurrences, combo)}
                try:
                    resolution = self._build_resolution(root, ph_map, choices, expected)
                except _Infeasible as exc:
                    reason_counts[exc.reason] = reason_counts.get(exc.reason, 0) + 1
                    continue
                feasible.append(resolution)

        if not feasible:
            diagnostics = [
                f"{reason} [enumerated-combo count={count}]"
                for reason, count in sorted(reason_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:20]
            ]
            if not diagnostics:
                diagnostics = ["no feasible assignment over the finite decision space"]
            return ResolutionResult(
                status=ResolutionStatus.NO_FEASIBLE,
                best_cost=None,
                solutions=[],
                diagnostics=diagnostics,
            )

        # Collapse exact duplicate fingerprints (e.g. duplicated overload rows).
        by_fingerprint: dict[str, Resolution] = {}
        for resolution in feasible:
            by_fingerprint.setdefault(resolution.fingerprint, resolution)
        distinct = list(by_fingerprint.values())
        best_cost = min(r.total_cost for r in distinct)
        winners = sorted(
            (r for r in distinct if r.total_cost == best_cost),
            key=lambda r: r.fingerprint,
        )
        status = ResolutionStatus.UNIQUE if len(winners) == 1 else ResolutionStatus.AMBIGUOUS
        return ResolutionResult(status=status, best_cost=best_cost, solutions=winners, diagnostics=[])

    # -- evaluation --------------------------------------------------------- #

    def _as_type_optional(self, value: Type | str | None) -> Type | None:
        if value is None or isinstance(value, Type):
            return value
        return parse_type(value)

    def _convert(
        self,
        actual: Type | None,
        formal: Type,
        key: str,
        arg_index: int | None,
    ) -> ConversionInsertion | None:
        """Build the insertion record for one boundary; raise if impossible."""
        if actual is None:
            # Typeless null: deferred, adapts to whatever the formal type is.
            return ConversionInsertion(
                key=key,
                arg_index=arg_index,
                from_type=None,
                to_type=formal,
                cost=0,
                path=None,
                deferred_null=True,
            )
        if actual == formal:
            return None  # no insertion needed
        path = self.graph.shortest_path(actual, formal)
        if path is None:
            raise _Infeasible(
                f"no implicit conversion path {type_key(actual)} -> {type_key(formal)} at {key}"
                + (f" arg{arg_index}" if arg_index is not None else " (expected return)")
            )
        return ConversionInsertion(
            key=key,
            arg_index=arg_index,
            from_type=actual,
            to_type=formal,
            cost=path.cost,
            path=path,
            deferred_null=False,
        )

    def _build_resolution(
        self,
        root: Expr,
        ph_map: Mapping[str, Type],
        choices: Mapping[str, _Option],
        expected_return: Type | None,
    ) -> Resolution:
        calls: list[CallResolution] = []
        conversions: list[ConversionInsertion] = []

        def eval_node(expr: Expr, key: str) -> Type | None:
            if isinstance(expr, Placeholder):
                return ph_map[expr.name]
            if isinstance(expr, TypedLiteral):
                return expr.type
            if isinstance(expr, NullLiteral):
                return None  # deferred
            if isinstance(expr, Call):
                option = choices[key]
                sig = option.signature
                mapping: dict[str, Type] = {}
                if option.variable is not None:
                    assert option.instantiation is not None
                    mapping[option.variable] = option.instantiation

                formal_types: list[Type] = []
                actual_types: list[Type | None] = []
                for i, arg in enumerate(expr.args):
                    child_key = f"{key}.arg{i}"
                    actual = eval_node(arg, child_key)
                    formal = substitute(sig.params[i], mapping)
                    if not _is_ground(formal):
                        raise _Infeasible(
                            f"signature {sig.canonical()} leaves variable {formal} "
                            f"uninstantiated at {key} arg{i}"
                        )
                    formal_types.append(formal)
                    actual_types.append(actual)
                    insertion = self._convert(actual, formal, child_key, i)
                    if insertion is not None:
                        conversions.append(insertion)

                return_type = substitute(sig.returns, mapping)
                if not _is_ground(return_type):
                    raise _Infeasible(
                        f"signature {sig.canonical()} leaves its return variable uninstantiated at {key}"
                    )

                calls.append(
                    CallResolution(
                        key=key,
                        call=expr,
                        signature=sig,
                        variable=option.variable,
                        instantiation=option.instantiation,
                        substitution=tuple(mapping.items()),
                        formal_types=tuple(formal_types),
                        actual_types=tuple(actual_types),
                        return_type=return_type,
                    )
                )
                return return_type
            raise _Infeasible(f"unsupported expression node: {type(expr).__name__}")

        root_key = "root" if isinstance(root, Call) else "$root"
        root_type = eval_node(root, root_key)

        expected_insertion: ConversionInsertion | None = None
        if expected_return is not None:
            insertion = self._convert(root_type, expected_return, "$expected", None)
            if insertion is not None:
                expected_insertion = insertion
                conversions.append(insertion)

        total_cost = sum((cv.cost for cv in conversions), 0)
        fingerprint = self._fingerprint(ph_map, calls, conversions)
        return Resolution(
            total_cost=total_cost,
            placeholder_types=dict(ph_map),
            calls=tuple(sorted(calls, key=lambda cr: cr.key)),
            conversions=tuple(conversions),
            expected_conversion=expected_insertion,
            root_type=root_type,
            fingerprint=fingerprint,
        )

    @staticmethod
    def _fingerprint(
        ph_map: Mapping[str, Type],
        calls: list[CallResolution],
        conversions: list[ConversionInsertion],
    ) -> str:
        parts = ["PH"]
        for name in sorted(ph_map):
            parts.append(f"{name}={type_key(ph_map[name])}")
        for cr in sorted(calls, key=lambda c: c.key):
            tau = type_key(cr.instantiation) if cr.instantiation is not None else "-"
            parts.append(
                f"C[{cr.key}|{cr.call.func}|{cr.signature.identity_tag()}|T={tau}]"
            )
        ordered = sorted(
            conversions,
            key=lambda cv: (cv.key, cv.arg_index is None, cv.arg_index or -1),
        )
        for cv in ordered:
            nums = ",".join(str(n) for n in cv.path_numbers)
            src = type_key(cv.from_type) if cv.from_type is not None else "NULL"
            parts.append(
                f"X[{cv.key}|{cv.arg_index}|{src}->{type_key(cv.to_type)}|"
                f"nums=({nums})|cost={cv.cost}|null={int(cv.deferred_null)}]"
            )
        return "||".join(parts)


def _is_ground(t: Type) -> bool:
    return not type_vars(t)


# --------------------------------------------------------------------------- #
# Module-level convenience API
# --------------------------------------------------------------------------- #


def resolve_expression(
    root: Expr,
    *,
    builtin_types: list[Type] | tuple[Type, ...],
    graph: ConversionGraph,
    signatures: list[Signature] | tuple[Signature, ...],
    array_depth: int = 1,
    extra_types: list[Type] | tuple[Type, ...] = (),
    expected_return: Type | str | None = None,
    placeholder_types: Mapping[str, Type] | None = None,
) -> ResolutionResult:
    """Construct a :class:`TypeSystem` and resolve ``root`` in one call."""
    system = TypeSystem(tuple(builtin_types), array_depth=array_depth, extra_types=tuple(extra_types))
    resolver = TypeResolver(system, graph, signatures)
    return resolver.resolve(
        root,
        expected_return=expected_return,
        placeholder_types=placeholder_types,
    )


# --------------------------------------------------------------------------- #
# Deliberately naive greedy baseline (the prompt's anti-pattern cross-check)
# --------------------------------------------------------------------------- #


def greedy_resolve_by_subtrees(
    resolver: TypeResolver,
    root: Expr,
    *,
    expected_return: Type | str | None = None,
) -> ResolutionResult:
    """Naive "resolve each left/right subtree greedily, then merge" strategy.

    For every direct argument subtree of the root call that contains a
    placeholder, run the global resolver **on that subtree alone** and take
    its first optimal binding.  The per-subtree placeholder source types are
    then merged by placeholder name.  If two subtrees greedily assign the same
    placeholder different source types, the shared parameter cannot be fixed
    and :class:`GreedySharedParameterConflict` is raised -- this is the failure
    mode the global whole-expression optimizer avoids.

    If the merged bindings are consistent, they are pinned and the full root is
    resolved globally.
    """
    if not isinstance(root, Call):
        return resolver.resolve(root, expected_return=expected_return)

    subtree_bindings: list[tuple[int, Mapping[str, Type]]] = []
    for i, arg in enumerate(root.args):
        if not collect_placeholders(arg):
            continue
        subtree_result = resolver.resolve(arg)
        if subtree_result.status is ResolutionStatus.NO_FEASIBLE:
            raise NoFeasibleSignatureError(
                f"greedy subtree arg{i} ({type(arg).__name__}) has no feasible signature: "
                + "; ".join(subtree_result.diagnostics)
            )
        # A greedy walker picks one local optimum (the deterministic first).
        subtree_bindings.append((i, dict(subtree_result.solutions[0].placeholder_types)))

    merged: dict[str, Type] = {}
    conflicts: dict[str, Any] = {}
    for arg_index, bindings in subtree_bindings:
        for name, source_type in bindings.items():
            if name in merged and merged[name] != source_type:
                conflicts.setdefault(
                    name,
                    {"first_source_type": merged[name], "conflicting_subtrees": []},
                )
                conflicts[name]["conflicting_subtrees"].append((arg_index, source_type))
            else:
                merged.setdefault(name, source_type)

    if conflicts:
        raise GreedySharedParameterConflict(
            "independent greedy subtree choices assigned conflicting source types "
            f"to shared placeholder(s): {sorted(conflicts)}; the shared parameter "
            "cannot be fixed by merging local choices",
            bindings=conflicts,
        )

    return resolver.resolve(
        root,
        expected_return=expected_return,
        placeholder_types=merged or None,
    )
