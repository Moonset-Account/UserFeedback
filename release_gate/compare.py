"""Comparison of two restricted initial classifications on one test sequence."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

from .engine import ProgressRecord, StepView, simulate
from .state_machine import HIDDEN, Classification, StateMachine


@dataclass(frozen=True)
class InconsistencyReport:
    """Earliest query step at which two classifications differ publicly."""

    first_divergent_step: Optional[int]
    query: Optional[str]
    left_classification: str
    right_classification: str
    left_visible_values: Optional[frozenset]
    right_visible_values: Optional[frozenset]
    left_record: ProgressRecord
    right_record: ProgressRecord
    full_return_sets_identical: bool

    @property
    def consistent(self) -> bool:
        return self.first_divergent_step is None

    def to_dict(self) -> dict:
        """JSON-serialisable view of the report (sets become sorted lists)."""

        def normalise(value: object) -> object:
            if isinstance(value, frozenset):
                return [normalise(v) for v in sorted(value, key=_sort_key)]
            if isinstance(value, tuple):
                return [normalise(v) for v in value]
            if isinstance(value, _HiddenType):
                return None
            return value

        return {
            "consistent": self.consistent,
            "first_divergent_step": self.first_divergent_step,
            "query": self.query,
            "left_classification": self.left_classification,
            "right_classification": self.right_classification,
            "left_visible_values": normalise(self.left_visible_values),
            "right_visible_values": normalise(self.right_visible_values),
            "full_return_sets_identical": self.full_return_sets_identical,
            "left_full_returns": normalise(self.left_record.feasible_full_returns),
            "right_full_returns": normalise(self.right_record.feasible_full_returns),
        }

    def format_text(self) -> str:
        """Human-readable Chinese summary including the public progress record."""
        lines = [
            f"分类 {self.left_classification!r} 与 {self.right_classification!r} "
            f"在测试序列上的发布前比对",
        ]
        for record in (self.left_record, self.right_record):
            lines.append(f"- 分类 {record.classification!r}:")
            lines.append(
                "  初始可能状态: " + _fmt_set(record.possible_initial_states)
            )
            if not record.steps:
                lines.append("  (空查询序列，无公开返回)")
                continue
            for step in record.steps:
                lines.append(
                    f"  第 {step.step} 次查询 {step.query!r}: "
                    f"可见返回={_fmt_set(step.visible_values)}, "
                    f"合法整串返回数={len(step.feasible_returns)}, "
                    f"可能状态={_fmt_set(step.possible_states)}"
                )
            lines.append(
                "  终态可能集合: " + _fmt_set(record.possible_final_states)
            )
            lines.append(
                "  可出现的完整公开返回串: "
                + _fmt_set(record.feasible_full_returns)
            )

        if self.consistent:
            lines.append(
                "结论: 两种受限初始分类在整串测试序列上可见返回完全一致，验收通过。"
            )
        else:
            lines.append(
                f"结论: 最早不一致出现在第 {self.first_divergent_step} 次查询 "
                f"{self.query!r}。"
            )
            lines.append(
                f"  {self.left_classification!r} 可见: "
                f"{_fmt_set(self.left_visible_values)}"
            )
            lines.append(
                f"  {self.right_classification!r} 可见: "
                f"{_fmt_set(self.right_visible_values)}"
            )
        if not self.full_return_sets_identical:
            lines.append("附注: 两侧按同一条合法路径出现的完整返回串集合也不同。")
        return "\n".join(lines)


_HiddenType = type(HIDDEN)


def _sort_key(value: object) -> object:
    if isinstance(value, _HiddenType):
        return (0, "")
    if isinstance(value, tuple):
        return (1, tuple(_sort_key(v) for v in value))
    return (1, value)


def _fmt_set(values: object) -> str:
    if isinstance(values, frozenset):
        rendered = [
            "<hidden>" if isinstance(v, _HiddenType) else repr(v)
            for v in sorted(values, key=_sort_key)
        ]
        return "{" + ", ".join(rendered) + "}"
    return repr(values)


def compare_classifications(
    machine: StateMachine,
    left: Classification,
    right: Classification,
    query_sequence: Sequence[str],
) -> InconsistencyReport:
    """Compare the visible returns of two classifications on one shared sequence.

    The earliest step whose per-step set of contract-allowed visible values
    differs is reported. Every listed return string is carried by a concrete
    legal path, including internal-event interleavings.
    """
    left_record = simulate(machine, left, query_sequence)
    right_record = simulate(machine, right, query_sequence)

    first_step: Optional[int] = None
    divergent_query: Optional[str] = None
    left_visible: Optional[frozenset] = None
    right_visible: Optional[frozenset] = None

    for left_step, right_step in _zip_steps(left_record, right_record):
        if left_step.visible_values != right_step.visible_values:
            first_step = left_step.step
            divergent_query = left_step.query
            left_visible = left_step.visible_values
            right_visible = right_step.visible_values
            break

    return InconsistencyReport(
        first_divergent_step=first_step,
        query=divergent_query,
        left_classification=left.name,
        right_classification=right.name,
        left_visible_values=left_visible,
        right_visible_values=right_visible,
        left_record=left_record,
        right_record=right_record,
        full_return_sets_identical=(
            left_record.feasible_full_returns == right_record.feasible_full_returns
        ),
    )


def _zip_steps(
    left_record: ProgressRecord, right_record: ProgressRecord
) -> Sequence[tuple[StepView, StepView]]:
    return tuple(zip(left_record.steps, right_record.steps, strict=True))
