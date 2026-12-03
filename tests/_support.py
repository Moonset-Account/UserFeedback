"""Shared helpers for the flagcompiler test suite.

The brute-force helpers enumerate *all* concrete contexts on small domains
and run the real interpreter, giving an independent oracle for the symbolic
partition/counting results.
"""

from __future__ import annotations

import sys
from collections import Counter
from itertools import product
from pathlib import Path
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(Path(__file__).resolve().parent)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import flagcompiler as fc  # noqa: E402


def domain_values(spec: fc.AttributeSpec) -> list[Any]:
    if spec.kind == fc.ENUM:
        values: list[Any] = list(spec.values or ())
    else:
        values = list(range(spec.min_value, spec.max_value + 1))  # type: ignore[arg-type]
    if spec.missing_allowed:
        values = [None] + values
    return values


def all_contexts(version: fc.Version) -> Iterator[dict[str, Any]]:
    """Yield every concrete context in the version's declared space."""
    names = [a.name for a in version.attributes]
    domains = [domain_values(a) for a in version.attributes]
    for combo in product(*domains):
        yield dict(zip(names, combo))


def context_count(version: fc.Version) -> int:
    total = 1
    for spec in version.attributes:
        total *= spec.domain_size()
    return total


def brute_outcome_label(engine: fc.Engine, target: str, context: dict[str, Any]) -> str:
    """Run the real engine and return the same label space as Outcome.label."""
    try:
        trace = engine.evaluate(target, context)
        return trace.variant  # type: ignore[return-value]
    except fc.ReferenceCycleError as exc:
        return "cycle:" + "->".join(fc.canonical_cycle(exc.cycle_path))
    except fc.NoMatchingRuleError:
        return "no_match"


def brute_label_matrix(old: fc.Version, new: fc.Version, target: str) -> Counter:
    """Exhaustive (old_label, new_label) tally over the shared schema."""
    old_engine = fc.Engine(old)
    new_engine = fc.Engine(new)
    tally: Counter[tuple[str, str]] = Counter()
    for ctx in all_contexts(old):
        old_label = brute_outcome_label(old_engine, target, ctx)
        new_ctx = {k: ctx[k] for k in new.attribute_names()} if (
            old.attribute_names() != new.attribute_names()
        ) else ctx
        new_label = brute_outcome_label(new_engine, target, new_ctx)
        tally[(old_label, new_label)] += 1
    return tally


def brute_reachable_cycles(version: fc.Version) -> dict[tuple[str, ...], int]:
    """Exhaustively count contexts in which each canonical cycle is reached."""
    engine = fc.Engine(version)
    found: dict[tuple[str, ...], int] = {}
    for ctx in all_contexts(version):
        keys_here: set[tuple[str, ...]] = set()
        for root in version.flag_names():
            try:
                engine.evaluate(root, ctx)
            except fc.ReferenceCycleError as exc:
                keys_here.add(fc.canonical_cycle(exc.cycle_path))
            except fc.NoMatchingRuleError:
                pass
        for key in keys_here:
            found[key] = found.get(key, 0) + 1
    return found


# ---------------------------------------------------------------------------
# Reusable synthetic configurations
# ---------------------------------------------------------------------------

def standard_attributes(**overrides: Any) -> list[fc.AttributeSpec]:
    """age int [0,120] + tier enum, both with missing values allowed."""
    age = fc.AttributeSpec("age", "int", min_value=0, max_value=120,
                           missing_allowed=overrides.get("age_missing", True))
    tier = fc.AttributeSpec(
        "tier", "enum",
        values=("free", "pro", "enterprise"),
        missing_allowed=overrides.get("tier_missing", True),
    )
    return [age, tier]


def tier_flag() -> fc.FlagSpec:
    return fc.FlagSpec(
        "tier_flag",
        [
            fc.Rule(fc.attr_eq("tier", "enterprise"), "ent", name="ent-rule"),
            fc.Rule(fc.attr_eq("tier", "pro"), "pro", name="pro-rule"),
        ],
        default="free",
    )
