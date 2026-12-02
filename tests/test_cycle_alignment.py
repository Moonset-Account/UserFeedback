import unittest

from bootstrap_verifier import (
    BuildGraph,
    ReleasePolicy,
    Seed,
    Stage,
    TransformTable,
    verify_bootstrap,
)


def framed(state_id: str, public_value: str) -> bytes:
    # A tiny finite byte-string envelope: an internal polymorphic id followed
    # by the public byte value.  The release normalizer removes the id frame.
    return f"{state_id}|{public_value}".encode("utf-8")


def public_frame(data: bytes) -> bytes:
    return data.split(b"|", 1)[1]


class CycleAlignmentTests(unittest.TestCase):
    def test_first_divergence_uses_cycle_phases_and_reports_both_intervals(self):
        # Seed A has a raw/public cycle of length 2 starting at generation 2:
        #   t2 public q2, t3 public q3, t4 public q2, ...
        a0 = framed("a0", "q0")
        a1 = framed("a1", "q1")
        a2 = framed("a2", "q2")
        a3 = framed("a3", "q3")

        # Seed B has a raw/public cycle of length 3 starting at generation 2:
        #   t2 q2, t3 q3, t4 q4, t5 q2, ...
        b0 = framed("b0", "q0")
        b1 = framed("b1", "q1")
        b2 = framed("b2", "q2")
        b3 = framed("b3", "q3")
        b4 = framed("b4", "q4")

        table = TransformTable(
            [
                ((a0,), a1),
                ((a1,), a2),
                ((a2,), a3),
                ((a3,), a2),
                ((b0,), b1),
                ((b1,), b2),
                ((b2,), b3),
                ((b3,), b4),
                ((b4,), b2),
            ]
        )
        graph = BuildGraph((Stage("advance", "artifact", ("artifact",), table),))
        policy = ReleasePolicy(
            target_artifacts=("artifact",),
            normalizers={"artifact": public_frame},
        )
        seeds = [Seed("cycle-a", {"artifact": a0}), Seed("cycle-b", {"artifact": b0})]

        report = verify_bootstrap(seeds, graph, policy)
        self.assertFalse(report.passed)
        self.assertEqual(len(report.divergences), 1)
        d = report.divergences[0]

        # Generations 0..3 project to identical public bytes; generation 4 is
        # the first phase where the different cycle periods separate.
        self.assertEqual(d.generation, 4)
        self.assertEqual(d.matched_generations, 4)
        self.assertEqual(d.equal_interval_half_open, (0, 4))
        self.assertEqual(d.public_value_a, b"q2")
        self.assertEqual(d.public_value_b, b"q4")
        self.assertEqual(d.cycle_a.interval, (2, 4))
        self.assertEqual(d.cycle_b.interval, (2, 5))
        self.assertEqual(d.phase_a, 0)
        self.assertEqual(d.phase_b, 2)
        self.assertFalse(d.eventually_reconverged)

        seed_a = report.runs["cycle-a"]
        seed_b = report.runs["cycle-b"]
        self.assertEqual(seed_a.cycle.length, 2)
        self.assertEqual(seed_b.cycle.length, 3)
        self.assertFalse(seed_a.stable)
        self.assertFalse(seed_b.stable)

    def test_equivalent_public_periods_do_not_create_false_divergence(self):
        # A uses a two-state raw cycle; B uses a four-state raw cycle whose
        # public sequence is the same q-low/q-high alternation.
        a_low = framed("a-low", "low")
        a_high = framed("a-high", "high")
        b_low_1 = framed("b-low-1", "low")
        b_high_1 = framed("b-high-1", "high")
        b_low_2 = framed("b-low-2", "low")
        b_high_2 = framed("b-high-2", "high")

        table = TransformTable(
            [
                ((a_low,), a_high),
                ((a_high,), a_low),
                ((b_low_1,), b_high_1),
                ((b_high_1,), b_low_2),
                ((b_low_2,), b_high_2),
                ((b_high_2,), b_low_1),
            ]
        )
        graph = BuildGraph((Stage("cycle", "artifact", ("artifact",), table),))
        policy = ReleasePolicy(
            target_artifacts=("artifact",),
            normalizers={"artifact": public_frame},
        )
        seeds = [Seed("a", {"artifact": a_low}), Seed("b", {"artifact": b_low_1})]
        report = verify_bootstrap(seeds, graph, policy)

        # The synchronized public sequences never differ, so there is no
        # pairwise divergence.  Each individual public cycle still varies, so
        # the overall bootstrap convergence criterion is not met.
        self.assertEqual(report.divergences, [])
        self.assertFalse(report.converged)
        self.assertFalse(report.passed)
        self.assertTrue(all(not seed.stable for seed in report.seed_reports))


if __name__ == "__main__":
    unittest.main()
