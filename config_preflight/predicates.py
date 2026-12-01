"""Restricted Boolean predicates used to activate constraints per switch set.

A predicate is either a small JSON-friendly node (``all``/``any``/``not`` and
a switch map) or a tiny Boolean expression such as ``a and not b``.  String
expressions are parsed with :mod:`ast` and only Boolean names/operations are
accepted; no Python calls or arbitrary expressions are evaluated.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import Any, Mapping, Protocol


class Predicate(Protocol):
    def matches(self, switches: Mapping[str, bool]) -> bool: ...


@dataclass(frozen=True)
class AlwaysPredicate:
    value: bool = True

    def matches(self, switches: Mapping[str, bool]) -> bool:
        return self.value


@dataclass(frozen=True)
class SwitchMatch:
    name: str
    expected: bool

    def matches(self, switches: Mapping[str, bool]) -> bool:
        return bool(switches.get(self.name, False)) == self.expected


@dataclass(frozen=True)
class AllPredicate:
    children: tuple[Predicate, ...]

    def matches(self, switches: Mapping[str, bool]) -> bool:
        return all(child.matches(switches) for child in self.children)


@dataclass(frozen=True)
class AnyPredicate:
    children: tuple[Predicate, ...]

    def matches(self, switches: Mapping[str, bool]) -> bool:
        return any(child.matches(switches) for child in self.children)


@dataclass(frozen=True)
class NotPredicate:
    child: Predicate

    def matches(self, switches: Mapping[str, bool]) -> bool:
        return not self.child.matches(switches)


def _parse_node(node: Any, known_names: set[str]) -> Predicate:
    if hasattr(node, "matches") and callable(getattr(node, "matches")):
        return node
    if isinstance(node, bool):
        return AlwaysPredicate(node)
    if node is None:
        return AlwaysPredicate(True)
    if isinstance(node, str):
        return parse_expression(node, known_names)
    if isinstance(node, (list, tuple)):
        return AllPredicate(tuple(_parse_node(item, known_names) for item in node))
    if not isinstance(node, Mapping):
        raise ValueError(f"unsupported switch predicate: {node!r}")

    if "all" in node:
        raw_children = node["all"]
        if not isinstance(raw_children, (list, tuple)):
            raise ValueError("predicate 'all' must be a list")
        return AllPredicate(tuple(_parse_node(child, known_names) for child in raw_children))
    if "any" in node:
        raw_children = node["any"]
        if not isinstance(raw_children, (list, tuple)):
            raise ValueError("predicate 'any' must be a list")
        return AnyPredicate(tuple(_parse_node(child, known_names) for child in raw_children))
    if "not" in node:
        return NotPredicate(_parse_node(node["not"], known_names))

    if "switch" in node or "name" in node:
        name = str(node.get("switch", node.get("name")))
        if name not in known_names:
            raise ValueError(f"predicate references unknown switch {name!r}")
        expected = node.get("value", node.get("equals", True))
        if not isinstance(expected, bool):
            raise ValueError(f"switch expectation for {name!r} must be a boolean")
        return SwitchMatch(name, expected)

    conditions: list[Predicate] = []
    for name, expected in node.items():
        if name not in known_names:
            raise ValueError(f"predicate references unknown switch {name!r}")
        if not isinstance(expected, bool):
            raise ValueError(f"switch condition {name!r} must map to a boolean")
        conditions.append(SwitchMatch(str(name), expected))
    return AllPredicate(tuple(conditions)) if conditions else AlwaysPredicate(True)


def parse_when(raw: Any, switch_names: Mapping[str, Any] | set[str] | tuple[str, ...] | list[str]) -> Predicate:
    """Parse a ``when``/``reachable_when`` value.

    ``None`` means always active/reachable.  A plain mapping is a conjunction
    of ``switch_name -> bool`` conditions.
    """
    if isinstance(switch_names, Mapping):
        known = set(switch_names)
    else:
        known = set(switch_names)
    if raw is None:
        return AlwaysPredicate(True)
    return _parse_node(raw, known)


def parse_expression(text: str, known_names: set[str]) -> Predicate:
    """Parse a safe Boolean expression over declared switch names."""
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"invalid switch expression {text!r}: {exc}") from exc

    def convert(node: ast.AST) -> Predicate:
        if isinstance(node, ast.Expression):
            return convert(node.body)
        if isinstance(node, ast.BoolOp):
            children = tuple(convert(value) for value in node.values)
            if isinstance(node.op, ast.And):
                return AllPredicate(children)
            if isinstance(node.op, ast.Or):
                return AnyPredicate(children)
            raise ValueError("unsupported boolean operator")
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return NotPredicate(convert(node.operand))
        if isinstance(node, ast.Name):
            if node.id not in known_names:
                raise ValueError(f"expression references unknown switch {node.id!r}")
            return SwitchMatch(node.id, True)
        if isinstance(node, ast.Constant) and isinstance(node.value, bool):
            return AlwaysPredicate(node.value)
        raise ValueError(f"unsupported switch expression node: {ast.dump(node)}")

    return convert(tree)


def predicate_to_dict(predicate: Predicate | None) -> Any:
    """Best-effort JSON-friendly representation for reports."""
    if predicate is None or isinstance(predicate, AlwaysPredicate):
        return True if predicate is None else predicate.value
    if isinstance(predicate, SwitchMatch):
        return {predicate.name: predicate.expected}
    if isinstance(predicate, AllPredicate):
        return {"all": [predicate_to_dict(child) for child in predicate.children]}
    if isinstance(predicate, AnyPredicate):
        return {"any": [predicate_to_dict(child) for child in predicate.children]}
    if isinstance(predicate, NotPredicate):
        return {"not": predicate_to_dict(predicate.child)}
    return repr(predicate)
