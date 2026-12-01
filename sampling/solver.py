"""Exact solver: per-core dynamic programming plus budgeted global combine.

Optimization order (lexicographic, per the specification):

1. every target sample must be covered (feasibility constraint);
2. minimize irrelevant interrupts (matches on non-target accesses);
3. among those, minimize slot reprogrammings at epoch boundaries, subject to
   ``reprogram_budget``.

A core's first slot programming is reported separately as *initial writes*;
only slot writes at later context-switch / mapping boundaries count as
reprograms.  Slots that keep the same :class:`SlotConfig` across consecutive
active epochs need no rewrite (``|L_new \\\\ L_prev|`` writes).  Explicitly
clearing a slot never improves any objective, so layouts only contain the
slots that are actively used.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple

from .epochs import build_epochs, count_context_switches, is_target
from .model import (
    AccessSample,
    CorePlan,
    Epoch,
    Mapping,
    SampleAttribution,
    ScheduleSegment,
    SlotConfig,
    SolveResult,
    TargetRegion,
)
from .slots import InfeasibleError, candidate_slots, enumerate_layouts, evaluate_layout

DEFAULT_MAX_SLOT_LOG2 = 14
DEFAULT_LAYOUT_CAP = 200_000
DEFAULT_OPTION_CAP = 5_000
DEFAULT_COMBINE_CAP = 200_000


def _layout_key(layout: FrozenSet[SlotConfig]) -> Tuple[Tuple[int, int, str], ...]:
    return tuple(sorted((s.base, s.size, s.kind) for s in layout))


@dataclass(frozen=True)
class _State:
    layout: FrozenSet[SlotConfig]
    irrelevant: int
    reprograms: int
    initial_writes: int
    interrupts: int
    history: Tuple[FrozenSet[SlotConfig], ...]  # one layout per processed active epoch


@dataclass(frozen=True)
class _CoreOption:
    core: int
    active_epochs: Tuple[int, ...]
    history: Tuple[FrozenSet[SlotConfig], ...]
    irrelevant: int
    reprograms: int
    initial_writes: int
    interrupts: int


def _target_flags(epoch: Epoch, targets: Sequence[TargetRegion]) -> List[bool]:
    flags: List[bool] = []
    for sample in epoch.samples:
        paddr = epoch.translate(sample.vaddr)
        flags.append(is_target(paddr, targets))
    return flags


def _solve_core(
    core: int,
    epochs: Sequence[Epoch],
    targets: Sequence[TargetRegion],
    slots_per_core: int,
    max_slot_log2: int,
    layout_cap: int,
    option_cap: int,
) -> Tuple[_CoreOption, ...]:
    active = [e for e in epochs if e.core == core]
    if not active:
        return (
            _CoreOption(
                core=core,
                active_epochs=(),
                history=(),
                irrelevant=0,
                reprograms=0,
                initial_writes=0,
                interrupts=0,
            ),
        )

    # Per-epoch feasible layouts (must cover every target sample of the epoch).
    epoch_layouts: List[List[FrozenSet[SlotConfig]]] = []
    epoch_eval: List[Dict[FrozenSet[SlotConfig], Tuple[int, int]]] = []
    for epoch in active:
        flags = _target_flags(epoch, targets)
        va_target = {
            (s.vaddr, s.kind): flag for s, flag in zip(epoch.samples, flags)
        }
        candidates = candidate_slots(epoch, va_target, max_slot_log2)
        layouts = enumerate_layouts(candidates, slots_per_core, layout_cap)
        target_total = sum(flags)
        evals: Dict[FrozenSet[SlotConfig], Tuple[int, int, int]] = {}
        for layout in layouts:
            interrupts, irrelevant, covered = evaluate_layout(layout, epoch, flags)
            if covered == target_total:
                evals[layout] = (interrupts, irrelevant, covered)
        if not evals:
            raise InfeasibleError(
                f"core {core}: cannot cover all target samples in epoch "
                f"{epoch.index} with {slots_per_core} slot(s)"
            )
        # Local dominance: drop a layout when another covering layout raises
        # no more interrupts (hence no more irrelevant ones either) and is a
        # strict subset of slots.  The superset can never improve any
        # objective and only costs more writes.
        feasible_items = sorted(
            evals.items(), key=lambda kv: (len(kv[0]), _layout_key(kv[0]))
        )
        kept: List[FrozenSet[SlotConfig]] = []
        for layout, (interrupts, _irr, _cov) in feasible_items:
            dominated = any(
                other <= layout and evals[other][0] <= interrupts
                for other in kept
            )
            if not dominated:
                kept.append(layout)
        kept.sort(key=_layout_key)
        epoch_layouts.append(kept)
        epoch_eval.append({l: (evals[l][0], evals[l][1]) for l in kept})

    # DP over active epochs.
    states: List[_State] = []
    for layout in epoch_layouts[0]:
        interrupts, irrelevant = epoch_eval[0][layout]
        states.append(
            _State(
                layout=layout,
                irrelevant=irrelevant,
                reprograms=0,
                initial_writes=len(layout),
                interrupts=interrupts,
                history=(layout,),
            )
        )

    for step in range(1, len(active)):
        best_by_layout: Dict[FrozenSet[SlotConfig], List[_State]] = {}
        for prev in states:
            for layout in epoch_layouts[step]:
                writes = len(layout - prev.layout)
                interrupts, irrelevant = epoch_eval[step][layout]
                cand = _State(
                    layout=layout,
                    irrelevant=prev.irrelevant + irrelevant,
                    reprograms=prev.reprograms + writes,
                    initial_writes=prev.initial_writes,
                    interrupts=prev.interrupts + interrupts,
                    history=prev.history + (layout,),
                )
                bucket = best_by_layout.setdefault(layout, [])
                # Pareto prune within identical ending layout:
                # (irrelevant, reprograms) dominance; initial_writes is fixed
                # per chain start and interrupts cannot decrease when
                # irrelevant does not (both count the same matched samples).
                dominated = False
                kept: List[_State] = []
                for other in bucket:
                    if (
                        other.irrelevant <= cand.irrelevant
                        and other.reprograms <= cand.reprograms
                        and (
                            other.irrelevant < cand.irrelevant
                            or other.reprograms < cand.reprograms
                        )
                    ):
                        dominated = True
                        break
                if dominated:
                    continue
                for other in bucket:
                    if (
                        cand.irrelevant <= other.irrelevant
                        and cand.reprograms <= other.reprograms
                        and (
                            cand.irrelevant < other.irrelevant
                            or cand.reprograms < other.reprograms
                        )
                    ):
                        continue  # other gets dropped
                    kept.append(other)
                kept.append(cand)
                bucket[:] = kept
        states = [s for bucket in best_by_layout.values() for s in bucket]

        # Global Pareto pruning across ending layouts.  This is safe because
        # the objectives are lexicographic: if state A already has no more
        # irrelevant interrupts and no more reprograms than state B, every
        # continuation from B is matched or beaten by the same continuation
        # from A (transition writes depend only on the two layout sets, and
        # the global tie-break is applied after optimum costs are fixed).
        pareto: List[_State] = []
        for state in sorted(
            states, key=lambda s: (s.irrelevant, s.reprograms, _layout_key(s.layout))
        ):
            if any(
                p.irrelevant <= state.irrelevant and p.reprograms <= state.reprograms
                for p in pareto
            ):
                continue
            pareto.append(state)
        states = pareto
        if len(states) > option_cap:
            raise InfeasibleError(
                f"core {core}: DP state count exceeded safety cap {option_cap}"
            )

    # Nondominated end states across layouts form the core's option frontier.
    options: List[_CoreOption] = []
    active_idx = tuple(e.index for e in active)
    ordered = sorted(
        states,
        key=lambda s: (s.irrelevant, s.reprograms, _layout_key(s.layout)),
    )
    frontier: List[_State] = []
    for state in ordered:
        if any(
            f.irrelevant <= state.irrelevant and f.reprograms <= state.reprograms
            for f in frontier
        ):
            continue
        frontier.append(state)
        options.append(
            _CoreOption(
                core=core,
                active_epochs=active_idx,
                history=state.history,
                irrelevant=state.irrelevant,
                reprograms=state.reprograms,
                initial_writes=state.initial_writes,
                interrupts=state.interrupts,
            )
        )
        if len(options) > option_cap:
            raise InfeasibleError(
                f"core {core}: option frontier exceeded safety cap {option_cap}"
            )
    return tuple(options)


def _expand_layouts(
    epochs: Sequence[Epoch], option: _CoreOption
) -> List[FrozenSet[SlotConfig]]:
    """Fill idle epochs by inheriting the most recent active layout."""
    layouts: List[FrozenSet[SlotConfig]] = []
    current: FrozenSet[SlotConfig] = frozenset()
    active_pos = 0
    for epoch in epochs:
        if active_pos < len(option.active_epochs) and epoch.index == option.active_epochs[active_pos]:
            current = option.history[active_pos]
            active_pos += 1
        layouts.append(current)
    return layouts


def solve(
    schedule: Sequence[ScheduleSegment],
    mappings: Sequence[Mapping],
    targets: Sequence[TargetRegion],
    samples: Sequence[AccessSample],
    slots_per_core: int,
    reprogram_budget: Optional[int] = None,
    max_slot_log2: int = DEFAULT_MAX_SLOT_LOG2,
    layout_cap: int = DEFAULT_LAYOUT_CAP,
    option_cap: int = DEFAULT_OPTION_CAP,
    combine_cap: int = DEFAULT_COMBINE_CAP,
) -> SolveResult:
    """Compute the lexicographically optimal per-core slot layouts.

    Raises :class:`InfeasibleError` when full coverage is impossible with the
    available slots or when every covering plan exceeds ``reprogram_budget``.
    """
    if slots_per_core <= 0:
        raise ValueError("slots_per_core must be positive")
    if reprogram_budget is not None and reprogram_budget < 0:
        raise ValueError("reprogram_budget must be >= 0 or None")

    epochs = build_epochs(schedule, mappings, samples)
    cores = sorted({e.core for e in epochs})

    core_options: Dict[int, Tuple[_CoreOption, ...]] = {}
    for core in cores:
        core_options[core] = _solve_core(
            core=core,
            epochs=epochs,
            targets=targets,
            slots_per_core=slots_per_core,
            max_slot_log2=max_slot_log2,
            layout_cap=layout_cap,
            option_cap=option_cap,
        )

    best: Optional[Tuple[_CoreOption, ...]] = None
    best_key: Any = None
    examined = 0
    for combo in product(*(core_options[c] for c in cores)):
        examined += 1
        if examined > combine_cap:
            raise InfeasibleError(
                f"global combination search exceeded safety cap {combine_cap}"
            )
        total_irr = sum(o.irrelevant for o in combo)
        total_rep = sum(o.reprograms for o in combo)
        if reprogram_budget is not None and total_rep > reprogram_budget:
            continue
        # Deterministic tie-break after (irrelevant, reprograms): canonical
        # layout tuples, then initial writes / interrupts.
        key = (
            total_irr,
            total_rep,
            tuple(
                tuple(_layout_key(l) for l in o.history)
                for o in combo
            ),
            sum(o.initial_writes for o in combo),
            sum(o.interrupts for o in combo),
        )
        if best_key is None or key < best_key:
            best_key = key
            best = combo

    if best is None:
        raise InfeasibleError(
            "no covering layout satisfies the reprogram budget "
            f"{reprogram_budget}"
        )

    chosen = dict(zip(cores, best))

    # Reconstruct full per-epoch layouts and replay for attributions.
    expanded: Dict[int, List[FrozenSet[SlotConfig]]] = {
        c: _expand_layouts(epochs, chosen[c]) for c in cores
    }
    core_plans: List[CorePlan] = []
    for core in cores:
        option = chosen[core]
        core_plans.append(
            CorePlan(
                core=core,
                layouts=tuple(expanded[core]),
                initial_writes=option.initial_writes,
                reprograms=option.reprograms,
                interrupt_count=option.interrupts,
                irrelevant_interrupt_count=option.irrelevant,
            )
        )

    attributions: List[SampleAttribution] = []
    target_total = 0
    covered_total = 0
    for epoch in epochs:
        layout = expanded[epoch.core][epoch.index]
        for sample in epoch.samples:
            paddr = epoch.translate(sample.vaddr)
            target = is_target(paddr, targets)
            matched = tuple(
                sorted(
                    (s for s in layout if s.matches(sample.vaddr, sample.kind)),
                    key=lambda s: (s.base, s.size, s.kind),
                )
            )
            if target:
                target_total += 1
                if matched:
                    covered_total += 1
            attributions.append(
                SampleAttribution(
                    sample=sample,
                    epoch=epoch.index,
                    core=epoch.core,
                    tid=epoch.tid,
                    paddr=paddr,
                    is_target=target,
                    matched_slots=matched,
                    interrupt=bool(matched),
                )
            )

    if covered_total != target_total:  # defensive: solver invariant
        raise InfeasibleError("internal error: target coverage lost during replay")

    total_interrupts = sum(1 for a in attributions if a.interrupt)
    total_irrelevant = sum(1 for a in attributions if a.interrupt and not a.is_target)
    total_reprograms = sum(p.reprograms for p in core_plans)
    total_initial = sum(p.initial_writes for p in core_plans)

    return SolveResult(
        epochs=epochs,
        target_sample_count=target_total,
        covered_target_sample_count=covered_total,
        interrupt_count=total_interrupts,
        irrelevant_interrupt_count=total_irrelevant,
        reprograms=total_reprograms,
        initial_writes=total_initial,
        total_slot_writes=total_initial + total_reprograms,
        context_switches=count_context_switches(epochs),
        core_plans=tuple(core_plans),
        attributions=tuple(attributions),
        reprogram_budget=reprogram_budget,
    )
