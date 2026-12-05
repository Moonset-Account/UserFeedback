"""Tri-state verdict and result records for a threshold query."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from fractions import Fraction
from typing import Tuple

from .intervals import Interval, to_fraction


class Verdict(str, Enum):
    """Outcome of the strict query ``expression > threshold``.

    ``TRUE``  -> every value allowed by the current intervals is strictly above
                 the threshold (定真).
    ``FALSE`` -> every value is at most the threshold; in particular this is
                 the case when the threshold equals the interval upper endpoint
                 (定假, strict comparison).
    ``UNKNOWN`` -> the interval still crosses the threshold and refinement
                 precision is exhausted (未定).
    """

    TRUE = "true"
    FALSE = "false"
    UNKNOWN = "unknown"

    @property
    def chinese(self) -> str:
        return {
            Verdict.TRUE: "定真",
            Verdict.FALSE: "定假",
            Verdict.UNKNOWN: "未定",
        }[self]

    @property
    def boolean(self) -> "bool | None":
        """The boolean answer the caller asked for, or ``None`` when undecided."""
        if self is Verdict.TRUE:
            return True
        if self is Verdict.FALSE:
            return False
        return None


def decide(interval: Interval, threshold: object) -> Verdict:
    """Decide ``value > threshold`` from a propagated closed interval.

    Rules (exact rational arithmetic):

    * ``interval.lo > threshold``            -> :data:`Verdict.TRUE`
    * ``interval.hi <= threshold``           -> :data:`Verdict.FALSE`
      (the equality ``threshold == interval.hi`` is decisive false because the
      comparison is strict and the interval is closed)
    * otherwise the interval straddles the threshold -> :data:`Verdict.UNKNOWN`
    """
    t = to_fraction(threshold)  # type: ignore[arg-type]
    if interval.lo > t:
        return Verdict.TRUE
    if interval.hi <= t:
        return Verdict.FALSE
    return Verdict.UNKNOWN


@dataclass(frozen=True)
class ReadRecord:
    """One actually performed refinement read."""

    step: int
    input_id: str
    branch_index: int
    cost: Fraction
    interval: Interval
    depth: int

    def __repr__(self) -> str:
        return (
            f"ReadRecord(step={self.step}, input={self.input_id!r}, "
            f"branch={self.branch_index}, cost={self.cost}, "
            f"interval={self.interval}, depth={self.depth})"
        )


@dataclass(frozen=True)
class QueryResult:
    """Everything the caller needs after one threshold query."""

    verdict: Verdict
    threshold: Fraction
    interval: Interval
    """Propagated interval of the numeric expression at the final knowledge."""
    cost: Fraction
    """Total cost of the reads performed *during this query*."""
    reads: Tuple[ReadRecord, ...]
    planned_worst_case_cost: Fraction
    """Minimax worst-case total future cost computed when the query started."""

    @property
    def decided(self) -> bool:
        return self.verdict is not Verdict.UNKNOWN

    @property
    def boolean(self) -> "bool | None":
        return self.verdict.boolean

    def summary(self) -> str:
        lines = [
            f"verdict={self.verdict.chinese} ({self.verdict.value})",
            f"threshold={self.threshold}",
            f"expression_interval={self.interval}",
            f"query_cost={self.cost} (planned_worst_case={self.planned_worst_case_cost})",
            f"reads={len(self.reads)}",
        ]
        for record in self.reads:
            lines.append(
                f"  #{record.step} {record.input_id} branch[{record.branch_index}] "
                f"cost={record.cost} -> {record.interval} (depth={record.depth})"
            )
        return "\n".join(lines)
