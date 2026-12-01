"""Two sources sharing one group address must keep independent (S,G) state.

The scenario interleaves S1=10.0.0.1 and S2=10.0.0.2 on group 239.4.4.4,
with separate RPF upstreams (u0/U1 vs u1/U2), separate override timers and
separate forwarding lists.  A prune / timer commit / graft-ack mismatch for
one source must never affect the other.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcast_replay import run_scenario, two_sources_scenario, MsgKind
from mcast_replay.scenarios import S1, S2, SHARED_GROUP


def egresses(trace, packet_id):
    return [r["egress"] for r in trace.forwards
            if r["packet"] == packet_id]


class TwoSourcesIndependenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run_scenario(two_sources_scenario())
        cls.trace = cls.result.trace
        cls.bench = cls.result.bench

    def test_one_state_per_source_group(self):
        self.assertEqual(
            set(self.bench.states.keys()),
            {(S1, SHARED_GROUP), (S2, SHARED_GROUP)},
        )
        s1 = self.bench.get_state(S1, SHARED_GROUP)
        s2 = self.bench.get_state(S2, SHARED_GROUP)
        self.assertEqual(s1.upstream.port, "u0")
        self.assertEqual(s1.upstream.neighbor, "U1")
        self.assertEqual(s2.upstream.port, "u1")
        self.assertEqual(s2.upstream.neighbor, "U2")

    def test_timers_are_namespaced_by_source(self):
        t1 = f"ov:{S1}|{SHARED_GROUP}|lanA"
        t2 = f"ov:{S2}|{SHARED_GROUP}|lanB"
        self.assertIn(t1, self.bench.timers)
        self.assertIn(t2, self.bench.timers)
        self.assertTrue(self.bench.timers[t1].fired)
        self.assertTrue(self.bench.timers[t2].fired)
        # No cross-source timer ids.
        self.assertNotIn(f"ov:{S2}|{SHARED_GROUP}|lanA", self.bench.timers)
        self.assertNotIn(f"ov:{S1}|{SHARED_GROUP}|lanB", self.bench.timers)

    def test_forwarding_lists_are_independent(self):
        # Initial traffic for both sources reaches d0 (both have a listener
        # on the shared lanA segment).
        self.assertEqual(egresses(self.trace, "s1-a"), ["d0"])
        self.assertEqual(egresses(self.trace, "s2-a"), ["d0"])
        # Inside override windows both keep flowing; S2's lanB pending prune
        # also keeps d1 eligible at t=6.
        self.assertEqual(egresses(self.trace, "s1-window"), ["d0"])
        self.assertEqual(egresses(self.trace, "s2-window"), ["d0", "d1"])
        # S1's lanA prune commits at t=7 -> its packet is not forwarded.
        self.assertEqual(egresses(self.trace, "s1-after-prune"), [])
        # S2 is untouched by S1's commit: at t=7 its lanB timer has not
        # fired yet (explicit fire at t=8), so d0 and d1 both carry S2.
        self.assertEqual(egresses(self.trace, "s2-after-other-prune"),
                         ["d0", "d1"])
        # After S1's re-join graft and S2's own lanB expiry:
        # S1 -> d0 restored; S2 -> d0 only (lanB pruned).
        self.assertEqual(egresses(self.trace, "s1-final"), ["d0"])
        self.assertEqual(egresses(self.trace, "s2-final"), ["d0"])

    def test_prune_commit_is_source_scoped(self):
        commits = [r for r in self.trace.observations
                   if r.get("action") == "prune_committed"]
        self.assertEqual(
            [(r["source"], r["segment"]) for r in commits],
            [(S1, "lanA"), (S2, "lanB")],
        )
        s1_lan_a = self.bench.get_state(S1, SHARED_GROUP).segments["lanA"]
        s2_lan_a = self.bench.get_state(S2, SHARED_GROUP).segments["lanA"]
        s2_lan_b = self.bench.get_state(S2, SHARED_GROUP).segments["lanB"]
        # S1 lanA was re-activated by hS1b.
        self.assertEqual(s1_lan_a.status, "none")
        self.assertEqual(s1_lan_a.listeners, {"hS1", "hS1b"})
        # S2's lanA (same group address, same physical segment!) never pruned.
        self.assertEqual(s2_lan_a.status, "none")
        self.assertEqual(s2_lan_a.listeners, {"hS2"})
        # S2's lanB did commit.
        self.assertEqual(s2_lan_b.status, "pruned")

    def test_upstream_controls_are_source_scoped(self):
        out = self.trace.outgoing_controls
        s1_ctrl = [(r["msg"], r["port"], r.get("to"), r.get("seq"))
                   for r in out if r["source"] == S1]
        s2_ctrl = [(r["msg"], r["port"], r.get("to"), r.get("seq"))
                   for r in out if r["source"] == S2]
        self.assertEqual(
            s1_ctrl,
            [("join", "u0", "U1", None),
             ("prune", "u0", "U1", None),
             ("graft", "u0", "U1", 1)],
        )
        # S2 never loses its lanA listener, so it only sends the initial join.
        self.assertEqual(s2_ctrl, [("join", "u1", "U2", None)])

    def test_graft_ack_is_source_and_neighbour_scoped(self):
        results = [r for r in self.trace.observations
                   if r.get("action") == "graft_ack_result"
                   and r.get("source") == S1]
        self.assertEqual(
            [(r["seq"], r["from"], r["matched"], r["reason"]) for r in results],
            [(1, "U2", False, "stale_neighbor"),
             (1, "U1", True, "matched")],
        )
        s1_up = self.bench.get_state(S1, SHARED_GROUP).upstream
        self.assertEqual(s1_up.pending_seqs(), [])
        # S2 has no graft requests at all and is unaffected.
        s2_up = self.bench.get_state(S2, SHARED_GROUP).upstream
        self.assertEqual(s2_up.grafts, {})
        self.assertEqual(s2_up.confirmed_seq, None)

    def test_rpf_is_per_source_ingress(self):
        # Direct cross-source ingress checks via fresh steps on the same bench.
        bench = self.bench
        bench.step({"t": 20, "type": "data", "packet_id": "cross-s2-on-u0",
                    "source": S2, "group": SHARED_GROUP,
                    "arrival_port": "u0"})
        bench.step({"t": 20, "type": "data", "packet_id": "cross-s1-on-u1",
                    "source": S1, "group": SHARED_GROUP,
                    "arrival_port": "u1"})
        drops = bench.trace.drops
        cross = {(r["packet"], r["reason"], r.get("expected_port"))
                 for r in drops if r["packet"].startswith("cross-")}
        self.assertEqual(
            cross,
            {("cross-s2-on-u0", "rpf_check_failed", "u1"),
             ("cross-s1-on-u1", "rpf_check_failed", "u0")},
        )
        # No forwards were produced for the cross-ingress packets.
        self.assertEqual(
            [r for r in bench.trace.forwards
             if r["packet"].startswith("cross-")],
            [],
        )


if __name__ == "__main__":
    unittest.main()
