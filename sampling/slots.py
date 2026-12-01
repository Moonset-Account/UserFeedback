"""Candidate slot generation and per-epoch replay evaluation."""

from __future__ import annotations

from itertools import combinations
from typing import Dict, FrozenSet, List, Sequence, Set, Tuple

from .model import Epoch, SlotConfig


class InfeasibleError(RuntimeError):
    """Raised when no slot layout can cover every target sample."""


def candidate_slots(
    epoch: Epoch,
    target_vaddrs: Dict[Tuple[int, str], bool],
    max_slot_log2: int,
) -> Tuple[SlotConfig, ...]:
    """All naturally aligned power-of-two slots covering >= 1 target sample.

    ``target_vaddrs`` maps ``(vaddr, kind)`` observed in this epoch to whether
    the translated access is a target access.  A slot which never matches a
    target sample can never help (it can only add irrelevant interrupts), so
    such slots are excluded without loss of optimality.
    """
    if max_slot_log2 < 0:
        raise ValueError("max_slot_log2 must be >= 0")
    slots: Set[SlotConfig] = set()
    max_size = 1 << max_slot_log2
    for (vaddr, kind), is_target in target_vaddrs.items():
        if not is_target:
            continue
        size = 1
        while size <= max_size:
            base = (vaddr // size) * size
            slots.add(SlotConfig(base=base, size=size, kind=kind))
            size <<= 1
    return tuple(sorted(slots, key=lambda s: (s.base, s.size, s.kind)))


def evaluate_layout(
    layout: FrozenSet[SlotConfig],
    epoch: Epoch,
    target_flags: Sequence[bool],
) -> Tuple[int, int, int]:
    """Replay one epoch under ``layout``.

    Returns ``(interrupts, irrelevant_interrupts, covered_targets)``.
    Multiple slots matching the same sample produce exactly one interrupt.
    """
    interrupts = 0
    irrelevant = 0
    covered = 0
    for sample, is_target in zip(epoch.samples, target_flags):
        matched = [s for s in layout if s.matches(sample.vaddr, sample.kind)]
        if matched:
            interrupts += 1
            if is_target:
                covered += 1
            else:
                irrelevant += 1
    return interrupts, irrelevant, covered


def enumerate_layouts(
    candidates: Sequence[SlotConfig],
    slots_per_core: int,
    cap: int,
) -> List[FrozenSet[SlotConfig]]:
    """Every subset of candidates of size 0..slots_per_core, capped for safety."""
    layouts: List[FrozenSet[SlotConfig]] = [frozenset()]
    for r in range(1, min(slots_per_core, len(candidates)) + 1):
        for combo in combinations(candidates, r):
            layouts.append(frozenset(combo))
            if len(layouts) > cap:
                raise InfeasibleError(
                    f"candidate layout enumeration exceeded safety cap {cap}; "
                    "reduce max_slot_log2 or the trace size"
                )
    return layouts
