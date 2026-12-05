import os
import sys
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from call_eval.model import (  # noqa: E402
    BackupTrigger,
    CallTarget,
    DelayDistribution,
    Member,
    Plan,
    Round,
    Scenario,
    Switch,
    as_fraction,
)


class TestRationalParsing(unittest.TestCase):
    def test_accepts_exact_rational_forms(self):
        self.assertEqual(as_fraction(Fraction(1, 3)), Fraction(1, 3))
        self.assertEqual(as_fraction(1), Fraction(1, 1))
        self.assertEqual(as_fraction("1/3"), Fraction(1, 3))
        self.assertEqual(as_fraction("0.5"), Fraction(1, 2))
        self.assertEqual(as_fraction("  2/7 "), Fraction(2, 7))
        self.assertEqual(as_fraction(True), Fraction(1, 1))
        self.assertEqual(as_fraction(False), Fraction(0, 1))

    def test_float_rejected_to_keep_exactness(self):
        with self.assertRaises(ValueError):
            as_fraction(0.1)

    def test_bad_string_and_type(self):
        with self.assertRaises(ValueError):
            as_fraction("not-a-rational")
        with self.assertRaises(TypeError):
            as_fraction([1])


class TestDelayDistribution(unittest.TestCase):
    def test_masses_must_sum_to_one_exactly(self):
        d = DelayDistribution({0: "1/2", 2: "1/2"})
        self.assertEqual(d.masses, {0: Fraction(1, 2), 2: Fraction(1, 2)})
        self.assertEqual(d.support(), (0, 2))
        self.assertEqual(d.mass(2), Fraction(1, 2))
        self.assertEqual(d.mass(9), Fraction(0))

    def test_deterministic_and_weights(self):
        d = DelayDistribution.deterministic(3)
        self.assertEqual(d.masses, {3: Fraction(1)})
        w = DelayDistribution.from_weights({1: 1, 2: 2})
        self.assertEqual(w.masses, {1: Fraction(1, 3), 2: Fraction(2, 3)})

    def test_invalid_distributions(self):
        with self.assertRaises(ValueError):
            DelayDistribution({0: "1/2", 1: "1/2", 2: "1/4"})
        with self.assertRaises(ValueError):
            DelayDistribution({-1: "1"})
        with self.assertRaises(ValueError):
            DelayDistribution({1.5: "1"})  # type: ignore[dict-item]
        with self.assertRaises(ValueError):
            DelayDistribution.from_weights({1: 0})


class TestEntityValidation(unittest.TestCase):
    def test_member_roles(self):
        m = Member.create("A", ["主责", "值班长"])
        self.assertTrue(m.can_serve("主责"))
        self.assertFalse(m.can_serve("复核"))
        with self.assertRaises(ValueError):
            Member.create("A", [])
        with self.assertRaises(ValueError):
            Member.create("", ["x"])

    def test_switch_probability_range(self):
        s = Switch.create("S", "1/3", [("r1", "A"), ("r2", None)])
        self.assertEqual(s.fault_probability, Fraction(1, 3))
        self.assertTrue(s.blocks("r1", "A", True))
        self.assertFalse(s.blocks("r1", "A", False))
        self.assertTrue(s.blocks("r2", "ANY", True))  # whole-round target
        with self.assertRaises(ValueError):
            Switch.create("bad", "4/3")

    def test_call_target_parse_and_wildcard(self):
        self.assertEqual(CallTarget.parse("r1:A").matches("r1", "A"), True)
        self.assertEqual(CallTarget.parse("r1:A").matches("r1", "B"), False)
        self.assertEqual(CallTarget.parse("r1").matches("r1", "B"), True)
        wild = CallTarget.parse(["*", "A"])
        self.assertEqual(wild.matches("any-round", "A"), True)
        self.assertEqual(wild.matches("any-round", "B"), False)
        all_calls = CallTarget.parse(["*", None])
        self.assertEqual(all_calls.matches("x", "y"), True)
        with self.assertRaises(TypeError):
            CallTarget.parse(123)

    def test_plan_rounds(self):
        r1 = Round.create("r1", 0, ["A"])
        r2 = Round.create("r2", 2, ["B"], backup={"watch": ["A"]})
        plan = Plan.create("p", [r1, r2])
        self.assertEqual(plan.round("r2").backup.watch, ("A",))
        self.assertEqual(plan.round("r2").backup.watched_ids(plan), ("A",))
        with self.assertRaises(ValueError):
            Plan.create("dup", [r1, Round.create("r1", 1, ["B"])])
        with self.assertRaises(ValueError):
            Round.create("bad-time", -1, ["A"])
        with self.assertRaises(ValueError):
            Round.create("no-contacts", 0, [])

    def test_scenario_validation_catches_unknowns(self):
        members = {"A": Member.create("A", ["主责"])}
        plan = Plan.create("p", [Round.create("r1", 0, ["A"])])
        with self.assertRaises(KeyError):
            Scenario(plan=plan, members=members, delays={}).validate()
        # A contacted member missing from the member table is rejected.
        bad_plan = Plan.create("p2", [Round.create("r1", 0, ["Z"])])
        bad_scn = Scenario(
            plan=bad_plan,
            members=members,
            delays={"Z": DelayDistribution.deterministic(0)},
        )
        with self.assertRaises(ValueError):
            bad_scn.validate()
        with self.assertRaises(ValueError):
            Scenario(
                plan=plan, members=members, delays={"A": DelayDistribution.deterministic(0)},
                horizon=0,
            ).validate()
        with self.assertRaises(ValueError):
            Scenario(
                plan=plan, members=members, delays={"A": DelayDistribution.deterministic(0)},
                required_roles=("only-one",),
            ).validate()
        with self.assertRaises(ValueError):
            Scenario(
                plan=plan, members=members, delays={"A": DelayDistribution.deterministic(0)},
                basis="bogus",
            ).validate()

    def test_backup_trigger_after_round_watches_contacts(self):
        t = BackupTrigger.create(after_round="r1")
        plan = Plan.create("p", [
            Round.create("r1", 0, ["A", "B"]),
            Round.create("b", 2, ["C"], backup=t),
        ])
        self.assertEqual(t.watched_ids(plan), ("A", "B"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
