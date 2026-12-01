"""Normal-path replay tests: join, per-segment forwarding, leave, prune,
re-join graft/ack and RPF ingress checks.
"""

import sys
import unittest
from pathlib import Path

# Make the in-repo `mcast_replay` package importable regardless of cwd
# (also under `python -I`, which omits the working directory from sys.path).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcast_replay import (
    ReplayBench,
    ScenarioError,
    Topology,
    run_scenario,
    basic_scenario,
    demo_topology,
    MsgKind,
)
from mcast_replay.scenarios import S1, GROUP


def egresses_for(trace, packet_id):
    return [
        r["egress"]
        for r in trace.forwards
        if r["packet"] == packet_id
    ]


def outgoing(trace, msg=None, source=None):
    out = trace.outgoing_controls
    if msg is not None:
        out = [r for r in out if r["msg"] == msg]
    if source is not None:
        out = [r for r in out if r["source"] == source]
    return out


class BasicScenarioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run_scenario(basic_scenario())
        cls.trace = cls.result.trace
        cls.bench = cls.result.bench

    def test_forward_ports_follow_listeners_per_segment(self):
        # First listener on lanA only -> only d0.
        self.assertEqual(egresses_for(self.trace, "p1"), ["d0"])
        # Second listener on lanB -> both downstream ports.
        self.assertEqual(egresses_for(self.trace, "p2"), ["d0", "d1"])
        # h1 leaves lanA while h2 remains on lanB -> only d1.
        self.assertEqual(egresses_for(self.trace, "p3"), ["d1"])
        # Last listener leaves -> RPF accepted but no downstream egress.
        self.assertEqual(egresses_for(self.trace, "p4"), [])
        # Re-join on lanA + sequenced ack -> d0 again.
        self.assertEqual(egresses_for(self.trace, "p5"), ["d0"])

    def test_forward_records_carry_ingress_and_segment(self):
        p2 = [r for r in self.trace.forwards if r["packet"] == "p2"]
        self.assertEqual({r["ingress"] for r in p2}, {"u0"})
        self.assertEqual({r["segment"] for r in p2}, {"lanA", "lanB"})
        self.assertTrue(all(r["source"] == S1 and r["group"] == GROUP
                            for r in p2))

    def test_upstream_control_sequence_join_prune_graft_ack(self):
        ctrl = outgoing(self.trace, source=S1)
        seq = [(r["msg"], r["port"], r.get("to"), r.get("seq"), r["t"])
               for r in ctrl]
        self.assertEqual(
            seq,
            [
                ("join", "u0", "U1", None, 0.0),
                ("prune", "u0", "U1", None, 6.0),
                ("graft", "u0", "U1", 1, 8.0),
            ],
        )

    def test_graft_ack_matches_sequence_and_completes(self):
        results = self.trace.of_kind(action="graft_ack_result")
        self.assertEqual(len(results), 1)
        rec = results[0]
        self.assertTrue(rec["matched"])
        self.assertEqual(rec["reason"], "matched")
        self.assertEqual(rec["seq"], 1)
        self.assertEqual(rec["from"], "U1")
        self.assertEqual(rec["pending_seqs"], [])
        gs = self.bench.get_state(S1, GROUP)
        self.assertEqual(gs.upstream.confirmed_seq, 1)
        self.assertEqual(gs.upstream.pending_seqs(), [])
        self.assertEqual(gs.upstream.phase, "joined")

    def test_final_listener_sets(self):
        lan_a = self.bench.get_state(S1, GROUP).segments["lanA"]
        lan_b = self.bench.get_state(S1, GROUP).segments["lanB"]
        self.assertEqual(lan_a.listeners, {"h3"})
        self.assertEqual(lan_b.listeners, set())

    def test_no_unexpected_drops(self):
        # p4 has no egress but that is an observation, not an RPF drop.
        self.assertEqual(self.trace.drops, [])


class DirectApiAndValidationTest(unittest.TestCase):
    def _bench(self):
        return ReplayBench(demo_topology())

    def test_rpf_drop_on_wrong_ingress(self):
        bench = self._bench()
        bench.configure_upstream(S1, GROUP, "u0", "U1")
        bench.step({"t": 0, "type": "add_listener", "listener": "h",
                    "source": S1, "group": GROUP, "segment": "lanA"})
        # Packet arrives on the other upstream port -> RPF violation.
        bench.step({"t": 1, "type": "data", "packet_id": "x1",
                    "source": S1, "group": GROUP, "arrival_port": "u1"})
        self.assertEqual(len(bench.trace.forwards), 0)
        drops = bench.trace.drops
        self.assertEqual(len(drops), 1)
        self.assertEqual(drops[0]["reason"], "rpf_check_failed")
        self.assertEqual(drops[0]["expected_port"], "u0")
        self.assertEqual(drops[0]["port"], "u1")
        # Correct ingress forwards.
        bench.step({"t": 2, "type": "data", "packet_id": "x2",
                    "source": S1, "group": GROUP, "arrival_port": "u0"})
        self.assertEqual([r["egress"] for r in bench.trace.forwards], ["d0"])

    def test_data_for_unknown_state_is_dropped(self):
        bench = self._bench()
        bench.step({"t": 0, "type": "data", "packet_id": "z",
                    "source": "9.9.9.9", "group": "239.9.9.9",
                    "arrival_port": "u0"})
        self.assertEqual(bench.trace.drops[0]["reason"], "no_state")

    def test_data_without_upstream_config_is_dropped(self):
        bench = self._bench()
        # Create the (S,G) state via a membership event, but never configure
        # an RPF upstream ingress.
        bench.step({"t": 0, "type": "add_listener", "listener": "h",
                    "source": S1, "group": GROUP, "segment": "lanA"})
        bench.step({"t": 1, "type": "data", "packet_id": "z",
                    "source": S1, "group": GROUP, "arrival_port": "u0"})
        self.assertEqual(bench.trace.drops[0]["reason"],
                         "no_upstream_ingress")

    def test_malformed_events_raise_scenario_error(self):
        bench = self._bench()
        bad_events = [
            {},
            {"type": "nope"},
            {"type": "add_listener", "source": S1},  # missing group/seg/listener
            {"type": "add_listener", "source": S1, "group": GROUP,
             "segment": "lanA"},  # missing listener
            {"type": "data", "source": S1, "group": GROUP},  # missing port
            {"type": "message", "msg": {"kind": "bogus"}},
            {"type": "message", "msg": {"kind": "graft", "seq": "x"}},
            {"type": "fire_timer"},
        ]
        for ev in bad_events:
            with self.subTest(event=ev):
                with self.assertRaises(ScenarioError):
                    bench.step(ev)

    def test_unknown_topology_references_raise(self):
        with self.assertRaises(ScenarioError):
            Topology.from_dict({
                "ports": [{"id": "p", "segment": "nope"}],
                "segments": [{"id": "s", "port": "missing"}],
            })

    def test_step_returns_only_new_records(self):
        bench = self._bench()
        new = bench.step({"t": 0, "type": "set_upstream",
                          "source": S1, "group": GROUP,
                          "port": "u0", "neighbor": "U1"})
        self.assertTrue(all(r in bench.trace.records for r in new))
        self.assertEqual(len(new), 1)


if __name__ == "__main__":
    unittest.main()
