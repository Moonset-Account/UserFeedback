"""flagcompiler — a multi-value feature-flag compiler.

Public API overview
-------------------

Configuration model
    :class:`~flagcompiler.model.Version`,
    :class:`~flagcompiler.model.AttributeSpec`,
    :class:`~flagcompiler.model.FlagSpec`,
    :class:`~flagcompiler.model.Rule`

Conditions (fluent builders + dict DSL)
    :class:`~flagcompiler.conditions.Cond`,
    :func:`~flagcompiler.conditions.parse_condition`,
    :func:`~flagcompiler.conditions.attr_between`,
    :func:`~flagcompiler.conditions.attr_eq`,
    :func:`~flagcompiler.conditions.attr_in`,
    :func:`~flagcompiler.conditions.attr_is_missing`,
    :func:`~flagcompiler.conditions.flag_eq`,
    :func:`~flagcompiler.conditions.flag_in`,
    :func:`~flagcompiler.conditions.all_of`,
    :func:`~flagcompiler.conditions.any_of`,
    :func:`~flagcompiler.conditions.not_`

Evaluation / explanation
    :class:`FlagCompiler` (facade),
    :class:`~flagcompiler.engine.Engine`,
    :func:`~flagcompiler.engine.evaluate`,
    :func:`~flagcompiler.engine.explain`,
    :class:`~flagcompiler.engine.EvaluationTrace`

Version comparison
    :func:`~flagcompiler.analyze.compare_versions`,
    :class:`~flagcompiler.analyze.ComparisonReport`,
    :class:`~flagcompiler.analyze.Outcome`,
    :func:`~flagcompiler.analyze.find_reachable_cycles`,

Serialization
    :func:`~flagcompiler.serialize.version_from_dict`,
    :func:`~flagcompiler.serialize.version_to_dict`,
    :func:`~flagcompiler.serialize.load_version`,
    :func:`~flagcompiler.serialize.dump_version`,

Errors
    :class:`~flagcompiler.errors.FlagCompilerError`,
    :class:`~flagcompiler.errors.ConfigError`,
    :class:`~flagcompiler.errors.ContextError`,
    :class:`~flagcompiler.errors.NoMatchingRuleError`,
    :class:`~flagcompiler.errors.ReferenceCycleError`.

Quick start::

    from flagcompiler import (
        Version, AttributeSpec, FlagSpec, Rule,
        attr_between, attr_in, flag_eq, all_of,
        compare_versions,
    )

    attrs = [
        AttributeSpec("age", "int", min_value=0, max_value=120),
        AttributeSpec("tier", "enum", values=("free", "pro", "enterprise")),
    ]
    ...
    report = compare_versions(old_version, new_version, target="service_variant")
    print(report.render_text())
"""

from __future__ import annotations

from typing import Any

from . import conditions, context, partition, serialize  # noqa: F401
from .serialize import (
    dump_version,
    load_version,
    report_to_json,
    version_from_dict,
    version_to_dict,
)
from .analyze import (
    ComparisonReport,
    CycleFinding,
    CycleOccurrence,
    Outcome,
    TransitionBucket,
    canonical_cycle,
    compare_versions,
    find_reachable_cycles,
)
from .conditions import (
    AllCond,
    AnyCond,
    AttrCond,
    Cond,
    ConstCond,
    FlagCond,
    NotCond,
    all_of,
    any_of,
    attr_between,
    attr_eq,
    attr_in,
    attr_is_missing,
    attr_not_missing,
    c_false,
    c_true,
    condition_to_dict,
    describe_condition,
    flag_eq,
    flag_ne,
    flag_in,
    not_,
    parse_condition,
)
from .engine import Engine, EvaluationTrace, RuleTrace, CondTrace, evaluate, explain
from .errors import (
    ConfigError,
    ContextError,
    FlagCompilerError,
    NoMatchingRuleError,
    ReferenceCycleError,
)
from .model import ENUM, INT, AttributeSpec, FlagSpec, Rule, Version
from .partition import Atom, Cell, build_partitions, build_version_partitions, iter_cells

__version__ = "1.0.0"

__all__ = [
    # model
    "Version", "AttributeSpec", "FlagSpec", "Rule", "ENUM", "INT",
    # conditions
    "Cond", "ConstCond", "AttrCond", "FlagCond", "AllCond", "AnyCond", "NotCond",
    "parse_condition", "condition_to_dict", "describe_condition",
    "c_true", "c_false",
    "attr_between", "attr_eq", "attr_in", "attr_is_missing", "attr_not_missing",
    "flag_eq", "flag_ne", "flag_in", "all_of", "any_of", "not_",
    # engine / explanation
    "FlagCompiler", "Engine", "EvaluationTrace", "RuleTrace", "CondTrace",
    "evaluate", "explain",
    # analysis
    "compare_versions", "ComparisonReport", "Outcome", "TransitionBucket",
    "CycleFinding", "CycleOccurrence", "find_reachable_cycles", "canonical_cycle",
    # partition
    "Atom", "Cell", "build_partitions", "build_version_partitions", "iter_cells",
    # serialization
    "version_from_dict", "version_to_dict", "load_version", "dump_version",
    "report_to_json",
    # errors
    "FlagCompilerError", "ConfigError", "ContextError",
    "NoMatchingRuleError", "ReferenceCycleError",
]


class FlagCompiler:
    """Convenience facade binding an :class:`~flagcompiler.model.Version`.

    Example::

        compiler = FlagCompiler(version)
        trace = compiler.explain("service_variant", {"age": 25, "tier": "pro"})
        trace.variant          # 'premium'
        report = compiler.compare(new_version)
        report.render_text()   # counts, minimal witness, new reachable cycles
    """

    def __init__(self, version: Version):
        version.validate()
        self.version = version
        self.engine = Engine(version)

    def evaluate(self, flag_name: str, context: dict[str, Any] | None = None) -> EvaluationTrace:
        """Evaluate one flag on one concrete context; returns the trace."""
        return self.engine.evaluate(flag_name, context)

    def explain(self, flag_name: str, context: dict[str, Any] | None = None) -> EvaluationTrace:
        """Explain which rules were walked and why the variant was chosen."""
        return self.engine.explain(flag_name, context)

    def render_explanation(self, flag_name: str, context: dict[str, Any] | None = None) -> str:
        """Return the human-readable explanation text for a concrete context."""
        return self.engine.explain(flag_name, context).render_text()

    def compare(
        self,
        other: Version,
        target: str | None = None,
        scan_cycles: bool = True,
    ) -> ComparisonReport:
        """Compare this version (old) against ``other`` (new)."""
        return compare_versions(self.version, other, target=target, scan_cycles=scan_cycles)
