"""Prune-override machinery on shared segments.

Covers: arming the override timer with the configured interval, continued
forwarding inside the override window, revocation by a PruneOverride from
another router that still has listeners, the explicit expiry path,
point-to-point immediate prune, and timer restart on repeated Prunes.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcast_replay import (
    ReplayBench,
    Topology,
    run_scenario,
    override_timer_id,
    override_revoke_scenario,
    MsgKind,
)
from mcast_replay.scenarios import S1, GROUP, demo_topology


def actions(trace, action):
    return [r for r in trace.observations if r.get("action") == action]


class OverrideRevokeScenarioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run_scenario(override_revoke_scenario())
        cls.trace = cls.result.trace
        cls.bench = cls.result.bench

    def test_timer_armed_with_override_interval(self):
        armed = actions(self.trace, "prune_armed")
        self.assertEqual(len(armed), 1)
        rec = armed[0]
        self.assertEqual(rec["segment"], "lanA")
        self.assertEqual(rec["from"], "RA")
        self.assertEqual(rec["override_interval"], 8.0)
        # Prune at t=2 + interval 8 -> due at t=10.
        self.assertEqual(rec["due_at"], 10.0)
        self.assertEqual(rec["timer_id"],
                         override_timer_id(S1, GROUP, "lanA"))

    def test_traffic_continues_during_override_window(self):
        # ov-p2 at t=5 is inside the window (timer due t=10, override at t=6
        # happens after this packet) and must still be forwarded onto d0.
        p2 = [r for r in self.trace.forwards if r["packet"] == "ov-p2"]
        self.assertEqual([r["egress"] for r in p2], ["d0"])

    def test_override_revokes_pending_prune(self):
        revoked = actions(self.trace, "prune_revoked")
        self.assertEqual(len(revoked), 1)
        self.assertIn("prune_override:RB", revoked[0]["reason"])
        canceled = actions(self.trace, "timer_canceled")
        self.assertTrue(any(r["timer_id"] ==
                            override_timer_id(S1, GROUP, "lanA")
                            and "prune_override:RB" in r["reason"]
                            for r in canceled))
        # The t=10 expiry callback finds the timer already canceled.
        skipped = actions(self.trace, "timer_fire_skipped")
        self.assertEqual(len(skipped), 1)
        self.assertEqual(skipped[0]["reason"], "canceled_before_expiry")
        # The prune never commits.
        self.assertEqual(actions(self.trace, "prune_committed"), [])

    def test_overriding_router_recorded_as_interested(self):
        seg = self.bench.get_state(S1, GROUP).segments["lanA"]
        self.assertIn("RB", seg.interested_peers)
        self.assertIn("RA", seg.pruned_peers)
        self.assertEqual(seg.status, "none")
        self.assertIsNone(seg.prune_timer_id)
        timer = self.bench.timers[override_timer_id(S1, GROUP, "lanA")]
        self.assertTrue(timer.canceled)
        self.assertFalse(timer.fired)

    def test_traffic_after_override_still_forwarded(self):
        p3 = [r for r in self.trace.forwards if r["packet"] == "ov-p3"]
        self.assertEqual([r["egress"] for r in p3], ["d0"])


class SharedExpiryCommitTest(unittest.TestCase):
    """Expiry with no override commits the prune and blocks the port."""

    def _bench(self):
        bench = ReplayBench(demo_topology(), override_interval=8)
        bench.configure_upstream(S1, GROUP, "u0", "U1")
        return bench

    def test_expiry_commits_and_blocks_egress_until_new_join(self):
        bench = self._bench()
        tid = override_timer_id(S1, GROUP, "lanA")
        bench.step({"t": 0, "type": "message", "msg": {
            "kind": MsgKind.JOIN, "source": S1, "group": GROUP,
            "segment": "lanA", "from": "RA"}})
        bench.step({"t": 2, "type": "message", "msg": {
            "kind": MsgKind.PRUNE, "source": S1, "group": GROUP,
            "segment": "lanA", "from": "RA"}})
        # Window packet still flows.
        bench.step({"t": 5, "type": "data", "packet_id": "w",
                    "source": S1, "group": GROUP, "arrival_port": "u0"})
        self.assertEqual(
            [r["egress"] for r in bench.trace.forwards if r["packet"] == "w"],
            ["d0"],
        )
        # Expiry commits.
        bench.step({"t": 10, "type": "fire_timer", "timer_id": tid})
        seg = bench.get_state(S1, GROUP).segments["lanA"]
        self.assertEqual(seg.status, "pruned")
        committed = actions(bench.trace, "prune_committed")
        self.assertEqual(len(committed), 1)
        # Data after commit is not forwarded onto d0.
        bench.step({"t": 10, "type": "data", "packet_id": "after",
                    "source": S1, "group": GROUP, "arrival_port": "u0"})
        self.assertEqual(
            [r for r in bench.trace.forwards if r["packet"] == "after"],
            [],
        )
        # A new member re-activates the segment.
        bench.step({"t": 11, "type": "add_listener", "listener": "hNew",
                    "source": S1, "group": GROUP, "segment": "lanA"})
        self.assertEqual(
            bench.get_state(S1, GROUP).segments["lanA"].status, "none")
        bench.step({"t": 12, "type": "data", "packet_id": "again",
                    "source": S1, "group": GROUP, "arrival_port": "u0"})
        self.assertEqual(
            [r["egress"] for r in bench.trace.forwards
             if r["packet"] == "again"],
            ["d0"],
        )


class PointToPointPruneTest(unittest.TestCase):
    def test_p2p_prune_commits_immediately_without_timer(self):
        topo = Topology(
            ports=[{"id": "u0", "segment": "up"},
                   {"id": "p0", "segment": "edge"}],
            segments=[
                {"id": "up", "port": "u0", "shared": False,
                 "peers": ["U1"], "role": "upstream"},
                {"id": "edge", "port": "p0", "shared": False,
                 "peers": ["N1"], "role": "downstream"},
            ],
        )
        bench = ReplayBench(topo, override_interval=100)
        bench.configure_upstream(S1, GROUP, "u0", "U1")
        bench.step({"t": 0, "type": "add_listener", "listener": "h",
                    "source": S1, "group": GROUP, "segment": "edge"})
        bench.step({"t": 1, "type": "data", "packet_id": "p",
                    "source": S1, "group": GROUP, "arrival_port": "u0"})
        self.assertEqual(
            [r["egress"] for r in bench.trace.forwards if r["packet"] == "p"],
            ["p0"],
        )
        # A Prune on a point-to-point link is effective right away.
        bench.step({"t": 2, "type": "message", "msg": {
            "kind": MsgKind.PRUNE, "source": S1, "group": GROUP,
            "segment": "edge", "from": "N1"}})
        self.assertEqual(actions(bench.trace, "prune_armed"), [])
        self.assertEqual(len(actions(bench.trace, "prune_committed")), 1)
        self.assertEqual(bench.get_state(S1, GROUP).segments["edge"].status,
                         "pruned")
        bench.step({"t": 3, "type": "data", "packet_id": "q",
                    "source": S1, "group": GROUP, "arrival_port": "u0"})
        self.assertEqual(
            [r for r in bench.trace.forwards if r["packet"] == "q"],
            [],
        )


class TimerRestartTest(unittest.TestCase):
    def test_repeated_prune_restarts_window(self):
        bench = ReplayBench(demo_topology(), override_interval=8)
        bench.configure_upstream(S1, GROUP, "u0", "U1")
        tid = override_timer_id(S1, GROUP, "lanA")
        prune = lambda t, who: bench.step({"t": t, "type": "message", "msg": {
            "kind": MsgKind.PRUNE, "source": S1, "group": GROUP,
            "segment": "lanA", "from": who}})
        prune(2, "RA")
        first = bench.timers[tid]
        self.assertEqual(first.due_at, 10.0)
        prune(4, "RB")  # another router prunes / re-arms
        self.assertTrue(first.canceled)
        current = bench.timers[tid]
        self.assertIsNot(current, first)
        self.assertEqual(current.epoch, 2)
        self.assertEqual(current.due_at, 12.0)
        seg = bench.get_state(S1, GROUP).segments["lanA"]
        self.assertEqual(seg.prune_timer_id, tid)
        self.assertEqual(seg.prune_due, 12.0)


if __name__ == "__main__":
    unittest.main()
