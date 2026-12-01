"""Tests for recovery_planner.

Run from the workspace root:

    python3 -m unittest discover -s tests -v

All data is local synthetic data; the tests never touch the network.
"""

from __future__ import annotations

import heapq
import json
import random
import subprocess
import sys
import tempfile
import unittest
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from recovery_planner import (  # noqa: E402
    Block,
    PlanRequest,
    PlanningInputError,
    Target,
    plan_recovery,
    plan_recovery_dict,
    parse_coefficient_mask,
)
from recovery_planner.gf2 import combination_over_rows, dot  # noqa: E402


# ---------------------------------------------------------------------------
# Shared helpers / independent oracle
# ---------------------------------------------------------------------------


def make_request(
    blocks,
    targets,
    *,
    disk_controller=None,
    controller_disk_limit=None,
    disk_block_limit=None,
    disk_online=None,
    symbol_names=None,
    max_candidate_blocks=12,
):
    """Build a request with convenient default topology/capacities."""
    if disk_controller is None:
        disk_controller = {b.disk: f"C-{b.disk}" for b in blocks}
    if controller_disk_limit is None:
        controller_disk_limit = {c: 99 for c in set(disk_controller.values())}
    if disk_block_limit is None:
        disk_block_limit = {d: 99 for d in set(disk_controller)}
    return PlanRequest(
        blocks=tuple(blocks),
        targets=tuple(targets),
        disk_controller=disk_controller,
        controller_disk_limit=controller_disk_limit,
        disk_block_limit=disk_block_limit,
        disk_online=disk_online,
        symbol_names=symbol_names,
        max_candidate_blocks=max_candidate_blocks,
    )


def assert_plan_audited(testcase: unittest.TestCase, request: PlanRequest, result) -> None:
    """Audit every constraint and every recombination in a recoverable result."""
    testcase.assertTrue(result.recoverable)
    by_id = {b.id: b for b in request.blocks}
    online_map = request.disk_online or {}

    read_sequence = [bid for rp in result.round_plans for bid in rp.block_ids]
    testcase.assertEqual(len(read_sequence), len(set(read_sequence)),
                         "each block must be read at most once")
    testcase.assertEqual(set(read_sequence), set(result.selected_block_ids))
    testcase.assertEqual(len(result.round_plans), result.rounds)
    testcase.assertGreaterEqual(result.rounds, 1)

    expected_bytes = sum(by_id[bid].size for bid in result.selected_block_ids)
    testcase.assertEqual(result.total_bytes, expected_bytes)
    testcase.assertEqual(
        sum(rp.bytes_read for rp in result.round_plans), result.total_bytes
    )

    for rp in result.round_plans:
        testcase.assertEqual(rp.round, result.round_plans.index(rp) + 1)
        disks_by_controller: dict[str, set[str]] = defaultdict(set)
        disk_block_counts: Counter[str] = Counter()
        round_bytes = 0
        for bid in rp.block_ids:
            block = by_id[bid]
            testcase.assertTrue(online_map.get(block.disk, True),
                               f"round {rp.round} reads lost disk {block.disk}")
            controller = request.disk_controller[block.disk]
            disks_by_controller[controller].add(block.disk)
            disk_block_counts[block.disk] += 1
            round_bytes += block.size
        testcase.assertEqual(rp.bytes_read, round_bytes)
        for controller, disks in disks_by_controller.items():
            cap = request.controller_disk_limit[controller]
            testcase.assertLessEqual(
                len(disks), cap,
                f"round {rp.round}: controller {controller} starts {len(disks)} "
                f"disks > cap {cap}",
            )
            testcase.assertEqual(rp.controller_disk_starts[controller], len(disks))
        for disk, count in disk_block_counts.items():
            cap = request.disk_block_limit[disk]
            testcase.assertLessEqual(
                count, cap,
                f"round {rp.round}: disk {disk} reads {count} blocks > cap {cap}",
            )
            testcase.assertEqual(rp.disk_block_counts[disk], count)

    # Recombination coefficients must exactly reconstruct every target.
    for target in request.targets:
        recombo = result.recombination[target.id]
        testcase.assertIsNotNone(recombo)
        testcase.assertTrue(recombo.verified, f"target {target.id} not verified")
        testcase.assertEqual(recombo.reconstructed_mask, target.expression)
        testcase.assertEqual(set(recombo.coefficients), set(result.selected_block_ids))
        reconstructed = 0
        for bid, coefficient in recombo.coefficients.items():
            testcase.assertIn(coefficient, (0, 1))
            if coefficient:
                reconstructed ^= by_id[bid].equation
        testcase.assertEqual(reconstructed, target.expression)

        rows = [by_id[bid].equation for bid in result.selected_block_ids]
        solved = combination_over_rows(target.expression, rows)
        testcase.assertIsNotNone(solved)
        for k, bid in enumerate(result.selected_block_ids):
            testcase.assertEqual(
                recombo.coefficients[bid], (solved >> k) & 1,
                f"coefficient mismatch for {target.id}/{bid}",
            )

    # Per-round recovery progression must match span checks on cumulative reads.
    cumulative: set[str] = set()
    recovered: set[str] = set()
    for rp in result.round_plans:
        cumulative.update(rp.block_ids)
        rows = [by_id[bid].equation for bid in cumulative]
        ready_now = {
            t.id
            for t in request.targets
            if combination_over_rows(t.expression, rows) is not None
        }
        newly = set(rp.recovered_target_ids)
        testcase.assertEqual(
            newly, ready_now - recovered,
            f"round {rp.round} recovery progression mismatch",
        )
        recovered |= newly
        testcase.assertEqual(set(rp.cumulative_block_ids), cumulative)
    testcase.assertEqual(recovered, {t.id for t in request.targets})


def assert_witness_valid(testcase: unittest.TestCase, request: PlanRequest, result) -> None:
    """Validate the two indistinguishable original-value assignments."""
    testcase.assertFalse(result.recoverable)
    witness = result.ambiguous_originals
    testcase.assertIsNotNone(witness, "unrecoverable result must carry a witness")
    assert witness is not None
    direction = witness.difference_mask
    online_map = request.disk_online or {}

    for block in request.blocks:
        if online_map.get(block.disk, True) and \
                request.disk_block_limit[block.disk] >= 1 and \
                request.controller_disk_limit[request.disk_controller[block.disk]] >= 1:
            testcase.assertEqual(
                dot(block.equation, direction), 0,
                f"witness must leave equation of {block.id} unchanged",
            )

    named = next(t for t in request.targets if t.id == witness.target_id)
    testcase.assertEqual(dot(named.expression, direction), 1,
                         "witness must distinguish the named missing target")
    testcase.assertTrue(witness.equations_indistinguishable)
    for name in witness.symbol_names:
        index = witness.symbol_names.index(name)
        testcase.assertEqual(witness.values_set_a[name], 0)
        testcase.assertEqual(witness.values_set_b[name], (direction >> index) & 1)
    for target in request.targets:
        values = witness.target_values[target.id]
        testcase.assertEqual(values[0], 0)
        testcase.assertEqual(values[1], dot(target.expression, direction))


def brute_force_optimum(blocks, targets, disk_controller, controller_limits, disk_limits):
    """Independent lexicographic shortest-path oracle over batch sequences.

    Uses a heap Dijkstra over read-mask states with edge cost
    ``(rounds, bytes_added)``; the first goal state popped is optimal.
    """
    n = len(blocks)
    size_sum = [0] * (1 << n)
    feasible = [False] * (1 << n)
    for mask in range(1, 1 << n):
        low = mask & -mask
        i = low.bit_length() - 1
        size_sum[mask] = size_sum[mask ^ low] + blocks[i].size
        per_disk: Counter[str] = Counter()
        disks_per_ctrl: defaultdict[str, set[str]] = defaultdict(set)
        for j in range(n):
            if (mask >> j) & 1:
                per_disk[blocks[j].disk] += 1
                disks_per_ctrl[disk_controller[blocks[j].disk]].add(blocks[j].disk)
        disk_ok = all(count <= disk_limits[d] for d, count in per_disk.items())
        ctrl_ok = all(len(disks) <= controller_limits[c]
                      for c, disks in disks_per_ctrl.items())
        feasible[mask] = disk_ok and ctrl_ok

    def covers(mask: int) -> bool:
        rows = [blocks[i].equation for i in range(n) if (mask >> i) & 1]
        return all(combination_over_rows(t.expression, rows) is not None for t in targets)

    inf = (10**9, 10**9)
    best_dist = {0: (0, 0)}
    heap = [(0, 0, 0)]
    full = (1 << n) - 1
    while heap:
        rounds, bytes_read, mask = heapq.heappop(heap)
        if best_dist.get(mask) != (rounds, bytes_read):
            continue
        if covers(mask):
            return rounds, bytes_read, mask
        remaining = full ^ mask
        batch = remaining
        while batch:
            if feasible[batch]:
                next_mask = mask | batch
                key = (rounds + 1, bytes_read + size_sum[batch])
                if key < best_dist.get(next_mask, inf):
                    best_dist[next_mask] = key
                    heapq.heappush(heap, (key[0], key[1], next_mask))
            batch = (batch - 1) & remaining
    return None


# ---------------------------------------------------------------------------
# Scenario tests
# ---------------------------------------------------------------------------


class TestNormalScenarios(unittest.TestCase):
    def test_basic_two_targets_one_round_picks_cheapest(self):
        blocks = [
            Block("b_s0", "d0", equation=0b0001, size=128),
            Block("b_s1", "d1", equation=0b0010, size=128),
            Block("b_s2_unused", "d2", equation=0b0100, size=64),
        ]
        targets = [Target("seg_s0", 0b0001), Target("seg_s1", 0b0010)]
        request = make_request(
            blocks,
            targets,
            disk_controller={"d0": "C0", "d1": "C0", "d2": "C1"},
            controller_disk_limit={"C0": 2, "C1": 1},
            disk_block_limit={"d0": 1, "d1": 1, "d2": 1},
            symbol_names=["s0", "s1", "s2"],
        )
        result = plan_recovery(request)
        assert_plan_audited(self, request, result)

        self.assertEqual(result.rounds, 1)
        self.assertEqual(result.total_bytes, 256)
        self.assertEqual(result.selected_block_ids, ("b_s0", "b_s1"))
        self.assertEqual([rp.block_ids for rp in result.round_plans], [("b_s0", "b_s1")])
        self.assertEqual(result.recombination["seg_s0"].coefficients["b_s0"], 1)
        self.assertEqual(result.recombination["seg_s0"].coefficients["b_s1"], 0)
        self.assertEqual(result.recombination["seg_s1"].coefficients["b_s1"], 1)
        self.assertEqual(result.recombination["seg_s1"].coefficients["b_s0"], 0)
        self.assertEqual(result.round_plans[0].recovered_target_ids,
                         ("seg_s0", "seg_s1"))

    def test_crowded_controller_tradeoff_prefers_earlier_rounds(self):
        # Cheap group {cheap_s0, cheap_s1}: two disks on C1 with cap 1
        # disk-start/round -> minimum 2 rounds, only 20 bytes.
        cheap = [
            Block("cheap_s0", "c1-d0", equation=0b0001, size=10),
            Block("cheap_s1", "c1-d1", equation=0b0010, size=10),
        ]
        # Cross-controller one-round combination: cheap_s0 (C1) plus the
        # C2 pair e_hi (s1 xor s2) and e_s2 (s2) on the SAME disk whose
        # per-disk block cap is 2. Together they yield s1.
        cross = [
            Block("e_hi", "c2-d0", equation=0b0110, size=40),
            Block("e_s2", "c2-d0", equation=0b0100, size=40),
        ]
        targets = [Target("segment_s0", 0b0001), Target("segment_s1", 0b0010)]
        topology = {
            "c1-d0": "C1", "c1-d1": "C1", "c2-d0": "C2",
        }
        caps_ctrl = {"C1": 1, "C2": 2}
        caps_disk = {"c1-d0": 1, "c1-d1": 1, "c2-d0": 2}
        request = make_request(
            cheap + cross, targets,
            disk_controller=topology,
            controller_disk_limit=caps_ctrl,
            disk_block_limit=caps_disk,
            symbol_names=["s0", "s1", "s2"],
        )

        result = plan_recovery(request)
        assert_plan_audited(self, request, result)

        # Lexicographic objective: 1 round wins even though it reads 3 blocks
        # and 90 bytes instead of the cheap group's 2 blocks / 20 bytes / 2 rounds.
        self.assertEqual(result.rounds, 1)
        self.assertEqual(result.total_bytes, 90)
        self.assertEqual(
            set(result.selected_block_ids),
            {"cheap_s0", "e_hi", "e_s2"},
        )
        round_plan = result.round_plans[0]
        self.assertEqual(round_plan.block_ids, ("cheap_s0", "e_hi", "e_s2"))
        self.assertEqual(round_plan.controller_disk_starts, {"C1": 1, "C2": 1})
        self.assertEqual(round_plan.disk_block_counts,
                         {"c1-d0": 1, "c2-d0": 2})

        coef_s1 = result.recombination["segment_s1"].coefficients
        self.assertEqual(coef_s1["e_hi"], 1)
        self.assertEqual(coef_s1["e_s2"], 1)
        self.assertEqual(coef_s1["cheap_s0"], 0)
        self.assertEqual(result.recombination["segment_s1"].used_block_ids,
                         ("e_hi", "e_s2"))
        coef_s0 = result.recombination["segment_s0"].coefficients
        self.assertEqual(coef_s0["cheap_s0"], 1)

        # Control: without the cross-controller blocks the cheap group really
        # is forced into two rounds (the mechanism behind the trade-off).
        cheap_request = make_request(
            cheap, targets,
            disk_controller={"c1-d0": "C1", "c1-d1": "C1"},
            controller_disk_limit={"C1": 1},
            disk_block_limit={"c1-d0": 1, "c1-d1": 1},
            symbol_names=["s0", "s1"],
        )
        cheap_result = plan_recovery(cheap_request)
        assert_plan_audited(self, cheap_request, cheap_result)
        self.assertEqual(cheap_result.rounds, 2)
        self.assertEqual(cheap_result.total_bytes, 20)
        self.assertEqual(
            [rp.block_ids for rp in cheap_result.round_plans],
            [("cheap_s0",), ("cheap_s1",)],
        )

    def test_per_disk_block_capacity_forces_rounds(self):
        # Both required independent equations live on the same disk which can
        # read only one block per round.
        blocks = [
            Block("a", "d0", equation=0b0001, size=5),
            Block("b", "d0", equation=0b0010, size=7),
        ]
        targets = [Target("t0", 0b0001), Target("t1", 0b0010)]
        request = make_request(
            blocks, targets,
            disk_controller={"d0": "C0"},
            controller_disk_limit={"C0": 99},
            disk_block_limit={"d0": 1},
        )
        result = plan_recovery(request)
        assert_plan_audited(self, request, result)
        self.assertEqual(result.rounds, 2)
        self.assertEqual(result.total_bytes, 12)
        self.assertEqual([rp.block_ids for rp in result.round_plans],
                         [("a",), ("b",)])
        self.assertEqual(result.round_plans[0].disk_block_counts, {"d0": 1})
        self.assertEqual(result.round_plans[1].disk_block_counts, {"d0": 1})

    def test_controller_disk_start_capacity_forces_rounds(self):
        # Three independent blocks on three disks of one controller that may
        # start only one disk per round.
        blocks = [
            Block("a", "da", equation=0b0001, size=1),
            Block("b", "db", equation=0b0010, size=1),
            Block("c", "dc", equation=0b0100, size=1),
        ]
        targets = [Target("t_all", 0b0111)]
        request = make_request(
            blocks, targets,
            disk_controller={"da": "C0", "db": "C0", "dc": "C0"},
            controller_disk_limit={"C0": 1},
            disk_block_limit={"da": 1, "db": 1, "dc": 1},
            symbol_names=["s0", "s1", "s2"],
        )
        result = plan_recovery(request)
        assert_plan_audited(self, request, result)
        self.assertEqual(result.rounds, 3)
        self.assertEqual(len(result.round_plans), 3)
        for rp in result.round_plans:
            self.assertEqual(rp.controller_disk_starts, {"C0": 1})
        self.assertEqual(
            {bid for rp in result.round_plans for bid in rp.block_ids},
            {"a", "b", "c"},
        )
        self.assertEqual(result.recombination["t_all"].used_block_ids,
                         ("a", "b", "c"))

    def test_blocks_persist_across_rounds_and_combine_later(self):
        # T0 = s0 xor s1 xor s2 needs all three independent blocks; the C1
        # controller can start one disk/round, so {a} goes alone in round 1
        # while {b, c} share round 2 across two controllers. T1 = s0 is ready
        # after round 1; T0 only after round 2.
        blocks = [
            Block("a", "da", equation=0b0001, size=10),
            Block("b", "db", equation=0b0010, size=10),
            Block("c", "dc", equation=0b0100, size=10),
        ]
        targets = [Target("seg_s0", 0b0001), Target("seg_all", 0b0111)]
        request = make_request(
            blocks, targets,
            disk_controller={"da": "CA", "db": "CA", "dc": "CB"},
            controller_disk_limit={"CA": 1, "CB": 1},
            disk_block_limit={"da": 1, "db": 1, "dc": 1},
            symbol_names=["s0", "s1", "s2"],
        )
        result = plan_recovery(request)
        assert_plan_audited(self, request, result)
        self.assertEqual(result.rounds, 2)
        self.assertEqual([rp.block_ids for rp in result.round_plans],
                         [("a",), ("b", "c")])
        self.assertEqual(result.round_plans[0].recovered_target_ids,
                         ("seg_s0",))
        self.assertEqual(result.round_plans[1].recovered_target_ids,
                         ("seg_all",))
        # Final recombination for the cross-round target uses blocks from
        # both rounds (coefficients are over the persistent read set).
        coef_all = result.recombination["seg_all"].coefficients
        self.assertEqual({bid for bid, v in coef_all.items() if v},
                         {"a", "b", "c"})
        self.assertEqual(result.recombination["seg_s0"].used_block_ids, ("a",))

    def test_same_block_can_participate_in_multiple_targets(self):
        # shared = s0 xor s1 directly equals target t_pair; it also participates
        # in t_s1 together with the s0 block (shared xor s0 = s1).
        blocks = [
            Block("shared", "d0", equation=0b0011, size=20),
            Block("s0_only", "d1", equation=0b0001, size=10),
        ]
        targets = [Target("t_s1", 0b0010), Target("t_pair", 0b0011)]
        request = make_request(
            blocks, targets,
            disk_controller={"d0": "C0", "d1": "C0"},
            controller_disk_limit={"C0": 2},
            disk_block_limit={"d0": 1, "d1": 1},
            symbol_names=["s0", "s1"],
        )
        result = plan_recovery(request)
        assert_plan_audited(self, request, result)
        self.assertEqual(result.rounds, 1)
        self.assertEqual(result.total_bytes, 30)
        self.assertEqual(
            result.recombination["t_pair"].coefficients["shared"], 1,
        )
        self.assertEqual(
            result.recombination["t_pair"].coefficients["s0_only"], 0,
        )
        self.assertEqual(
            result.recombination["t_s1"].coefficients["shared"], 1,
        )
        self.assertEqual(
            result.recombination["t_s1"].coefficients["s0_only"], 1,
        )
        self.assertEqual(result.recombination["t_s1"].used_block_ids,
                         ("shared", "s0_only"))

    def test_same_round_blocks_on_two_disks_one_controller_respects_cap(self):
        blocks = [
            Block("a", "d0", equation=1, size=1),
            Block("b", "d1", equation=2, size=1),
        ]
        targets = [Target("t0", 1), Target("t1", 2)]
        request = make_request(
            blocks, targets,
            disk_controller={"d0": "C0", "d1": "C0"},
            controller_disk_limit={"C0": 2},
            disk_block_limit={"d0": 1, "d1": 1},
        )
        result = plan_recovery(request)
        assert_plan_audited(self, request, result)
        self.assertEqual(result.rounds, 1)
        self.assertEqual(result.round_plans[0].controller_disk_starts, {"C0": 2})

    def test_tie_break_prefers_fewer_bytes_at_same_rounds(self):
        # Two independent one-round recovery sets; the planner must pick the
        # lower-byte one even though both finish in a single round.
        cheap = [
            Block("c0", "d0", equation=1, size=10),
            Block("c1", "d1", equation=2, size=10),
        ]
        expensive = [
            Block("e0", "d2", equation=1, size=100),
            Block("e1", "d3", equation=2, size=100),
        ]
        targets = [Target("t0", 1), Target("t1", 2)]
        disks = {"d0": "C0", "d1": "C0", "d2": "C1", "d3": "C1"}
        request = make_request(
            cheap + expensive, targets,
            disk_controller=disks,
            controller_disk_limit={"C0": 2, "C1": 2},
            disk_block_limit={d: 1 for d in disks},
        )
        result = plan_recovery(request)
        assert_plan_audited(self, request, result)
        self.assertEqual((result.rounds, result.total_bytes), (1, 20))
        self.assertEqual(set(result.selected_block_ids), {"c0", "c1"})


class TestUnrecoverable(unittest.TestCase):
    def test_missing_symbol_returns_two_indistinguishable_originals(self):
        blocks = [
            Block("e_s0", "d0", equation=0b0001, size=10),
            Block("e_pair", "d1", equation=0b0011, size=10),
        ]
        targets = [Target("seg_s0", 0b0001), Target("seg_s2", 0b0100)]
        request = make_request(
            blocks, targets,
            disk_controller={"d0": "C0", "d1": "C0"},
            controller_disk_limit={"C0": 2},
            disk_block_limit={"d0": 1, "d1": 1},
            symbol_names=["s0", "s1", "s2"],
        )
        result = plan_recovery(request)
        assert_witness_valid(self, request, result)
        self.assertEqual(result.missing_target_ids, ("seg_s2",))
        self.assertEqual(result.round_plans, ())
        self.assertIsNone(result.recombination.get("seg_s2"))
        witness = result.ambiguous_originals
        self.assertEqual(witness.difference_mask, 0b0100)
        self.assertEqual(witness.values_set_b, {"s0": 0, "s1": 0, "s2": 1})
        self.assertEqual(witness.target_values["seg_s2"], [0, 1])
        # The recoverable target is invariant under the ambiguity direction.
        self.assertEqual(witness.target_values["seg_s0"], [0, 0])

    def test_single_xor_equation_witness_is_pair_flip(self):
        # Only equation s0 xor s1 is known; target s0 alone is not in span.
        blocks = [Block("only_xor", "d0", equation=0b0011, size=10)]
        targets = [Target("want_s0", 0b0001)]
        request = make_request(
            blocks, targets,
            symbol_names=["s0", "s1"],
        )
        result = plan_recovery(request)
        assert_witness_valid(self, request, result)
        witness = result.ambiguous_originals
        # Direction (1,1) flips both segments: the xor equation stays 0 while
        # the s0 target changes.
        self.assertEqual(witness.difference_mask, 0b0011)
        self.assertEqual(witness.values_set_b, {"s0": 1, "s1": 1})

    def test_lost_disk_blocks_are_excluded_and_can_cause_failure(self):
        online = [Block("ok_s0", "da", equation=0b0001, size=10)]
        lost = [Block("lost_s1", "dl", equation=0b0010, size=10)]
        targets = [Target("seg_s0", 0b0001), Target("seg_s1", 0b0010)]
        request = make_request(
            online + lost, targets,
            disk_controller={"da": "CA", "dl": "CL"},
            controller_disk_limit={"CA": 1, "CL": 1},
            disk_block_limit={"da": 1, "dl": 1},
            disk_online={"da": True, "dl": False},
            symbol_names=["s0", "s1"],
        )
        result = plan_recovery(request)
        assert_witness_valid(self, request, result)
        self.assertEqual(len(result.excluded_blocks), 1)
        excluded = result.excluded_blocks[0]
        self.assertEqual(excluded.id, "lost_s1")
        self.assertEqual(excluded.reason, "disk_lost")
        self.assertEqual(result.eligible_count, 1)
        self.assertNotIn("lost_s1", result.selected_block_ids)

        # Causal control: the same topology with the disk reachable recovers.
        request_online = make_request(
            online + lost, targets,
            disk_controller={"da": "CA", "dl": "CL"},
            controller_disk_limit={"CA": 1, "CL": 1},
            disk_block_limit={"da": 1, "dl": 1},
            disk_online={"da": True, "dl": True},
            symbol_names=["s0", "s1"],
        )
        online_result = plan_recovery(request_online)
        assert_plan_audited(self, request_online, online_result)
        self.assertTrue(online_result.recoverable)
        self.assertEqual(online_result.rounds, 1)

    def test_lost_disk_block_excluded_even_when_remaining_set_recovers(self):
        blocks = [
            Block("a", "da", equation=1, size=1),
            Block("b", "db", equation=2, size=1),
            Block("ghost", "dl", equation=7, size=1000),
        ]
        targets = [Target("t0", 1), Target("t1", 2)]
        request = make_request(
            blocks, targets,
            disk_controller={"da": "CA", "db": "CB", "dl": "CL"},
            controller_disk_limit={"CA": 1, "CB": 1, "CL": 1},
            disk_block_limit={"da": 1, "db": 1, "dl": 1},
            disk_online={"da": True, "db": True, "dl": False},
        )
        result = plan_recovery(request)
        assert_plan_audited(self, request, result)
        self.assertEqual(result.selected_block_ids, ("a", "b"))
        self.assertEqual(result.excluded_blocks[0].id, "ghost")
        self.assertEqual(result.excluded_blocks[0].reason, "disk_lost")
        self.assertEqual(result.total_bytes, 2)


class TestBoundariesAndInput(unittest.TestCase):
    def test_exactly_twelve_candidates(self):
        sizes = [10, 20, 30, 40] + [1] * 8
        blocks = [
            Block(f"b{i}", f"d{i}", equation=1 << i, size=sizes[i])
            for i in range(12)
        ]
        targets = [Target("t01", 0b000000000011), Target("t23", 0b000000001100)]
        disks = {f"d{i}": "C0" for i in range(12)}
        request = make_request(
            blocks, targets,
            disk_controller=disks,
            controller_disk_limit={"C0": 12},
            disk_block_limit={f"d{i}": 1 for i in range(12)},
            symbol_names=[f"s{i}" for i in range(12)],
        )
        result = plan_recovery(request)
        assert_plan_audited(self, request, result)
        self.assertEqual(result.rounds, 1)
        self.assertEqual(result.total_bytes, 100)
        self.assertEqual(result.selected_block_ids, ("b0", "b1", "b2", "b3"))
        self.assertEqual(result.diagnostics["search_universe_size"], 12)

    def test_more_than_twelve_candidates_rejected(self):
        blocks = [Block(f"b{i}", f"d{i}", equation=1 << (i % 8), size=1)
                  for i in range(13)]
        request = make_request(
            blocks, [Target("t0", 1)],
            disk_controller={f"d{i}": "C0" for i in range(13)},
            controller_disk_limit={"C0": 13},
            disk_block_limit={f"d{i}": 1 for i in range(13)},
        )
        with self.assertRaises(PlanningInputError):
            plan_recovery(request)

    def test_missing_ownership_and_duplicate_ids_rejected(self):
        blocks = [Block("a", "d0", equation=1)]
        with self.assertRaises(PlanningInputError):
            plan_recovery(make_request(
                blocks, [Target("t", 1)],
                disk_controller={},
                controller_disk_limit={},
                disk_block_limit={"d0": 1},
            ))
        dup = [Block("x", "d0", equation=1), Block("x", "d1", equation=2)]
        with self.assertRaises(PlanningInputError):
            plan_recovery(make_request(
                dup, [Target("t", 1)],
                disk_controller={"d0": "C", "d1": "C"},
                controller_disk_limit={"C": 2},
                disk_block_limit={"d0": 1, "d1": 1},
            ))

    def test_symbol_names_width_mismatch_rejected(self):
        with self.assertRaises(PlanningInputError):
            plan_recovery(make_request(
                [Block("a", "d0", equation=0b1000)],
                [Target("t", 1)],
                symbol_names=["s0", "s1"],
            ))

    def test_zero_capacity_disk_block_not_usable(self):
        blocks = [Block("a", "d0", equation=1, size=1),
                  Block("b", "d1", equation=2, size=1)]
        targets = [Target("t0", 1), Target("t1", 2)]
        request = make_request(
            blocks, targets,
            disk_controller={"d0": "C0", "d1": "C1"},
            controller_disk_limit={"C0": 1, "C1": 1},
            disk_block_limit={"d0": 0, "d1": 1},
        )
        result = plan_recovery(request)
        self.assertFalse(result.recoverable)
        self.assertEqual(result.excluded_blocks[0].id, "a")
        self.assertEqual(result.excluded_blocks[0].reason, "zero_round_capacity")
        assert_witness_valid(self, request, result)

    def test_all_zero_targets_are_trivial_empty_plan_even_if_all_disks_lost(self):
        blocks = [Block("a", "d0", equation=1, size=10),
                  Block("b", "d1", equation=2, size=10)]
        request = make_request(
            blocks, [Target("zero_a", 0), Target("zero_b", 0)],
            disk_controller={"d0": "C0", "d1": "C1"},
            controller_disk_limit={"C0": 1, "C1": 1},
            disk_block_limit={"d0": 1, "d1": 1},
            disk_online={"d0": False, "d1": False},
        )
        result = plan_recovery(request)
        self.assertTrue(result.recoverable)
        self.assertEqual((result.rounds, result.total_bytes), (0, 0))
        self.assertEqual(result.round_plans, ())
        self.assertEqual(result.selected_block_ids, ())
        self.assertEqual(len(result.excluded_blocks), 2)
        for recombo in result.recombination.values():
            self.assertTrue(recombo.verified)
            self.assertEqual(recombo.coefficients, {})

    def test_mixed_zero_and_real_target_coefficients(self):
        blocks = [Block("a", "d0", equation=1, size=5)]
        request = make_request(
            blocks, [Target("zero", 0), Target("s0", 1)],
            disk_controller={"d0": "C0"},
            controller_disk_limit={"C0": 1},
            disk_block_limit={"d0": 1},
        )
        result = plan_recovery(request)
        assert_plan_audited(self, request, result)
        self.assertEqual(result.rounds, 1)
        self.assertEqual(result.recombination["zero"].coefficients, {"a": 0})
        self.assertEqual(result.recombination["zero"].verified, True)
        self.assertEqual(result.recombination["s0"].coefficients, {"a": 1})


class TestDictApiAndCli(unittest.TestCase):
    def test_dict_api_accepts_multiple_equation_forms_and_round_trips_json(self):
        spec = {
            "blocks": [
                {"id": "a", "disk": "d0", "equation": [1, 0, 1], "size": 11},
                {"id": "b", "disk": "d1", "equation": {"indices": [1]}, "size": 7},
                {"id": "c", "disk": "d2", "equation": "0b100", "size": 3},
            ],
            "targets": [
                {"id": "t0", "expression": 5},   # s0 xor s2 via a
                {"id": "t1", "expression": 2},    # s1 via b
            ],
            "disk_controller": {"d0": "C0", "d1": "C0", "d2": "C1"},
            "controller_disk_limit": {"C0": 2, "C1": 1},
            "disk_block_limit": {"d0": 1, "d1": 1, "d2": 1},
            "symbol_names": ["s0", "s1", "s2"],
        }
        self.assertEqual(parse_coefficient_mask([1, 0, 1]), 0b101)
        self.assertEqual(parse_coefficient_mask({"indices": [1, 3]}), 0b1010)
        self.assertEqual(parse_coefficient_mask("0b100"), 4)

        result = plan_recovery_dict(spec)
        # Must be JSON serializable (the CLI prints it).
        encoded = json.dumps(result, ensure_ascii=False)
        decoded = json.loads(encoded)
        self.assertTrue(decoded["recoverable"])
        self.assertEqual(decoded["rounds"], 1)
        # t0 = a (mask5) directly; t1 = b (mask2). c is unused.
        self.assertEqual(decoded["total_bytes"], 18)
        self.assertEqual(set(decoded["selected_block_ids"]), {"a", "b"})
        self.assertTrue(decoded["recombination"]["t0"]["verified"])
        self.assertTrue(decoded["recombination"]["t1"]["verified"])

    def test_cli_on_shipped_example(self):
        spec_path = ROOT / "examples" / "sample_spec.json"
        proc = subprocess.run(
            [sys.executable, "-m", "recovery_planner", str(spec_path)],
            cwd=str(ROOT), capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        output = json.loads(proc.stdout)
        self.assertTrue(output["recoverable"])
        self.assertEqual(output["rounds"], 1)
        self.assertEqual(output["total_bytes"], 90)
        self.assertEqual(
            output["selected_block_ids"], ["cheap_s0", "e_hi", "e_s2"],
        )

    def test_cli_stdin_and_unrecoverable_exit_code(self):
        spec = {
            "blocks": [{"id": "a", "disk": "d0", "equation": 1}],
            "targets": [{"id": "t", "expression": 2}],
            "disk_controller": {"d0": "C0"},
            "controller_disk_limit": {"C0": 1},
            "disk_block_limit": {"d0": 1},
        }
        proc = subprocess.run(
            [sys.executable, "-m", "recovery_planner"],
            cwd=str(ROOT), input=json.dumps(spec),
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 2, proc.stderr)
        output = json.loads(proc.stdout)
        self.assertFalse(output["recoverable"])
        self.assertIsNotNone(output["ambiguous_originals"])

    def test_cli_bad_spec_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text("{not json", encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-m", "recovery_planner", str(path)],
                cwd=str(ROOT), capture_output=True, text=True, timeout=60,
            )
        self.assertEqual(proc.returncode, 1)


class TestRandomizedAgainstBruteForce(unittest.TestCase):
    def test_seeded_random_instances_match_oracle_and_audit(self):
        for seed in range(90):
            rng = random.Random(20261202 + seed)
            n = rng.randint(2, 8)
            n_sym = rng.choice([2, 3, 4])
            disk_pool = [f"d{j}" for j in range(rng.randint(1, n))]
            controller_pool = [
                f"C{j}" for j in range(rng.randint(1, min(3, len(disk_pool))))
            ]
            disk_controller = {d: rng.choice(controller_pool) for d in disk_pool}
            blocks = []
            for i in range(n):
                equation = rng.randint(0, (1 << n_sym) - 1)
                if equation == 0 and rng.random() < 0.75:
                    equation = rng.randint(1, (1 << n_sym) - 1)
                blocks.append(Block(
                    id=f"b{i}",
                    disk=rng.choice(disk_pool),
                    equation=equation,
                    size=rng.randint(1, 50),
                ))
            targets = [
                Target("t0", rng.randint(1, (1 << n_sym) - 1)),
                Target("t1", rng.randint(1, (1 << n_sym) - 1)),
            ]
            controller_limits = {c: rng.randint(1, 3) for c in controller_pool}
            disk_limits = {d: rng.randint(1, 2) for d in disk_pool}
            request = PlanRequest(
                blocks=tuple(blocks),
                targets=tuple(targets),
                disk_controller=disk_controller,
                controller_disk_limit=controller_limits,
                disk_block_limit=disk_limits,
                symbol_names=[f"s{j}" for j in range(n_sym)],
            )

            result = plan_recovery(request)
            oracle = brute_force_optimum(
                blocks, targets, disk_controller, controller_limits, disk_limits,
            )

            if oracle is None:
                self.assertFalse(
                    result.recoverable,
                    f"seed {seed}: oracle says impossible but planner recovered",
                )
                assert_witness_valid(self, request, result)
            else:
                self.assertTrue(
                    result.recoverable,
                    f"seed {seed}: oracle found a plan but planner failed",
                )
                assert_plan_audited(self, request, result)
                self.assertEqual(
                    (result.rounds, result.total_bytes),
                    (oracle[0], oracle[1]),
                    f"seed {seed}: objective mismatch "
                    f"planner=({result.rounds},{result.total_bytes}) "
                    f"oracle={oracle[:2]}",
                )

    def test_random_instances_with_lost_disks_keep_invariants(self):
        rng = random.Random(99)
        for seed in range(40):
            n = rng.randint(3, 9)
            n_sym = 4
            disk_pool = [f"d{j}" for j in range(rng.randint(2, n))]
            controller_pool = [f"C{j}" for j in range(rng.randint(1, 3))]
            disk_controller = {d: rng.choice(controller_pool) for d in disk_pool}
            online = {d: rng.random() < 0.75 for d in disk_pool}
            blocks = [
                Block(
                    id=f"b{i}",
                    disk=rng.choice(disk_pool),
                    equation=rng.randint(0, (1 << n_sym) - 1),
                    size=rng.randint(1, 20),
                )
                for i in range(n)
            ]
            targets = [Target("t0", 0b0001), Target("t1", 0b1000)]
            request = PlanRequest(
                blocks=tuple(blocks),
                targets=tuple(targets),
                disk_controller=disk_controller,
                controller_disk_limit={c: rng.randint(1, 2) for c in controller_pool},
                disk_block_limit={d: rng.randint(1, 2) for d in disk_pool},
                disk_online=online,
                symbol_names=[f"s{j}" for j in range(n_sym)],
            )
            result = plan_recovery(request)
            if result.recoverable:
                assert_plan_audited(self, request, result)
                # No planned block may sit on an offline disk.
                for rp in result.round_plans:
                    for bid in rp.block_ids:
                        disk = next(b.disk for b in blocks if b.id == bid)
                        self.assertTrue(online[disk])
            else:
                assert_witness_valid(self, request, result)


if __name__ == "__main__":
    unittest.main(verbosity=2)
