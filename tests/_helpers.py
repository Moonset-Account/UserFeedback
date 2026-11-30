"""Helpers shared by the test-suite: small synthetic logical documents."""

from __future__ import annotations

from bidi_review import IsolateSpan, LogicalInput


def make(
    text: str,
    levels,
    fields,
    cluster_starts=None,
    isolates=(),
) -> LogicalInput:
    if cluster_starts is None:
        cluster_starts = tuple(range(len(text)))
    if isinstance(isolates, IsolateSpan):
        isolates = (isolates,)
    return LogicalInput(
        text=text,
        fields=tuple(fields),
        levels=tuple(levels),
        cluster_starts=tuple(cluster_starts),
        isolates=tuple(isolates),
    )


def single_field(text: str, levels, cluster_starts=None, isolates=()) -> LogicalInput:
    return make(
        text,
        levels,
        ["f"] * len(text),
        cluster_starts=cluster_starts,
        isolates=isolates,
    )
