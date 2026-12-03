"""Condition expression tree and the JSON-friendly dict DSL.

A rule ``when`` clause is a :class:`Cond` tree.  Conditions either inspect a
base attribute (enum membership / integer closed interval / missing value) or
read the *final variant* of another flag (``eq`` / ``ne`` / ``in``).

The same tree can be built with the :func:`parse_condition` dict DSL, which is
also the format used by :func:`flagcompiler.serialize.version_from_dict`.

DSL examples::

    {"op": "between", "attr": "age", "lo": 18, "hi": 65}
    {"op": "in", "attr": "tier", "values": ["gold", "platinum"]}
    {"op": "is_missing", "attr": "region"}
    {"op": "eq", "flag": "tier_flag", "value": "gold"}
    {"all": [
        {"op": "between", "attr": "age", "lo": 18, "hi": 65},
        {"any": [{"op": "eq", "attr": "tier", "value": "gold"},
                 {"op": "eq", "attr": "tier", "value": "platinum"}]}
    ]}
    {"not": {"op": "is_missing", "attr": "region"}}

A bare ``True``/``False`` or a list of conditions (interpreted as ``all``) is
accepted as well.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from .errors import ConfigError

# Operations allowed on base attributes, grouped by attribute kind.
ENUM_OPS = frozenset({"eq", "ne", "in", "is_missing", "not_missing"})
INT_OPS = frozenset(
    {"eq", "ne", "in", "between", "gt", "gte", "lt", "lte",
     "is_missing", "not_missing"}
)
FLAG_OPS = frozenset({"eq", "ne", "in"})
CONST_OPS = frozenset({"true", "false"})


@dataclass(frozen=True)
class Cond:
    """Base class for all condition nodes."""


@dataclass(frozen=True)
class ConstCond(Cond):
    """A constant condition (``true`` / ``false``)."""

    value: bool


@dataclass(frozen=True)
class AttrCond(Cond):
    """A predicate over one base attribute of the tenant context."""

    attr: str
    op: str
    value: Any = None
    values: tuple[Any, ...] | None = None
    lo: int | None = None
    hi: int | None = None


@dataclass(frozen=True)
class FlagCond(Cond):
    """A predicate over the final variant of another flag."""

    flag: str
    op: str
    value: str | None = None
    values: tuple[str, ...] | None = None


@dataclass(frozen=True)
class AllCond(Cond):
    """Logical AND; children are evaluated left to right with short-circuit."""

    children: tuple[Cond, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class AnyCond(Cond):
    """Logical OR; children are evaluated left to right with short-circuit."""

    children: tuple[Cond, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class NotCond(Cond):
    """Logical negation."""

    child: Cond


# ---------------------------------------------------------------------------
# Convenience constructors
# ---------------------------------------------------------------------------

def c_true() -> ConstCond:
    return ConstCond(True)


def c_false() -> ConstCond:
    return ConstCond(False)


def attr_pred(attr: str, op: str, **kwargs: Any) -> AttrCond:
    return AttrCond(attr=attr, op=op, **kwargs)


def attr_eq(attr: str, value: Any) -> AttrCond:
    return AttrCond(attr=attr, op="eq", value=value)


def attr_in(attr: str, values: Iterable[Any]) -> AttrCond:
    return AttrCond(attr=attr, op="in", values=tuple(values))


def attr_between(attr: str, lo: int, hi: int) -> AttrCond:
    """Closed integer interval ``lo <= attr <= hi``."""
    return AttrCond(attr=attr, op="between", lo=lo, hi=hi)


def attr_is_missing(attr: str) -> AttrCond:
    return AttrCond(attr=attr, op="is_missing")


def attr_not_missing(attr: str) -> AttrCond:
    return AttrCond(attr=attr, op="not_missing")


def flag_eq(flag: str, value: str) -> FlagCond:
    return FlagCond(flag=flag, op="eq", value=value)


def flag_ne(flag: str, value: str) -> FlagCond:
    return FlagCond(flag=flag, op="ne", value=value)


def flag_in(flag: str, values: Iterable[str]) -> FlagCond:
    return FlagCond(flag=flag, op="in", values=tuple(values))


def all_of(*children: Cond) -> AllCond:
    return AllCond(children=tuple(children))


def any_of(*children: Cond) -> AnyCond:
    return AnyCond(children=tuple(children))


def not_(child: Cond) -> NotCond:
    return NotCond(child=child)


# ---------------------------------------------------------------------------
# DSL parsing / serialization
# ---------------------------------------------------------------------------

def parse_condition(data: Any) -> Cond:
    """Parse a dict/boolean/list DSL value into a :class:`Cond` tree.

    ``Cond`` instances are returned unchanged, which lets callers mix the
    fluent constructors with dict configuration.
    """
    if isinstance(data, Cond):
        return data
    if isinstance(data, bool):
        return ConstCond(data)
    if isinstance(data, list):
        return AllCond(tuple(parse_condition(item) for item in data))
    if not isinstance(data, Mapping):
        raise ConfigError(
            f"condition must be a dict, list, bool or Cond, got {type(data)!r}"
        )

    if "all" in data:
        children = data["all"]
        if not isinstance(children, list):
            raise ConfigError('"all" must be a list of conditions')
        return AllCond(tuple(parse_condition(c) for c in children))
    if "any" in data:
        children = data["any"]
        if not isinstance(children, list):
            raise ConfigError('"any" must be a list of conditions')
        return AnyCond(tuple(parse_condition(c) for c in children))
    if "not" in data:
        return NotCond(parse_condition(data["not"]))

    op = data.get("op")
    if not isinstance(op, str):
        raise ConfigError(f"condition dict requires a string 'op': {data!r}")

    if op in CONST_OPS:
        return ConstCond(op == "true")

    if "flag" in data:
        flag = data["flag"]
        if not isinstance(flag, str) or not flag:
            raise ConfigError(f"flag predicate needs a non-empty 'flag': {data!r}")
        if op not in FLAG_OPS:
            raise ConfigError(f"unsupported flag predicate op {op!r} for flag {flag!r}")
        value = data.get("value")
        values = data.get("values")
        if op == "in":
            if not isinstance(values, list) or not values or not all(
                isinstance(v, str) for v in values
            ):
                raise ConfigError(f"flag {flag!r} 'in' needs a non-empty list of strings")
            return FlagCond(flag=flag, op=op, values=tuple(values))
        if not isinstance(value, str):
            raise ConfigError(f"flag {flag!r} op {op!r} needs a string 'value'")
        return FlagCond(flag=flag, op=op, value=value)

    if "attr" in data:
        attr = data["attr"]
        if not isinstance(attr, str) or not attr:
            raise ConfigError(f"attribute predicate needs a non-empty 'attr': {data!r}")
        if op not in ENUM_OPS | INT_OPS:
            raise ConfigError(f"unsupported attribute predicate op {op!r}")
        return _parse_attr_predicate(attr, op, data)

    raise ConfigError(
        f"condition {data!r} has neither 'attr' nor 'flag' target and is not a "
        "combinator/constant"
    )


def _parse_attr_predicate(attr: str, op: str, data: Mapping[str, Any]) -> AttrCond:
    if op == "between":
        lo, hi = data.get("lo"), data.get("hi")
        if isinstance(lo, bool) or isinstance(hi, bool) or not isinstance(lo, int) \
                or not isinstance(hi, int) or lo > hi:
            raise ConfigError(
                f"attr {attr!r} 'between' needs integer lo<=hi, got lo={lo!r} hi={hi!r}"
            )
        return AttrCond(attr=attr, op=op, lo=lo, hi=hi)
    if op == "in":
        values = data.get("values")
        if not isinstance(values, list) or not values:
            raise ConfigError(f"attr {attr!r} 'in' needs a non-empty list 'values'")
        return AttrCond(attr=attr, op=op, values=tuple(values))
    if op in ("is_missing", "not_missing"):
        return AttrCond(attr=attr, op=op)
    # eq / ne / comparisons carry a scalar value.
    if "value" not in data:
        raise ConfigError(f"attr {attr!r} op {op!r} needs 'value'")
    return AttrCond(attr=attr, op=op, value=data["value"])


def condition_to_dict(cond: Cond) -> Any:
    """Serialize a condition tree back to the dict DSL."""
    if isinstance(cond, ConstCond):
        return {"op": "true" if cond.value else "false"}
    if isinstance(cond, AttrCond):
        d: dict[str, Any] = {"op": cond.op, "attr": cond.attr}
        if cond.op == "between":
            d["lo"] = cond.lo
            d["hi"] = cond.hi
        elif cond.op == "in":
            d["values"] = list(cond.values or ())
        elif cond.op in ("is_missing", "not_missing"):
            pass
        else:
            d["value"] = cond.value
        return d
    if isinstance(cond, FlagCond):
        d = {"op": cond.op, "flag": cond.flag}
        if cond.op == "in":
            d["values"] = list(cond.values or ())
        else:
            d["value"] = cond.value
        return d
    if isinstance(cond, AllCond):
        return {"all": [condition_to_dict(c) for c in cond.children]}
    if isinstance(cond, AnyCond):
        return {"any": [condition_to_dict(c) for c in cond.children]}
    if isinstance(cond, NotCond):
        return {"not": condition_to_dict(cond.child)}
    raise ConfigError(f"cannot serialize condition node {cond!r}")


def walk_conditions(cond: Cond) -> Iterable[Cond]:
    """Yield every node in the tree (pre-order)."""
    yield cond
    if isinstance(cond, (AllCond, AnyCond)):
        for child in cond.children:
            yield from walk_conditions(child)
    elif isinstance(cond, NotCond):
        yield from walk_conditions(cond.child)


def collect_attr_leaves(conditions: Iterable[Cond]) -> list[AttrCond]:
    """All base-attribute leaf predicates contained in the given trees."""
    leaves: list[AttrCond] = []
    for top in conditions:
        for node in walk_conditions(top):
            if isinstance(node, AttrCond):
                leaves.append(node)
    return leaves


def collect_flag_refs(conditions: Iterable[Cond]) -> list[FlagCond]:
    """All flag-reference leaf predicates contained in the given trees."""
    refs: list[FlagCond] = []
    for top in conditions:
        for node in walk_conditions(top):
            if isinstance(node, FlagCond):
                refs.append(node)
    return refs


# ---------------------------------------------------------------------------
# Truth evaluation against a raw attribute value
# ---------------------------------------------------------------------------

def attr_predicate_holds(pred: AttrCond, value: Any) -> bool:
    """Evaluate an :class:`AttrCond` against one raw attribute value.

    ``None`` is the explicit missing value.  Interval/comparison predicates
    never match a missing value; ``is_missing`` does.
    """
    op = pred.op
    if op == "is_missing":
        return value is None
    if op == "not_missing":
        return value is not None
    if value is None:
        return False

    if op == "eq":
        return value == pred.value
    if op == "ne":
        return value != pred.value
    if op == "in":
        return value in (pred.values or ())
    if op == "between":
        return (
            isinstance(value, int)
            and not isinstance(value, bool)
            and pred.lo is not None
            and pred.hi is not None
            and pred.lo <= value <= pred.hi
        )

    # Numeric comparison operators.
    if isinstance(value, bool) or not isinstance(value, int):
        return False
    target = pred.value
    if isinstance(target, bool) or not isinstance(target, int):
        return False
    if op == "gt":
        return value > target
    if op == "gte":
        return value >= target
    if op == "lt":
        return value < target
    if op == "lte":
        return value <= target
    raise ConfigError(f"unknown attribute predicate op {op!r}")


def flag_variant_matches(variant: str, pred: FlagCond) -> bool:
    if pred.op == "eq":
        return variant == pred.value
    if pred.op == "ne":
        return variant != pred.value
    if pred.op == "in":
        return variant in (pred.values or ())
    raise ConfigError(f"unknown flag predicate op {pred.op!r}")


def describe_attr_predicate(pred: AttrCond, actual: Any = None) -> str:
    """Human-readable one-line label, optionally with the observed value."""
    target = _describe_target(pred)
    base = f"{pred.attr} {pred.op} {target}"
    if actual is not _UNSET:
        shown = "missing" if actual is None else repr(actual)
        return f"{base}  (actual={shown})"
    return base


_UNSET = object()


def _describe_target(pred: AttrCond) -> str:
    if pred.op == "between":
        return f"[{pred.lo}, {pred.hi}]"
    if pred.op == "in":
        return "in " + "{" + ", ".join(repr(v) for v in (pred.values or ())) + "}"
    if pred.op in ("is_missing", "not_missing"):
        return ""
    return repr(pred.value)


def describe_flag_predicate(pred: FlagCond, actual: str | None = _UNSET) -> str:
    if pred.op == "in":
        target = "in {" + ", ".join(repr(v) for v in (pred.values or ())) + "}"
    else:
        target = f"{pred.op} {pred.value!r}"
    base = f"flag {pred.flag!r} {target}".rstrip()
    if actual is not _UNSET:
        return f"{base}  (actual variant={actual!r})"
    return base


def describe_condition(cond: Cond) -> str:
    """Static label used for short-circuited (not evaluated) nodes."""
    if isinstance(cond, ConstCond):
        return "true" if cond.value else "false"
    if isinstance(cond, AttrCond):
        return describe_attr_predicate(cond)
    if isinstance(cond, FlagCond):
        return describe_flag_predicate(cond)
    if isinstance(cond, AllCond):
        return "ALL(" + ", ".join(describe_condition(c) for c in cond.children) + ")"
    if isinstance(cond, AnyCond):
        return "ANY(" + ", ".join(describe_condition(c) for c in cond.children) + ")"
    if isinstance(cond, NotCond):
        return "NOT(" + describe_condition(cond.child) + ")"
    return repr(cond)
