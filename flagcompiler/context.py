"""Concrete tenant contexts: normalization, validation and a total order.

A context is a plain ``dict[str, Any]`` mapping every declared attribute name
to a concrete domain value: an enum string, an integer inside the closed
interval, or ``None`` for the missing value.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .model import AttributeSpec, Version
from .errors import ContextError

Context = dict[str, Any]


def _attribute_list(version_or_attrs: Version | Sequence[AttributeSpec]) -> list[AttributeSpec]:
    if isinstance(version_or_attrs, Version):
        return version_or_attrs.attributes
    return list(version_or_attrs)


def normalize_context(version: Version, context: Mapping[str, Any] | None) -> Context:
    """Validate ``context`` against the version schema and fill missing keys.

    Keys absent from the mapping become ``None`` when the attribute allows
    missing values; otherwise :class:`ContextError` is raised.  Unknown keys
    are rejected to catch typos early.
    """
    if context is None:
        context = {}
    if not isinstance(context, Mapping):
        raise ContextError(f"context must be a mapping of attribute values, got {type(context)!r}")

    known = {a.name for a in version.attributes}
    extra = set(context) - known
    if extra:
        raise ContextError(
            f"context contains unknown attribute(s) {sorted(extra)}; "
            f"declared attributes are {version.attribute_names()}"
        )

    normalized: Context = {}
    for spec in version.attributes:
        if spec.name in context:
            value = context[spec.name]
        elif spec.missing_allowed:
            value = None
        else:
            raise ContextError(
                f"attribute {spec.name!r} is required (missing values not allowed) "
                "and was not provided in the context"
            )
        if not spec.contains(value):
            if value is None:
                raise ContextError(
                    f"attribute {spec.name!r}: missing value (None) is not allowed"
                )
            raise ContextError(
                f"attribute {spec.name!r}={value!r} is outside its declared domain "
                f"({_domain_hint(spec)})"
            )
        normalized[spec.name] = value
    return normalized


def context_order_key(
    version_or_attrs: Version | Sequence[AttributeSpec], context: Mapping[str, Any]
) -> tuple[tuple[int, Any], ...]:
    """Lexicographic total-order key over contexts.

    Attributes are ordered by their declaration order; within an attribute the
    order is: missing (``None``) first, then numeric ascending / enum declared
    order.  This defines what "the minimal representative input" means.
    """
    attrs = _attribute_list(version_or_attrs)
    return tuple(spec.order_key(context[spec.name]) for spec in attrs)


def minimal_context(version: Version) -> Context:
    """The globally minimal context under :func:`context_order_key`."""
    return {spec.name: _min_value(spec) for spec in version.attributes}


def _min_value(spec) -> Any:
    if spec.missing_allowed:
        return None
    if spec.kind == "enum":
        return spec.values[0]
    return spec.min_value


def _domain_hint(spec) -> str:
    if spec.kind == "enum":
        extra = ", plus missing" if spec.missing_allowed else ""
        return f"enum {spec.values!r}{extra}"
    extra = ", plus missing" if spec.missing_allowed else ""
    return f"int closed interval [{spec.min_value}, {spec.max_value}]{extra}"
