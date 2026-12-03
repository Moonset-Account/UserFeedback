"""Tests for gate-numbered redelivery, interleaved circuits and concurrency."""

import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rss_crosscount.crosscount import cross_count
from rss_crosscount.engine import RSSCalculator


class TestInterleavedCircuits(unittest.TestCase):
    def test_two_lines_same_gate_number_interleaved_with_redelivery(self):
        eng = RSSCalculator(p=7, seed=7)
        cA = eng.create_circuit("line-A")
        cB = eng.create_circuit("line-B")

        eng.add_input(cA, "x", 3)
        eng.add_input(cA, "y", 4)
        eng.add_input(cB, "x", 2)
        eng.add_input(cB, "y", 5)

        # Both multiplication runs are prepared before either is delivered.
        run_a = eng.prepare_mul(cA, "gate-mul", "x", "y")
        run_b = eng.prepare_mul(cB, "gate-mul", "x", "y")
        self.assertEqual(len(run_a.envelopes), 3)
        self.assertEqual(len(run_b.envelopes), 3)

        # Deliver line B first, then A (cross-line interleaving).
        eng.deliver_gate(cB, "gate-mul")
        self.assertTrue(eng.all_outputs_ready(cB, "gate-mul"))
        self.assertFalse(eng.all_outputs_ready(cA, "gate-mul"))
        eng.deliver_gate(cA, "gate-mul")
        self.assertTrue(eng.all_outputs_ready(cA, "gate-mul"))

        # Repeat both gate deliveries by gate number.
        eng.redeliver_gate(cA, "gate-mul", times=2)
        eng.redeliver_gate(cB, "gate-mul", times=2)

        self.assertEqual(eng.accept(cA, "gate-mul"), (3 * 4) % 7)
        self.assertEqual(eng.accept(cB, "gate-mul"), (2 * 5) % 7)
        # 3 envelopes per line, 2 extra redelivery rounds each -> 12 dups.
        self.assertEqual(sum(p.duplicate_count for p in eng.parties), 12)
        # Circuit namespaces did not collide despite identical gate/wire ids.
        self.assertEqual(len(eng.gate_runs), 2)

    def test_multi_gate_schedule_with_downstream_add_after_delivery(self):
        eng = RSSCalculator(p=13, seed=11)
        cA = eng.create_circuit("A")
        cB = eng.create_circuit("B")

        # Circuit A: (a*b) + (c*d)
        for name, val in (("a", 2), ("b", 3), ("c", 4), ("d", 5)):
            eng.add_input(cA, name, val)
        # Circuit B: e*f
        eng.add_input(cB, "e", 6)
        eng.add_input(cB, "f", 7)

        p1 = eng.prepare_mul(cA, "m1", "a", "b", output_wire="p1")
        p2 = eng.prepare_mul(cA, "m2", "c", "d", output_wire="p2")
        mb = eng.prepare_mul(cB, "mb", "e", "f", output_wire="pb")

        # Schedule in a deliberately scrambled order.
        eng.deliver_gate(cB, "mb")
        eng.deliver_gate(cA, "m2")
        eng.deliver_gate(cA, "m1")

        # Downstream addition is only valid once upstream pairs are complete.
        eng.add(cA, "sum", "p1", "p2")
        self.assertEqual(eng.accept(cA, "sum"), (2 * 3 + 4 * 5) % 13)
        self.assertEqual(eng.accept(cB, "pb"), (6 * 7) % 13)
        self.assertIsNotNone(p1 and p2 and mb)

    def test_out_of_order_node_queue_drain(self):
        eng = RSSCalculator(p=5, seed=5)
        cid = eng.create_circuit("c")
        # Three independent product gates; each node queue ends with 3 msgs.
        for g, (x, y) in enumerate(((1, 1), (2, 3), (4, 2))):
            eng.add_input(cid, f"x{g}", x)
            eng.add_input(cid, f"y{g}", y)
            eng.prepare_mul(cid, f"g{g}", f"x{g}", f"y{g}")

        # Drain recipient queues in a scrambled node order (2, 0, 1).
        for node in (2, 0, 1):
            for env in eng.mailbox.pop(node):
                eng.parties[node].receive(env)

        expected = [(1 * 1) % 5, (2 * 3) % 5, (4 * 2) % 5]
        for g, exp in enumerate(expected):
            self.assertTrue(eng.all_outputs_ready(cid, f"g{g}"))
            self.assertEqual(eng.accept(cid, f"g{g}"), exp)

    def test_concurrent_circuit_evaluations_on_shared_engine(self):
        eng = RSSCalculator(p=11, seed=2026)
        results = {}
        errors = []

        def worker(tag, flags):
            try:
                res = cross_count(
                    flags,
                    flags,
                    p=11,
                    engine=eng,
                    circuit_id=f"thread-{tag}",
                    compute_side_totals=False,
                )
                results[tag] = res.cross_residue
            except Exception as exc:  # pragma: no cover - failure reporting
                errors.append(exc)

        vectors = [
            ("a", [1, 0, 1, 1, 0]),
            ("b", [0, 1, 1, 0, 1]),
            ("c", [1, 1, 1, 1, 1]),
        ]
        threads = [
            threading.Thread(target=worker, args=(tag, vec))
            for tag, vec in vectors
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(errors, [])
        # cross_count(flags, flags) = sum(flag^2) = sum(flags).
        self.assertEqual(results["a"], sum(vectors[0][1]) % 11)
        self.assertEqual(results["b"], sum(vectors[1][1]) % 11)
        self.assertEqual(results["c"], 5 % 11)
        # All three circuit namespaces coexist on the shared engine.
        self.assertEqual(
            set(eng.circuits), {"thread-a", "thread-b", "thread-c"}
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
