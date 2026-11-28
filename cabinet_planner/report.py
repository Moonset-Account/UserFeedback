"""Human-readable reporting for a planned (or failed) re-wiring job."""

from __future__ import annotations

from typing import Mapping

from .loads import format_quantity
from .model import Scenario
from .planner import PlanResult, SearchStatus, SlotLoad, slot_headroom


_STATUS_TEXT = {
    SearchStatus.OK: "ok",
    SearchStatus.START_UNSAFE: "start unsafe",
    SearchStatus.TARGET_UNSAFE: "target unsafe",
    SearchStatus.BOTH_UNSAFE: "start and target unsafe",
    SearchStatus.UNREACHABLE: "unreachable",
}


def _slot_label(slot: SlotLoad, total_moves: int) -> str:
    if slot.slot == 0:
        return "start"
    if slot.slot > total_moves:
        return "settled"
    if slot.surging is None:
        return "run"
    return f"surge {slot.surging}"


def _fmt_load_map(scenario: Scenario, load: Mapping[tuple[str, int], object]) -> str:
    parts = []
    for (feeder, phase), value in sorted(load.items()):
        parts.append(
            f"{feeder}/L{phase}={format_quantity(value)}"
            f"/{format_quantity(scenario.limit(feeder, phase))}"
        )
    return " ".join(parts)


def format_plan(result: PlanResult) -> str:
    """Multi-line report: the sequence, every slot's loads, and the tightest point."""
    lines: list[str] = [f"status: {_STATUS_TEXT.get(result.status, result.status)}"]
    if result.status != SearchStatus.OK:
        for item in result.diagnosis:
            lines.append(f"  why: {item}")
        if result.explored:
            lines.append(f"  explored: {result.explored} safe wirings")
        return "\n".join(lines)

    total = len(result.moves)
    lines.append(f"moves: {total}")
    for move in result.moves:
        lines.append("  " + move.describe())
    lines.append("slots:")
    for slot in result.slots:
        label = _slot_label(slot, total)
        lines.append(
            f"  slot {slot.slot} ({label}) nominal  "
            f"{_fmt_load_map(result.scenario, slot.nominal)}"
        )
        for faulted, fault in sorted(slot.faults.items()):
            lines.append(
                f"  slot {slot.slot} ({label}) fault {faulted!r} 当拍  "
                f"{_fmt_load_map(result.scenario, fault.now)}"
            )
            lines.append(
                f"  slot {slot.slot} ({label}) fault {faulted!r} 下一拍 "
                f"{_fmt_load_map(result.scenario, fault.next)}"
            )
    tightest = result.tightest()
    if tightest is not None:
        lines.append("tightest headroom: " + tightest.describe())
    return "\n".join(lines)


def format_headroom_table(result: PlanResult) -> str:
    """One line per slot showing its minimum spare, feeder/phase and situation."""
    total = len(result.moves)
    lines = ["slot  label        min-spare  feeder/phase  situation"]
    for slot in result.slots:
        head = slot_headroom(result.scenario, slot)
        lines.append(
            f"{slot.slot:<5} {_slot_label(slot, total):<12} "
            f"{format_quantity(head.spare):>9}  "
            f"{head.feeder}/L{head.phase:<6} {head.situation}"
        )
    return "\n".join(lines)


def format_fault_replay(result: PlanResult) -> str:
    """For every slot, list the load under each single-feeder fault (both beats)."""
    if result.status != SearchStatus.OK:
        return format_plan(result)
    return "\n".join(
        _slot_replay_line(result.scenario, slot) for slot in result.slots
    )


def _load_bits(scenario: Scenario, load: Mapping[tuple[str, int], object]) -> str:
    bits = []
    for (feeder, phase), value in sorted(load.items()):
        if value == 0:
            continue
        bits.append(
            f"{feeder}/L{phase}={format_quantity(value)}"
            f"<={format_quantity(scenario.limit(feeder, phase))}"
        )
    return " ".join(bits) or "(no load)"


def _slot_replay_line(scenario: Scenario, slot: SlotLoad) -> str:
    head = slot_headroom(scenario, slot)
    lines = [
        f"slot {slot.slot}: nominal {_load_bits(scenario, slot.nominal)}"
        f" | tightest {head.feeder}/L{head.phase} {head.situation}"
        f" spare {format_quantity(head.spare)}"
    ]
    for faulted, fault in sorted(slot.faults.items()):
        lines.append(
            f"    if {faulted} trips -> 当拍 {_load_bits(scenario, fault.now)}"
            f" / 下一拍 {_load_bits(scenario, fault.next)}"
        )
    return "\n".join(lines)


def headroom_rows(result: PlanResult) -> list[dict]:
    """Structured version of the headroom table, for JSON output."""
    return [
        {
            "slot": slot.slot,
            "surging": slot.surging,
            "spare": str(head.spare),
            "feeder": head.feeder,
            "phase": head.phase,
            "situation": head.situation,
        }
        for slot, head in ((s, slot_headroom(result.scenario, s)) for s in result.slots)
    ]


__all__ = [
    "format_fault_replay",
    "format_headroom_table",
    "format_plan",
    "headroom_rows",
]
