"""Core configuration model: attributes, ordered rules, flags and versions.

A :class:`Version` is the complete input to the compiler:

* a list of :class:`AttributeSpec` describing the tenant-context space
  (finite enum attributes and integer closed-interval attributes, each with
  an optional explicit missing value);
* a list of :class:`FlagSpec`, each carrying an *ordered* list of
  :class:`Rule`; the first rule whose condition matches decides the flag's
  multi-value variant;
* an optional ``target`` flag used as the default comparison subject.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .conditions import (
    Cond,
    AttrCond,
    FlagCond,
    parse_condition,
    walk_conditions,
)
from .errors import ConfigError

ENUM = "enum"
INT = "int"
VALID_KINDS = (ENUM, INT)


@dataclass(frozen=True)
class AttributeSpec:
    """One context attribute.

    For ``kind="enum"`` the domain is ``values`` (declaration order is the
    canonical total order used for minimal representatives).  For
    ``kind="int"`` the domain is every integer in the closed interval
    ``[min_value, max_value]``.  When ``missing_allowed`` is true the domain
    additionally contains the single sentinel value ``None`` ("缺失值").
    """

    name: str
    kind: str
    values: tuple[str, ...] | None = None
    min_value: int | None = None
    max_value: int | None = None
    missing_allowed: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ConfigError("attribute name must be a non-empty string")
        if self.kind not in VALID_KINDS:
            raise ConfigError(
                f"attribute {self.name!r}: kind must be one of {VALID_KINDS}, got {self.kind!r}"
            )
        if self.kind == ENUM:
            if not isinstance(self.values, tuple) or not self.values:
                raise ConfigError(
                    f"enum attribute {self.name!r}: 'values' must be a non-empty tuple"
                )
            if not all(isinstance(v, str) and v for v in self.values):
                raise ConfigError(
                    f"enum attribute {self.name!r}: all values must be non-empty strings"
                )
            if len(set(self.values)) != len(self.values):
                raise ConfigError(f"enum attribute {self.name!r}: duplicate values")
        else:
            lo, hi = self.min_value, self.max_value
            if isinstance(lo, bool) or isinstance(hi, bool) or not isinstance(lo, int) \
                    or not isinstance(hi, int):
                raise ConfigError(
                    f"int attribute {self.name!r}: min_value/max_value must be integers"
                )
            if lo > hi:
                raise ConfigError(
                    f"int attribute {self.name!r}: min_value={lo} > max_value={hi}"
                )
        if not isinstance(self.missing_allowed, bool):
            raise ConfigError(f"attribute {self.name!r}: missing_allowed must be bool")

    def domain_size(self) -> int:
        """Number of concrete values in this attribute's domain."""
        if self.kind == ENUM:
            size = len(self.values or ())
        else:
            size = (self.max_value - self.min_value + 1)  # type: ignore[operator]
        return size + (1 if self.missing_allowed else 0)

    def contains(self, value: Any) -> bool:
        if value is None:
            return self.missing_allowed
        if self.kind == ENUM:
            return isinstance(value, str) and value in (self.values or ())
        return (
            isinstance(value, int)
            and not isinstance(value, bool)
            and self.min_value <= value <= self.max_value  # type: ignore[operator]
        )

    def order_key(self, value: Any) -> tuple[int, Any]:
        """Total-order key used to pick the *minimal* representative context.

        Missing sorts before every present value; integers sort numerically;
        enum values sort in their declared order.
        """
        if value is None:
            return (0, 0)
        if self.kind == ENUM:
            return (1, (self.values or ()).index(value))  # type: ignore[arg-type]
        return (1, value)


@dataclass
class Rule:
    """One ordered rule: ``when`` condition → ``variant`` result."""

    when: Cond
    variant: str
    name: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.when, Cond):
            raise ConfigError(f"rule {self.name!r}: 'when' must be a condition tree")
        if not isinstance(self.variant, str) or not self.variant:
            raise ConfigError(
                f"rule {self.name!r}: variant must be a non-empty string, got {self.variant!r}"
            )
        if self.name is not None and not isinstance(self.name, str):
            raise ConfigError("rule name must be a string or None")


@dataclass
class FlagSpec:
    """A named multi-value switch with ordered rules and an optional default."""

    name: str
    rules: list[Rule] = field(default_factory=list)
    default: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ConfigError("flag name must be a non-empty string")
        if not isinstance(self.rules, list) or not all(isinstance(r, Rule) for r in self.rules):
            raise ConfigError(f"flag {self.name!r}: rules must be a list of Rule")
        if self.default is not None and (not isinstance(self.default, str) or not self.default):
            raise ConfigError(f"flag {self.name!r}: default must be a non-empty string or None")

    def conditions(self) -> list[Cond]:
        return [r.when for r in self.rules]


@dataclass
class Version:
    """An immutable-ish snapshot of one configuration-center release."""

    name: str
    attributes: list[AttributeSpec]
    flags: list[FlagSpec]
    target: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ConfigError("version name must be a non-empty string")
        if not isinstance(self.attributes, list) or not all(
            isinstance(a, AttributeSpec) for a in self.attributes
        ):
            raise ConfigError("attributes must be a list of AttributeSpec")
        if not isinstance(self.flags, list) or not all(
            isinstance(f, FlagSpec) for f in self.flags
        ):
            raise ConfigError("flags must be a list of FlagSpec")
        attr_names = [a.name for a in self.attributes]
        if len(set(attr_names)) != len(attr_names):
            raise ConfigError("attribute names must be unique")
        flag_names = [f.name for f in self.flags]
        if len(set(flag_names)) != len(flag_names):
            raise ConfigError("flag names must be unique")
        if self.target is not None and self.target not in flag_names:
            raise ConfigError(
                f"target flag {self.target!r} is not among flags {flag_names}"
            )
        self.validate()

    def attribute(self, name: str) -> AttributeSpec:
        for spec in self.attributes:
            if spec.name == name:
                return spec
        raise ConfigError(f"unknown attribute {name!r}")

    def flag(self, name: str) -> FlagSpec:
        for spec in self.flags:
            if spec.name == name:
                return spec
        raise ConfigError(f"unknown flag {name!r}")

    def flag_names(self) -> list[str]:
        return [f.name for f in self.flags]

    def attribute_names(self) -> list[str]:
        return [a.name for a in self.attributes]

    def all_conditions(self) -> list[Cond]:
        conditions: list[Cond] = []
        for flag in self.flags:
            conditions.extend(flag.conditions())
        return conditions

    def validate(self) -> None:
        """Cross-check that every predicate target and operator is valid.

        Cyclic flag references are deliberately *not* rejected here: cycles
        are lazy and only fail when a concrete context actually walks into
        them.
        """
        attr_map = {a.name: a for a in self.attributes}
        flag_names = set(self.flag_names())

        for flag in self.flags:
            for rule in flag.rules:
                for node in walk_conditions(rule.when):
                    if isinstance(node, AttrCond):
                        spec = attr_map.get(node.attr)
                        if spec is None:
                            raise ConfigError(
                                f"flag {flag.name!r} rule {rule.name!r}: references "
                                f"unknown attribute {node.attr!r}"
                            )
                        _validate_attr_op(spec, node, flag.name, rule.name)
                    elif isinstance(node, FlagCond):
                        if node.flag not in flag_names:
                            raise ConfigError(
                                f"flag {flag.name!r} rule {rule.name!r}: references "
                                f"unknown flag {node.flag!r}"
                            )
                        if node.op == "in":
                            if not node.values:
                                raise ConfigError(
                                    f"flag {flag.name!r}: flag 'in' needs values"
                                )
                        elif not isinstance(node.value, str):
                            raise ConfigError(
                                f"flag {flag.name!r}: flag {node.op!r} needs a string value"
                            )


def _validate_attr_op(
    spec: AttributeSpec, pred: AttrCond, flag_name: str, rule_name: str | None
) -> None:
    where = f"flag {flag_name!r} rule {rule_name!r}"
    if spec.kind == ENUM:
        allowed = {"eq", "ne", "in", "is_missing", "not_missing"}
        if pred.op not in allowed:
            raise ConfigError(
                f"{where}: enum attribute {spec.name!r} does not support op {pred.op!r}"
            )
        if pred.op in ("eq", "ne") and pred.value is not None:
            if not isinstance(pred.value, str) or pred.value not in (spec.values or ()):
                raise ConfigError(
                    f"{where}: {pred.op} value {pred.value!r} is not an enum value "
                    f"of {spec.name!r}"
                )
        if pred.op == "in":
            if not pred.values or not all(
                isinstance(v, str) and v in (spec.values or ()) for v in pred.values
            ):
                raise ConfigError(
                    f"{where}: 'in' values {pred.values!r} must all be enum values "
                    f"of {spec.name!r}"
                )
    else:
        allowed = {
            "eq", "ne", "in", "between", "gt", "gte", "lt", "lte",
            "is_missing", "not_missing",
        }
        if pred.op not in allowed:
            raise ConfigError(
                f"{where}: int attribute {spec.name!r} does not support op {pred.op!r}"
            )
        if pred.op == "between":
            if pred.lo is None or pred.hi is None:
                raise ConfigError(f"{where}: between needs lo/hi")
        elif pred.op == "in":
            if not pred.values or not all(
                isinstance(v, int) and not isinstance(v, bool) for v in pred.values
            ):
                raise ConfigError(f"{where}: int 'in' values must be integers")
        elif pred.op in ("eq", "ne", "gt", "gte", "lt", "lte"):
            v = pred.value
            if isinstance(v, bool) or not isinstance(v, int):
                raise ConfigError(
                    f"{where}: op {pred.op!r} on int attribute needs an integer value"
                )


def parse_rule(data: dict[str, Any]) -> Rule:
    """Build a :class:`Rule` from a dict (see :mod:`flagcompiler.serialize`)."""
    if not isinstance(data, dict):
        raise ConfigError(f"rule must be a dict, got {type(data)!r}")
    if "when" not in data or "variant" not in data:
        raise ConfigError(f"rule dict requires 'when' and 'variant': {data!r}")
    return Rule(
        when=parse_condition(data["when"]),
        variant=data["variant"],
        name=data.get("name"),
    )


def parse_flag(data: dict[str, Any]) -> FlagSpec:
    if not isinstance(data, dict):
        raise ConfigError(f"flag must be a dict, got {type(data)!r}")
    name = data.get("name")
    if not isinstance(name, str) or not name:
        raise ConfigError(f"flag dict requires a non-empty 'name': {data!r}")
    rules_data = data.get("rules", [])
    if not isinstance(rules_data, list):
        raise ConfigError(f"flag {name!r}: 'rules' must be a list")
    return FlagSpec(
        name=name,
        rules=[parse_rule(r) for r in rules_data],
        default=data.get("default"),
    )


def parse_attribute(data: dict[str, Any]) -> AttributeSpec:
    if not isinstance(data, dict):
        raise ConfigError(f"attribute must be a dict, got {type(data)!r}")
    name = data.get("name")
    kind = data.get("kind")
    if not isinstance(name, str) or not name:
        raise ConfigError(f"attribute dict requires a non-empty 'name': {data!r}")
    if kind == ENUM:
        return AttributeSpec(
            name=name,
            kind=ENUM,
            values=tuple(data.get("values", ())),
            missing_allowed=data.get("missing_allowed", True),
        )
    if kind == INT:
        return AttributeSpec(
            name=name,
            kind=INT,
            min_value=data.get("min"),
            max_value=data.get("max"),
            missing_allowed=data.get("missing_allowed", True),
        )
    raise ConfigError(
        f"attribute {name!r}: 'kind' must be 'enum' or 'int', got {kind!r}"
    )


def parse_version(data: dict[str, Any]) -> Version:
    """Build a :class:`Version` from a plain JSON-style dict."""
    if not isinstance(data, dict):
        raise ConfigError(f"version must be a dict, got {type(data)!r}")
    name = data.get("name", "unnamed")
    attributes = [parse_attribute(a) for a in data.get("attributes", [])]
    flags = [parse_flag(f) for f in data.get("flags", [])]
    return Version(
        name=name,
        attributes=attributes,
        flags=flags,
        target=data.get("target"),
    )
