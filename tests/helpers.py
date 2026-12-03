"""Independent verification helpers for the planner tests.

The helpers in this module deliberately re-implement the cost model from
scratch (brute-force enumeration and an independent plan validator) instead of
reusing engine internals, so that an engine bug cannot validate itself.
"""

from __future__ import annotations

from itertools import product
from typing import Optional

from hmplanner.model import Plan, PlannerInstance


def _mask(pages) -> int:
    mask = 0
    for page in pages:
        mask |= 1 << page
    return mask


def brute_force_min_cost(instance: PlannerInstance) -> Optional[int]:
    """Enumerate every layout sequence and return the minimum total cost.

    The round-zero layout is fixed to the given initial layout: no migration
    phase exists before the first round.  Returns ``None`` when every
    sequence violates a bandwidth constraint (including the final flush).
    """
    inst = instance
    n = inst.num_pages
    full = (1 << n) - 1
    capacity = inst.fast_capacity
    limit = inst.bandwidth_limit
    rounds = inst.num_rounds

    admissible = [
        mask for mask in range(full + 1) if mask.bit_count() <= capacity
    ]
    initial_fast = _mask(inst.initial_fast)
    initial_dirty = _mask(inst.initial_dirty)
    write_masks = [_mask(_written_pages(rnd.writes)) for rnd in inst.accesses]

    best: Optional[int] = None
    for tail in product(admissible, repeat=rounds - 1):
        fast_masks = (initial_fast,) + tail
        dirty = initial_dirty
        total = 0
        feasible = True

        for t in range(rounds):
            fast = fast_masks[t]
            rnd = inst.accesses[t]
            for page in range(n):
                if fast & (1 << page):
                    total += rnd.reads[page] * inst.fast_read_cost
                    total += rnd.writes[page] * inst.fast_write_cost
                else:
                    total += rnd.reads[page] * inst.slow_read_cost
                    total += rnd.writes[page] * inst.slow_write_cost

            dirty_after = (dirty | write_masks[t]) & fast

            if t == rounds - 1:
                flush_bw = dirty_after.bit_count()
                if flush_bw > limit:
                    feasible = False
                    break
                total += flush_bw * inst.writeback_cost
                continue

            next_fast = fast_masks[t + 1]
            demoted = fast & ~next_fast & full
            promoted = next_fast & ~fast & full
            dirty_demoted = demoted & dirty_after
            bandwidth = (
                promoted.bit_count()
                + demoted.bit_count()
                + dirty_demoted.bit_count()
            )
            if bandwidth > limit:
                feasible = False
                break
            total += (
                promoted.bit_count() + demoted.bit_count()
            ) * inst.migrate_cost
            total += dirty_demoted.bit_count() * inst.writeback_cost
            dirty = dirty_after & next_fast

        if feasible and (best is None or total < best):
            best = total
    return best


def _written_pages(writes) -> list[int]:
    return [page for page, count in enumerate(writes) if count > 0]


def validate_plan(instance: PlannerInstance, plan: Plan) -> None:
    """Assert that ``plan`` respects every model rule and its bookkeeping."""
    inst = instance
    n = inst.num_pages
    full = (1 << n) - 1

    assert len(plan.rounds) == inst.num_rounds
    assert len(plan.phases) == inst.num_rounds  # migrations + final flush

    total_access = 0
    total_migration = 0
    total_bandwidth = 0

    for t, layout in enumerate(plan.rounds):
        fast = _mask(layout.fast_pages)
        dirty_before = _mask(layout.dirty_before)
        dirty_after = _mask(layout.dirty_after)

        assert fast.bit_count() <= inst.fast_capacity
        assert dirty_before & ~fast & full == 0
        if t == 0:
            assert fast == _mask(inst.initial_fast)
            assert dirty_before == _mask(inst.initial_dirty)
        else:
            previous = plan.rounds[t - 1]
            assert dirty_before == (
                _mask(previous.dirty_after) & fast
            ), f"dirty bits not carried correctly into round {t}"

        expected_after = (dirty_before | _mask(
            _written_pages(layout.write_counts)
        )) & fast
        assert dirty_after == expected_after

        rnd = inst.accesses[t]
        assert tuple(layout.read_counts) == tuple(rnd.reads)
        assert tuple(layout.write_counts) == tuple(rnd.writes)
        expected_access = 0
        for page in range(n):
            if fast & (1 << page):
                expected_access += rnd.reads[page] * inst.fast_read_cost
                expected_access += rnd.writes[page] * inst.fast_write_cost
            else:
                expected_access += rnd.reads[page] * inst.slow_read_cost
                expected_access += rnd.writes[page] * inst.slow_write_cost
        assert layout.access_cost == expected_access
        total_access += expected_access

    for t, phase in enumerate(plan.phases[:-1]):
        assert phase.kind == "migration"
        assert phase.phase_index == t
        fast = _mask(plan.rounds[t].fast_pages)
        next_fast = _mask(plan.rounds[t + 1].fast_pages)
        dirty_after = _mask(plan.rounds[t].dirty_after)

        promotions = _mask(phase.promotions)
        clean_demotions = _mask(phase.clean_demotions)
        dirty_demotions = _mask(phase.dirty_demotions)
        writebacks = _mask(phase.writebacks)

        assert promotions == (next_fast & ~fast & full)
        demoted = fast & ~next_fast & full
        assert clean_demotions | dirty_demotions == demoted
        assert clean_demotions & dirty_demotions == 0
        assert dirty_demotions == (demoted & dirty_after)
        assert writebacks == dirty_demotions

        expected_bw = (
            promotions.bit_count()
            + demoted.bit_count()
            + dirty_demotions.bit_count()
        )
        assert phase.bandwidth_used == expected_bw
        assert phase.bandwidth_used <= phase.bandwidth_limit == inst.bandwidth_limit
        expected_cost = (
            promotions.bit_count() + demoted.bit_count()
        ) * inst.migrate_cost + dirty_demotions.bit_count() * inst.writeback_cost
        assert phase.migration_cost == expected_cost
        total_migration += expected_cost
        total_bandwidth += expected_bw

    flush = plan.phases[-1]
    assert flush.kind == "flush"
    assert flush.phase_index == inst.num_rounds - 1
    last_dirty = _mask(plan.rounds[-1].dirty_after)
    assert _mask(flush.writebacks) == last_dirty
    assert flush.bandwidth_used == last_dirty.bit_count()
    assert flush.bandwidth_used <= flush.bandwidth_limit == inst.bandwidth_limit
    assert flush.migration_cost == last_dirty.bit_count() * inst.writeback_cost
    assert flush.promotions == ()
    assert flush.clean_demotions == ()
    assert flush.dirty_demotions == ()
    total_migration += flush.migration_cost
    total_bandwidth += flush.bandwidth_used

    assert plan.total_access_cost == total_access
    assert plan.total_migration_cost == total_migration
    assert plan.total_bandwidth == total_bandwidth
    assert plan.total_cost == total_access + total_migration
