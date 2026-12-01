"""Upstream switch and sequence-numbered GraftAck handling.

Core invariants under test:

* switching the reverse path allocates a fresh graft sequence bound to the
  new neighbour/port and emits a sequenced Graft;
* an ack from the OLD neighbour can only complete the OLD request -- it can
  never clear the NEW neighbour's pending request;
* an ack carrying the new sequence but coming from the old neighbour is
  rejected on the ``(seq, neighbour)`` tuple;
* only a matching ``(seq, current neighbour)`` ack completes the request;
* data is accepted solely from the current RPF ingress;
* an incoming downstream Graft is answered by a GraftAck echoing its seq.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcast_replay import (
    ReplayBench,
    run_scenario,
    graft_switch_scenario,
    MsgKind,
)
from mcast_replay.scenarios import S1, GRAFT_GROUP, demo_topology


def ack_results(trace, source=None):
    out = [r for r in trace.observations
           if r.get("action") == "graft_ack_result"]
    if source is not None:
        out = [r for r in out if r.get("source") == source]
    return out


class GraftSwitchScenarioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run_scenario(graft_switch_scenario())
        cls.trace = cls.result.trace
        cls.bench = cls.result.bench
        cls.gs = cls.bench.get_state(S1, GRAFT_GROUP)

    def test_graft_sequence_table_and_bindings(self):
        up = self.gs.upstream
        self.assertEqual(up.port, "u1")
        self.assertEqual(up.neighbor, "U2")
        self.assertEqual(up.generation, 1)
        self.assertEqual(set(up.grafts), {1, 2})
        self.assertEqual(up.grafts[1].neighbor, "U1")
        self.assertEqual(up.grafts[1].port, "u0")
        self.assertEqual(up.grafts[2].neighbor, "U2")
        self.assertEqual(up.grafts[2].port, "u1")
        self.assertTrue(up.grafts[1].acked)   # old ack completed old request
        self.assertTrue(up.grafts[2].acked)   # new ack completed new request
        self.assertEqual(up.pending_seqs(), [])
        self.assertEqual(up.confirmed_seq, 2)
        self.assertEqual(up.phase, "joined")

    def test_old_neighbour_ack_does_not_complete_new_request(self):
        results = ack_results(self.trace)
        self.assertEqual([(r["seq"], r["from"], r["matched"], r["reason"])
                          for r in results],
                         [(1, "U1", True, "matched"),
                          (2, "U1", False, "stale_neighbor"),
                          (2, "U2", True, "matched")])
        # The t=4 ack for the old seq leaves the new seq-2 request pending
        # and the active pointer on seq 2 -- the decisive assertion.
        old_ack = results[0]
        self.assertEqual(old_ack["pending_seqs"], [2])
        self.assertEqual(old_ack["active_seq"], 2)
        self.assertEqual(old_ack["current_neighbor"], "U2")
        # The cross-neighbour seq collision is rejected explicitly.
        collision = results[1]
        self.assertEqual(collision["expected_neighbor"], "U2")
        self.assertEqual(collision["pending_seqs"], [2])

    def test_outgoing_graft_messages(self):
        grafts = [r for r in self.trace.outgoing_controls
                  if r["msg"] == MsgKind.GRAFT and r["source"] == S1]
        self.assertEqual([(r["port"], r["to"], r["seq"]) for r in grafts],
                         [("u0", "U1", 1),
                          ("u1", "U2", 2)])

    def test_rpf_after_switch_accepts_only_new_ingress(self):
        drops = self.trace.drops
        self.assertEqual(len(drops), 1)
        self.assertEqual(drops[0]["packet"], "graft-old-ingress")
        self.assertEqual(drops[0]["reason"], "rpf_check_failed")
        self.assertEqual(drops[0]["port"], "u0")
        self.assertEqual(drops[0]["expected_port"], "u1")
        new = [r for r in self.trace.forwards
               if r["packet"] == "graft-new-ingress"]
        self.assertEqual([r["egress"] for r in new], ["d0"])
        self.assertEqual(new[0]["ingress"], "u1")

    def test_incoming_graft_is_answered_with_echoed_seq(self):
        acks = [r for r in self.trace.outgoing_controls
                if r["msg"] == MsgKind.GRAFT_ACK]
        self.assertEqual(len(acks), 1)
        rec = acks[0]
        self.assertEqual(rec["seq"], 77)
        self.assertEqual(rec["port"], "d0")
        self.assertEqual(rec["to"], "RA")
        self.assertEqual(rec["segment"], "lanA")
        sent = [r for r in self.trace.observations
                if r.get("action") == "graft_ack_sent"]
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["seq"], 77)


class SwitchFromCleanStateTest(unittest.TestCase):
    """Minimal switch: the new graft is seq 1; old neighbour acks seq 1."""

    def _bench_after_switch(self):
        bench = ReplayBench(demo_topology())
        bench.configure_upstream(S1, GRAFT_GROUP, "u0", "U1")
        bench.step({"t": 0, "type": "upstream_change",
                    "source": S1, "group": GRAFT_GROUP,
                    "port": "u1", "neighbor": "U2"})
        return bench

    def test_old_neighbour_ack_with_new_seq_rejected(self):
        bench = self._bench_after_switch()
        up = bench.get_state(S1, GRAFT_GROUP).upstream
        self.assertEqual(up.active_seq, 1)
        self.assertEqual(up.grafts[1].neighbor, "U2")
        # Delayed ack from the old neighbour, carrying the new sequence.
        bench.step({"t": 1, "type": "message", "msg": {
            "kind": MsgKind.GRAFT_ACK, "source": S1, "group": GRAFT_GROUP,
            "from": "U1", "seq": 1}})
        res = ack_results(bench.trace)[-1]
        self.assertFalse(res["matched"])
        self.assertEqual(res["reason"], "stale_neighbor")
        self.assertEqual(up.pending_seqs(), [1])
        self.assertEqual(up.active_seq, 1)
        self.assertFalse(up.grafts[1].acked)
        # The legitimate new neighbour ack completes it.
        bench.step({"t": 2, "type": "message", "msg": {
            "kind": MsgKind.GRAFT_ACK, "source": S1, "group": GRAFT_GROUP,
            "from": "U2", "seq": 1}})
        res = ack_results(bench.trace)[-1]
        self.assertTrue(res["matched"])
        self.assertEqual(up.pending_seqs(), [])
        self.assertEqual(up.active_seq, None)

    def test_unknown_sequence_ack_rejected(self):
        bench = self._bench_after_switch()
        bench.step({"t": 1, "type": "message", "msg": {
            "kind": MsgKind.GRAFT_ACK, "source": S1, "group": GRAFT_GROUP,
            "from": "U2", "seq": 999}})
        res = ack_results(bench.trace)[-1]
        self.assertFalse(res["matched"])
        self.assertEqual(res["reason"], "unknown_seq")
        self.assertEqual(bench.get_state(S1, GRAFT_GROUP).upstream.pending_seqs(),
                         [1])

    def test_ack_on_wrong_ingress_port_rejected(self):
        bench = self._bench_after_switch()
        bench.step({"t": 1, "type": "message", "msg": {
            "kind": MsgKind.GRAFT_ACK, "source": S1, "group": GRAFT_GROUP,
            "from": "U2", "seq": 1, "port": "u0"}})
        res = ack_results(bench.trace)[-1]
        self.assertFalse(res["matched"])
        self.assertEqual(res["reason"], "wrong_ingress")


if __name__ == "__main__":
    unittest.main()
