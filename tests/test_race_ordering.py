"""The required same-instant ordering review.

At t=10 two things happen for (RACE_SOURCE, RACE_GROUP, lanA):

* the prune-override timer expires (``fire_timer``), and
* a new member joins (``add_listener``).

The two explicit orders are replayed as two scenarios whose event lists are
identical except for the swapped pair.  In addition, the engine is driven
step-by-step and a data packet is injected *between* the two same-timestamp
events, proving the ordering changes the actual forwarded ports, not just
the log text.
"""

import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcast_replay import (
    ReplayBench,
    run_scenario,
    race_scenario,
    override_timer_id,
)
from mcast_replay.scenarios import (
    demo_topology,
    race_prefix_events,
    race_expiry_event,
    race_join_event,
    RACE_SOURCE,
    RACE_GROUP_ID,
    RACE_SEGMENT,
    RACE_TIMER_ID,
)


def records_at(trace, t):
    return [r for r in trace.records if r.get("t") == t]


def index_of(trace, **fields):
    for r in trace.records:
        if all(r.get(k) == v for k, v in fields.items()):
            return r["index"]
    raise AssertionError(f"no record matching {fields}")


class RaceScenarioOrderingTest(unittest.TestCase):
    def test_event_lists_differ_only_by_swapped_pair(self):
        a = race_scenario("expiry_first")["events"]
        b = race_scenario("join_first")["events"]
        self.assertEqual(len(a), len(b))
        # The prefix and the trailing packet are identical.
        self.assertEqual(a[:5], b[:5])
        self.assertEqual(a[-1], b[-1])
        # The t=10 pair is swapped.
        self.assertEqual(a[5]["type"], "fire_timer")
        self.assertEqual(a[6]["type"], "add_listener")
        self.assertEqual(b[5]["type"], "add_listener")
        self.assertEqual(b[6]["type"], "fire_timer")
        self.assertEqual(a[5][ "timer_id"], b[6]["timer_id"])
        self.assertEqual(a[6]["listener"], b[5]["listener"])

    def test_expiry_first_trace_order(self):
        trace = run_scenario(race_scenario("expiry_first")).trace
        # Expiry commits the prune before the join is processed.
        i_commit = index_of(trace, action="prune_committed")
        i_add = index_of(trace, action="listener_added",
                          listener="hNew")
        i_react = index_of(trace, action="segment_reactivated")
        i_graft = index_of(trace, msg="graft", dir="out", seq=1)
        self.assertLess(i_commit, i_add)
        self.assertLess(i_add, i_react)
        self.assertLess(i_react, i_graft)
        # Commit propagates an upstream Prune before the re-join Graft.
        i_up_prune = index_of(trace, msg="prune", dir="out",
                              source=RACE_SOURCE)
        self.assertLess(i_commit, i_up_prune)
        self.assertLess(i_up_prune, i_graft)
        # The expiry-first run really did commit the timer.
        self.assertEqual(
            [r for r in trace.observations
             if r.get("action") == "prune_committed"][0]["timer_id"],
            RACE_TIMER_ID,
        )
        # Final packet is forwarded again after the join.
        after = [r for r in trace.forwards if r["packet"] == "race-p-after"]
        self.assertEqual([r["egress"] for r in after], ["d0"])

    def test_join_first_trace_order(self):
        trace = run_scenario(race_scenario("join_first")).trace
        i_add = index_of(trace, action="listener_added", listener="hNew")
        i_cancel = index_of(trace, action="timer_canceled")
        i_revoke = index_of(trace, action="prune_revoked")
        i_skip = index_of(trace, action="timer_fire_skipped")
        self.assertLess(i_add, i_cancel)
        self.assertLess(i_cancel, i_revoke)
        self.assertLess(i_revoke, i_skip)
        # The prune must never commit in this ordering.
        self.assertEqual(
            [r for r in trace.observations
             if r.get("action") == "prune_committed"],
            [],
        )
        # No upstream prune/graft is generated at t=10: the original join
        # (t=0) stays valid because forwarding was never interrupted.
        t10_out = [r for r in trace.outgoing_controls if r.get("t") == 10.0]
        self.assertEqual(t10_out, [])
        # The canceled expiry callback is recorded as skipped.
        skip = [r for r in trace.observations
                if r.get("action") == "timer_fire_skipped"][0]
        self.assertEqual(skip["reason"], "canceled_before_expiry")
        # Final packet forwarded without interruption.
        after = [r for r in trace.forwards if r["packet"] == "race-p-after"]
        self.assertEqual([r["egress"] for r in after], ["d0"])

    def test_both_orderings_converge_to_same_final_state(self):
        fa = run_scenario(race_scenario("expiry_first")).bench
        fb = run_scenario(race_scenario("join_first")).bench
        sa = fa.get_state(RACE_SOURCE, RACE_GROUP_ID).segments[RACE_SEGMENT]
        sb = fb.get_state(RACE_SOURCE, RACE_GROUP_ID).segments[RACE_SEGMENT]
        self.assertEqual(sa.status, "none")
        self.assertEqual(sb.status, "none")
        self.assertEqual(sa.listeners, {"hNew"})
        self.assertEqual(sb.listeners, {"hNew"})
        # Timer record terminal state differs as expected.
        self.assertTrue(fa.timers[RACE_TIMER_ID].fired)
        self.assertTrue(fb.timers[RACE_TIMER_ID].canceled)

    def test_replay_is_deterministic(self):
        a = run_scenario(race_scenario("expiry_first")).trace.to_jsonl()
        b = run_scenario(race_scenario("expiry_first")).trace.to_jsonl()
        self.assertEqual(a, b)
        # JSONL is valid JSON per line.
        for line in b.splitlines():
            json.loads(line)


class SameInstantInterleavedDataTest(unittest.TestCase):
    """Inject a data packet between the two t=10 events via the step API."""

    def _prefix_bench(self):
        bench = ReplayBench(demo_topology(), override_interval=8)
        bench.configure_upstream(RACE_SOURCE, RACE_GROUP_ID, "u0", "U1")
        bench.replay(copy.deepcopy(race_prefix_events()))
        return bench

    def _data(self, pid, t=10.0):
        return {"t": t, "type": "data", "packet_id": pid,
                "source": RACE_SOURCE, "group": RACE_GROUP_ID,
                "arrival_port": "u0"}

    def test_expiry_first_packet_between_events_is_not_forwarded(self):
        bench = self._prefix_bench()
        # Window traffic before t=10 did flow.
        window = [r for r in bench.trace.forwards
                  if r["packet"] == "race-p-window"]
        self.assertEqual([r["egress"] for r in window], ["d0"])

        # Order A: expiry first ...
        bench.step(race_expiry_event())
        seg = bench.get_state(RACE_SOURCE, RACE_GROUP_ID).segments[RACE_SEGMENT]
        self.assertEqual(seg.status, "pruned")

        # ... a same-instant data packet in the gap sees the pruned port.
        bench.step(self._data("mid-expiry-first"))
        mid = [r for r in bench.trace.forwards
               if r["packet"] == "mid-expiry-first"]
        self.assertEqual(mid, [])
        skipped = [r for r in bench.trace.observations
                   if r.get("packet") == "mid-expiry-first"
                   and r.get("action") == "forward_skipped"]
        self.assertTrue(any(r["reason"] == "segment_pruned" for r in skipped))

        # ... then the new member join restores forwarding.
        bench.step(race_join_event())
        self.assertEqual(
            bench.get_state(RACE_SOURCE, RACE_GROUP_ID).segments[RACE_SEGMENT].status,
            "none")
        bench.step(self._data("after-join"))
        self.assertEqual(
            [r["egress"] for r in bench.trace.forwards
             if r["packet"] == "after-join"],
            ["d0"],
        )

    def test_join_first_packet_between_events_is_forwarded(self):
        bench = self._prefix_bench()
        # Order B: new member join first ...
        bench.step(race_join_event())
        seg = bench.get_state(RACE_SOURCE, RACE_GROUP_ID).segments[RACE_SEGMENT]
        self.assertEqual(seg.status, "none")
        self.assertEqual(seg.listeners, {"hNew"})
        self.assertTrue(bench.timers[RACE_TIMER_ID].canceled)

        # ... a same-instant data packet in the gap is still forwarded.
        bench.step(self._data("mid-join-first"))
        mid = [r for r in bench.trace.forwards
               if r["packet"] == "mid-join-first"]
        self.assertEqual([r["egress"] for r in mid], ["d0"])

        # ... the later expiry callback is a no-op skip.
        bench.step(race_expiry_event())
        self.assertEqual(
            [r for r in bench.trace.observations
             if r.get("action") == "prune_committed"],
            [],
        )
        self.assertTrue(
            any(r.get("action") == "timer_fire_skipped"
                and r.get("reason") == "canceled_before_expiry"
                for r in bench.trace.observations)
        )


if __name__ == "__main__":
    unittest.main()
