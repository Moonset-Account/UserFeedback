"""Tests for per-scenario replay of request allocation."""
import unittest
from fractions import Fraction

from capacity_bounds import Request, Route, Scenario, replay

F = Fraction


def make_scenario(routes, capacities, failed=(), name="s"):
    return Scenario(
        name=name,
        failed_domains=frozenset(failed),
        routes=tuple(routes),
        capacities=capacities,
    )


class TestReplayBasics(unittest.TestCase):
    def test_priority_order_and_fallback(self):
        # r1's backend fits only one request; the second spills to r2.
        sc = make_scenario(
            [Route("r1", "b1"), Route("r2", "b2")], {"b1": 4, "b2": 4}
        )
        reqs = [
            Request("low", priority=1, demand=4),
            Request("high", priority=9, demand=4),
        ]
        rep = replay(sc, reqs)
        self.assertEqual(rep.served_volume, F(8))
        self.assertEqual(rep.success_ratio, F(1))
        # high priority is served first and takes the preferred route r1
        self.assertEqual(rep.placements, (("high", "r1"), ("low", "r2")))
        self.assertEqual(rep.unserved_requests, ())

    def test_shared_backend_contention(self):
        # r1 and r2 map to the same backend: choosing r1 consumes r2's pool.
        sc = make_scenario(
            [Route("r1", "b1"), Route("r2", "b1"), Route("r3", "b2")],
            {"b1": 5, "b2": 4},
        )
        reqs = [
            Request("a", priority=2, demand=4),
            Request("b", priority=1, demand=4),
        ]
        rep = replay(sc, reqs)
        # a takes r1 (b1: 5->1); b cannot use r1/r2 (1 < 4) and falls to r3.
        self.assertEqual(
            rep.placements, (("a", "r1"), ("b", "r3"))
        )
        self.assertEqual(rep.served_volume, F(8))

    def test_unserved_when_capacity_exhausted(self):
        sc = make_scenario([Route("r1", "b1")], {"b1": 3})
        reqs = [Request("a", 1, 2), Request("b", 1, 2)]
        rep = replay(sc, reqs)
        self.assertEqual(rep.served_volume, F(2))
        self.assertEqual(rep.success_ratio, F(1, 2))
        self.assertEqual(rep.placements, (("a", "r1"),))
        self.assertEqual(rep.unserved_requests, ("b",))

    def test_interleaved_priorities_and_backends(self):
        # Input order interleaves priorities; two routes share backend b1.
        sc = make_scenario(
            [Route("r1", "b1"), Route("r2", "b1"), Route("r3", "b2")],
            {"b1": 5, "b2": 5},
        )
        reqs = [
            Request("A", priority=1, demand=3),
            Request("B", priority=3, demand=3),
            Request("C", priority=2, demand=2),
            Request("D", priority=3, demand=2),
        ]
        rep = replay(sc, reqs)
        # Service order: B, D (tie keeps input order), C, A.
        # B -> r1 (b1 5->2), D -> r1 (b1 2->0), C spills to r3, A -> r3.
        self.assertEqual(
            rep.placements,
            (("B", "r1"), ("D", "r1"), ("C", "r3"), ("A", "r3")),
        )
        self.assertEqual(rep.served_volume, F(10))

    def test_interleaved_low_priority_squeezed_out(self):
        # Same interleaving, but b2 is smaller: lowest-priority A (first in
        # input order) is the one squeezed out.
        sc = make_scenario(
            [Route("r1", "b1"), Route("r2", "b1"), Route("r3", "b2")],
            {"b1": 5, "b2": 2},
        )
        reqs = [
            Request("A", priority=1, demand=3),
            Request("B", priority=3, demand=3),
            Request("C", priority=2, demand=2),
            Request("D", priority=3, demand=2),
        ]
        rep = replay(sc, reqs)
        self.assertEqual(
            rep.placements, (("B", "r1"), ("D", "r1"), ("C", "r3"))
        )
        self.assertEqual(rep.unserved_requests, ("A",))
        self.assertEqual(rep.served_volume, F(7))
        self.assertEqual(rep.success_ratio, F(7, 10))

    def test_fractional_demands_and_capacities(self):
        sc = make_scenario([Route("r1", "b1")], {"b1": F(3, 2)})
        reqs = [Request("a", 1, F(3, 4)), Request("b", 1, F(3, 4))]
        rep = replay(sc, reqs)
        self.assertEqual(rep.served_volume, F(3, 2))
        self.assertEqual(rep.success_ratio, F(1))


class TestValidation(unittest.TestCase):
    def test_unknown_backend_rejected(self):
        with self.assertRaises(ValueError):
            make_scenario([Route("r1", "ghost")], {"b1": 1})

    def test_negative_capacity_rejected(self):
        with self.assertRaises(ValueError):
            make_scenario([Route("r1", "b1")], {"b1": -1})

    def test_zero_and_negative_demand_rejected(self):
        with self.assertRaises(ValueError):
            Request("a", 1, 0)
        with self.assertRaises(ValueError):
            Request("a", 1, -2)

    def test_float_rejected_to_protect_exactness(self):
        with self.assertRaises(TypeError):
            Request("a", 1, 0.5)
        with self.assertRaises(TypeError):
            make_scenario([Route("r1", "b1")], {"b1": 1.5})

    def test_string_fractions_accepted(self):
        req = Request("a", 1, "3/4")
        self.assertEqual(req.demand, F(3, 4))
        sc = make_scenario([Route("r1", "b1")], {"b1": "5/2"})
        self.assertEqual(sc.capacities["b1"], F(5, 2))


if __name__ == "__main__":
    unittest.main()
