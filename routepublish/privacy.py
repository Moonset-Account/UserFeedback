"""Confidentiality guards.

The publishing rule: public output may mention public stop ids/names, line
ids/names (connections are allowed to label first/last lines) and opaque
public connection ids.  It must never contain internal stop ids/names or the
original (internal) edge identifiers.

This module provides a recursive scanner over JSON-like public artifacts and
a convenience assert used by :func:`routepublish.publish_network`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from .model import RouteNetwork


@dataclass(frozen=True)
class Leak:
    token: str
    token_kind: str
    path: str
    snippet: str

    def __str__(self) -> str:
        return f"{self.token_kind} {self.token!r} at {self.path}"


@dataclass
class PrivacyReport:
    leaks: list[Leak] = field(default_factory=list)
    scanned_strings: int = 0

    @property
    def ok(self) -> bool:
        return not self.leaks

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "scanned_strings": self.scanned_strings,
            "leaks": [
                {"token": l.token, "kind": l.token_kind, "path": l.path,
                 "snippet": l.snippet}
                for l in self.leaks
            ],
        }


def secret_tokens(network: RouteNetwork) -> list[tuple[str, str]]:
    """Return ``(token, kind)`` pairs that must never appear publicly."""
    tokens: list[tuple[str, str]] = []
    for stop in network.internal_stops():
        tokens.append((stop.id, "internal_stop_id"))
        if stop.name != stop.id:
            tokens.append((stop.name, "internal_stop_name"))
    for seg in network.segments:
        tokens.append((seg.id, "internal_edge_id"))
    # Longer tokens first so a name containing an id is reported precisely.
    tokens.sort(key=lambda item: len(item[0]), reverse=True)
    return tokens


def _iter_strings(obj: Any, path: str = "$") -> Iterable[tuple[str, str]]:
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, dict):
        for key, value in obj.items():
            yield from _iter_strings(str(key), f"{path}.{key}")
            yield from _iter_strings(value, f"{path}.{key}")
    elif isinstance(obj, (list, tuple)):
        for index, value in enumerate(obj):
            yield from _iter_strings(value, f"{path}[{index}]")
    elif hasattr(obj, "to_public_dict"):
        yield from _iter_strings(obj.to_public_dict(), path)
    # dataclasses / other objects: scan __dict__ lightly
    elif hasattr(obj, "__dict__"):
        for key, value in vars(obj).items():
            if key.startswith("_"):
                continue
            yield from _iter_strings(value, f"{path}.{key}")


def scan_for_leaks(
    artifact: Any,
    network: RouteNetwork,
    *,
    extra_tokens: Iterable[str] = (),
) -> PrivacyReport:
    """Recursively scan a public artifact for confidential tokens."""
    report = PrivacyReport()
    tokens = secret_tokens(network)
    seen_extra: set[str] = set()
    for token in extra_tokens:
        if token and token not in seen_extra:
            tokens.append((token, "extra_secret"))
            seen_extra.add(token)
    for path, text in _iter_strings(artifact):
        report.scanned_strings += 1
        for token, kind in tokens:
            if token and token in text:
                snippet = text if len(text) <= 80 else text[:77] + "..."
                report.leaks.append(
                    Leak(token=token, token_kind=kind, path=path, snippet=snippet)
                )
    # Deduplicate identical (token, path).
    unique: dict[tuple[str, str, str], Leak] = {}
    for leak in report.leaks:
        unique[(leak.token, leak.path, leak.token_kind)] = leak
    report.leaks = sorted(
        unique.values(), key=lambda l: (l.path, l.token_kind, l.token)
    )
    return report


def assert_public_safe(artifact: Any, network: RouteNetwork) -> PrivacyReport:
    report = scan_for_leaks(artifact, network)
    if not report.ok:
        from .errors import PrivacyLeakError

        raise PrivacyLeakError(report.leaks)
    return report
