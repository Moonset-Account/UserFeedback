"""Executable verification of the task's headline scenario: a neighbour drops
and returns during the generation-clear, and its old acknowledgements arrive
after the next generation's first advertisement."""

import contextlib
import io
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adj_sync.scenario import build_stale_ack_demo, run_stale_ack_demo
from adj_sync.model import ClearRef, LsaRef


class StaleAckDemoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = build_stale_ack_demo()

    def test_all_scripted_checks_pass(self):
        failed = [c for c in self.report.checks if not c.passed]
        self.assertEqual(failed, [], msg="; ".join(f"{c.name}: {c.detail}" for c in failed))
        self.assertTrue(self.report.all_passed)

    def test_required_ordering_is_actually_observed(self):
        m = self.report.milestone_seq
        self.assertGreater(m["clear_published"], 0)
        self.assertLess(m["clear_published"], m["b_disconnect"])
        self.assertLess(m["b_disconnect"], m["b_reconnect"])
        self.assertLess(m["b_reconnect"], m["generation_advanced"])
        self.assertLess(m["generation_advanced"], m["gen1_first_ad_published"])
        # The core requirement: old clear ACK after the next-gen first ad.
        self.assertLess(m["gen1_first_ad_published"], m["stale_clear_ack"])
        self.assertLess(m["stale_clear_ack"], m["stale_lsa_ack"])

        # Cross-check directly against the global event log for the exact
        # milestone kinds rather than only the script's index helper.
        kinds = [(e.seq, e.kind, e.node, e.detail) for e in self.report.lab.event_log]
        seq_gen1_pub = next(e.seq for e in self.report.lab.event_log
                            if e.kind == "lsa_published" and e.detail.get("gen") == 1)
        seq_stale_clear = next(e.seq for e in self.report.lab.event_log
                               if e.kind == "stale_ack"
                               and e.detail.get("reason") == "clear-already-completed")
        self.assertLess(seq_gen1_pub, seq_stale_clear)

    def test_stale_acks_are_classified_with_full_triples(self):
        a = self.report.lab.nodes["A"]
        reasons = {(n.peer, n.reason): n.target for n in a.stale_acks}
        clear_notice = next(n for n in a.stale_acks if n.reason == "clear-already-completed")
        self.assertIsInstance(clear_notice.target, ClearRef)
        self.assertEqual((clear_notice.target.origin, clear_notice.target.link_id,
                          clear_notice.target.gen), ("A", "L1", 0))
        self.assertEqual(clear_notice.target.digest, self.report.clear_digest)

        lsa_notice = next(n for n in a.stale_acks if n.reason == "old-generation-lsa")
        self.assertIsInstance(lsa_notice.target, LsaRef)
        self.assertEqual((lsa_notice.target.gen, lsa_notice.target.seq,
                          lsa_notice.target.digest),
                         (0, 7, self.report.d7_digest))

    def test_generation_state_unchanged_by_late_acks(self):
        a = self.report.lab.nodes["A"]
        stream = a.streams[("A", "L1")]
        self.assertEqual((stream.gen, stream.phase, stream.seq_next), (1, "normal", 1))
        self.assertIsNone(stream.clear_wait)
        # Completed wait is retained for stale classification.
        self.assertEqual(len(stream.completed_waits), 1)
        self.assertEqual(stream.completed_waits[0].rec.gen, 0)

    def test_final_snapshots_have_edges_and_no_pending(self):
        for name, snap in self.report.snapshot_final.items():
            self.assertEqual(snap.pending_sync, [], msg=name)
        a = self.report.lab.nodes["A"]
        l2_digest = a.streams[("A", "L2")].history[0].digest
        a_edges = {(e.link_id, e.gen, e.seq, e.digest)
                   for e in self.report.snapshot_final["A"].edges}
        self.assertIn(("L1", 1, 0, self.report.gen1_digest), a_edges)
        self.assertIn(("L2", 0, 0, l2_digest), a_edges)
        # The demo scenario never injects conflicts.
        for snap in self.report.snapshot_final.values():
            self.assertEqual(snap.conflicts, [])

    def test_transcript_renders_and_reports_success(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            report = run_stale_ack_demo()
        text = buf.getvalue()
        self.assertTrue(report.all_passed)
        self.assertIn("ALL CHECKS PASSED", text)
        self.assertIn("stale", text.lower())
        self.assertIn("gen 1", text)

    def test_demo_script_runs_as_subprocess(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        proc = subprocess.run(
            [sys.executable, "-I", os.path.join(root, "demo.py")],
            cwd=root, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(proc.returncode, 0,
                         msg=f"stdout:\n{proc.stdout[-2000:]}\nstderr:\n{proc.stderr[-2000:]}")
        self.assertIn("ALL CHECKS PASSED", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
