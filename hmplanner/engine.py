"""Exact placement planner based on dynamic programming over (fast, dirty) states.

State representation
--------------------

With at most :data:`hmplanner.model.MAX_PAGES` pages, every set of pages is
encoded as a bit mask.  A DP state is the pair ``(fast_mask, dirty_mask)``
with the invariant ``dirty_mask & ~fast_mask == 0``:

* ``fast_mask`` selects the pages resident in the fast tier during a round;
* ``dirty_mask`` selects the fast pages whose in-memory copy is newer than
  the slow-tier copy.

Each round is expanded in two sub-steps.

1. **Access sub-step** (round-entry -> round-exit): the layout is fixed;
   writes served from the fast tier set the corresponding dirty bits.
2. **Migration sub-step** (round-exit -> next round-entry, skipped after the
   last round): demotions and promotions are applied under the per-phase
   bandwidth limit.  A dirty demotion consumes two bandwidth units
   (writeback plus migration), every other move one.  Promoted pages enter
   the fast tier clean; carried-over pages keep their dirty bits.

After the last round every still-dirty fast page must be flushed; this final
flush also consumes bandwidth and is bounded by the same limit.
"""

from __future__ import annotations

from .model import (
    AccessRound,
    PhaseReport,
    Plan,
    PlannerInstance,
    RoundLayout,
)

INF = -1  # sentinel used inside the DP cost arrays


class NoFeasiblePlanError(RuntimeError):
    """Raised when no plan can satisfy the bandwidth/capacity constraints."""


def _submasks(mask: int):
    """Yield every submask of ``mask`` (including 0 and ``mask`` itself)."""
    sub = mask
    while True:
        yield sub
        if sub == 0:
            break
        sub = (sub - 1) & mask


def _bits(mask: int) -> tuple[int, ...]:
    pages: list[int] = []
    bit = 0
    while mask:
        if mask & 1:
            pages.append(bit)
        mask >>= 1
        bit += 1
    return tuple(pages)


def _mask(pages) -> int:
    mask = 0
    for page in pages:
        mask |= 1 << page
    return mask


class _Engine:
    def __init__(self, instance: PlannerInstance) -> None:
        self.inst = instance
        n = instance.num_pages
        self.n_pages = n
        self.full_mask = (1 << n) - 1
        capacity = instance.fast_capacity

        # All admissible (fast, dirty) states, ordered by masks so that tie
        # breaks deterministically prefer the numerically smallest masks.
        self.states: list[tuple[int, int]] = []
        self.index: dict[tuple[int, int], int] = {}
        self.fast_masks = [
            mask
            for mask in range(self.full_mask + 1)
            if mask.bit_count() <= capacity
        ]
        for fast_mask in self.fast_masks:
            for dirty_mask in _submasks(fast_mask):
                idx = len(self.states)
                self.states.append((fast_mask, dirty_mask))
                self.index[(fast_mask, dirty_mask)] = idx
        self.state_count = len(self.states)

        # Fast-tier layout transitions, independent of rounds and dirty bits.
        self.layout_moves: dict[int, list[tuple[int, int, int]]] = {}
        for fast_mask in self.fast_masks:
            moves: list[tuple[int, int, int]] = []
            for next_fast in self.fast_masks:
                demote = fast_mask & ~next_fast & self.full_mask
                promote = next_fast & ~fast_mask & self.full_mask
                moves.append((next_fast, demote, promote))
            self.layout_moves[fast_mask] = moves

        # Per-round write masks and access cost of every admissible layout.
        self.write_masks: list[int] = []
        self.access_costs: list[list[int]] = []
        for rnd in instance.accesses:
            write_mask = 0
            for page, writes in enumerate(rnd.writes):
                if writes:
                    write_mask |= 1 << page
            self.write_masks.append(write_mask)
            self.access_costs.append(
                [
                    self._access_cost(rnd, fast_mask)
                    for fast_mask, _ in self.states
                ]
            )

    def _access_cost(self, rnd: AccessRound, fast_mask: int) -> int:
        inst = self.inst
        total = 0
        for page in range(self.n_pages):
            reads = rnd.reads[page]
            writes = rnd.writes[page]
            if fast_mask & (1 << page):
                total += reads * inst.fast_read_cost
                total += writes * inst.fast_write_cost
            else:
                total += reads * inst.slow_read_cost
                total += writes * inst.slow_write_cost
        return total

    def solve(self) -> Plan:
        inst = self.inst
        initial_idx = self.index[
            (_mask(inst.initial_fast), _mask(inst.initial_dirty))
        ]

        # Costs and reachable states for the current round-entry layer.
        entry_costs = [INF] * self.state_count
        entry_costs[initial_idx] = 0
        entry_states = [initial_idx]

        # entry_back[t] maps a round-t entry state to the round-(t-1) *exit*
        # state that reached it through the migration phase (t >= 1 only).
        entry_back: list[list[int]] = []
        # exit_back[t] maps a round-t exit state to its round-t entry state.
        exit_back: list[list[int]] = []

        rounds = inst.num_rounds
        for t in range(rounds):
            write_mask = self.write_masks[t]
            round_costs = self.access_costs[t]
            is_last_round = t == rounds - 1

            # Sub-step 1: serve the accesses; the layout cannot change.
            exit_costs = [INF] * self.state_count
            back = [-1] * self.state_count
            for entry_idx in entry_states:
                fast_mask, dirty_mask = self.states[entry_idx]
                dirty_after = (dirty_mask | write_mask) & fast_mask
                exit_idx = self.index[(fast_mask, dirty_after)]
                self._relax(
                    exit_costs,
                    back,
                    exit_idx,
                    entry_idx,
                    entry_costs[entry_idx] + round_costs[entry_idx],
                )
            exit_back.append(back)

            if is_last_round:
                final_exit_costs = exit_costs
                break

            # Sub-step 2: the inter-round migration phase.
            next_entry_costs = [INF] * self.state_count
            next_back = [-1] * self.state_count
            for exit_idx, exit_cost in enumerate(exit_costs):
                if exit_cost == INF:
                    continue
                fast_mask, dirty_after = self.states[exit_idx]
                for next_fast, demote, promote in self.layout_moves[fast_mask]:
                    dirty_demote = demote & dirty_after
                    # Promotion: 1 unit. Clean demotion: 1 unit.
                    # Dirty demotion: writeback (1) + migration (1) = 2.
                    bandwidth = (
                        promote.bit_count()
                        + demote.bit_count()
                        + dirty_demote.bit_count()
                    )
                    if bandwidth > inst.bandwidth_limit:
                        continue
                    migration_cost = (
                        (promote.bit_count() + demote.bit_count())
                        * inst.migrate_cost
                        + dirty_demote.bit_count() * inst.writeback_cost
                    )
                    # Carried-over pages keep their dirty bit; promoted pages
                    # enter the fast tier clean.  Nothing cleans a page that
                    # stays resident, so the next dirty set is exact.
                    next_idx = self.index[
                        (next_fast, next_fast & dirty_after)
                    ]
                    self._relax(
                        next_entry_costs,
                        next_back,
                        next_idx,
                        exit_idx,
                        exit_cost + migration_cost,
                    )

            entry_back.append(next_back)
            entry_costs = next_entry_costs
            entry_states = [
                i for i, cost in enumerate(entry_costs) if cost != INF
            ]
            if not entry_states:
                raise NoFeasiblePlanError(
                    f"no reachable layout after round {t + 1} within the "
                    "bandwidth limit"
                )

        # Pick the last round's exit state, adding the mandatory final flush.
        best_exit = -1
        best_total = INF
        best_flush_bw = 0
        for exit_idx, exit_cost in enumerate(final_exit_costs):
            if exit_cost == INF:
                continue
            _, dirty_mask = self.states[exit_idx]
            flush_bw = dirty_mask.bit_count()
            if flush_bw > inst.bandwidth_limit:
                continue
            total = exit_cost + flush_bw * inst.writeback_cost
            if best_total == INF or total < best_total:
                best_total = total
                best_exit = exit_idx
                best_flush_bw = flush_bw
        if best_exit == -1:
            raise NoFeasiblePlanError(
                "final dirty pages cannot be flushed within the bandwidth limit"
            )

        entry_chain, exit_chain = self._rebuild_chain(
            best_exit, entry_back, exit_back
        )
        return self._build_plan(entry_chain, exit_chain, best_total, best_flush_bw)

    @staticmethod
    def _relax(
        costs: list[int],
        parents: list[int],
        target_idx: int,
        parent_idx: int,
        candidate_cost: int,
    ) -> None:
        current = costs[target_idx]
        # States are visited in index order, so keeping the first writer
        # yields a deterministic, smallest-mask tie break.
        if current == INF or candidate_cost < current:
            costs[target_idx] = candidate_cost
            parents[target_idx] = parent_idx

    def _rebuild_chain(
        self,
        last_exit: int,
        entry_back: list[list[int]],
        exit_back: list[list[int]],
    ) -> tuple[list[int], list[int]]:
        rounds = len(exit_back)
        exit_chain = [-1] * rounds
        entry_chain = [-1] * rounds
        exit_chain[-1] = last_exit
        entry_chain[-1] = exit_back[-1][last_exit]
        for t in range(rounds - 1, 0, -1):
            exit_chain[t - 1] = entry_back[t - 1][entry_chain[t]]
            entry_chain[t - 1] = exit_back[t - 1][exit_chain[t - 1]]
        return entry_chain, exit_chain

    def _build_plan(
        self,
        entry_chain: list[int],
        exit_chain: list[int],
        best_total: int,
        final_flush_bw: int,
    ) -> Plan:
        inst = self.inst
        round_reports: list[RoundLayout] = []
        phase_reports: list[PhaseReport] = []
        total_access = 0
        total_migration = 0
        total_bandwidth = 0

        for t, (entry_idx, exit_idx) in enumerate(
            zip(entry_chain, exit_chain)
        ):
            fast_mask, dirty_before = self.states[entry_idx]
            _, dirty_after = self.states[exit_idx]
            rnd = inst.accesses[t]
            access_cost = self.access_costs[t][entry_idx]
            total_access += access_cost
            round_reports.append(
                RoundLayout(
                    round_index=t,
                    fast_pages=_bits(fast_mask),
                    dirty_before=_bits(dirty_before),
                    dirty_after=_bits(dirty_after),
                    read_counts=tuple(rnd.reads),
                    write_counts=tuple(rnd.writes),
                    access_cost=access_cost,
                )
            )

            if t == len(entry_chain) - 1:
                continue

            next_fast, _ = self.states[entry_chain[t + 1]]
            demote = fast_mask & ~next_fast & self.full_mask
            promote = next_fast & ~fast_mask & self.full_mask
            dirty_demote = demote & dirty_after
            clean_demote = demote & ~dirty_after & self.full_mask
            bandwidth = (
                promote.bit_count()
                + demote.bit_count()
                + dirty_demote.bit_count()
            )
            migration_cost = (
                (promote.bit_count() + demote.bit_count()) * inst.migrate_cost
                + dirty_demote.bit_count() * inst.writeback_cost
            )
            total_migration += migration_cost
            total_bandwidth += bandwidth
            phase_reports.append(
                PhaseReport(
                    kind="migration",
                    phase_index=t,
                    promotions=_bits(promote),
                    clean_demotions=_bits(clean_demote),
                    dirty_demotions=_bits(dirty_demote),
                    writebacks=_bits(dirty_demote),
                    bandwidth_used=bandwidth,
                    bandwidth_limit=inst.bandwidth_limit,
                    migration_cost=migration_cost,
                )
            )

        _, final_dirty = self.states[exit_chain[-1]]
        flush_pages = _bits(final_dirty)
        flush_cost = final_flush_bw * inst.writeback_cost
        total_migration += flush_cost
        total_bandwidth += final_flush_bw
        phase_reports.append(
            PhaseReport(
                kind="flush",
                phase_index=len(entry_chain) - 1,
                promotions=(),
                clean_demotions=(),
                dirty_demotions=(),
                writebacks=flush_pages,
                bandwidth_used=final_flush_bw,
                bandwidth_limit=inst.bandwidth_limit,
                migration_cost=flush_cost,
            )
        )

        return Plan(
            rounds=tuple(round_reports),
            phases=tuple(phase_reports),
            total_access_cost=total_access,
            total_migration_cost=total_migration,
            total_bandwidth=total_bandwidth,
            total_cost=best_total,
        )


def solve(instance: PlannerInstance) -> Plan:
    """Return the minimum-total-cost plan for ``instance``.

    Raises :class:`NoFeasiblePlanError` when the bandwidth limit makes every
    candidate sequence infeasible (including the mandatory final flush).
    """
    return _Engine(instance).solve()
