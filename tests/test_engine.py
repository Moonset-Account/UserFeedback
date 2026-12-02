import unittest

from bootstrap_verifier import (
    BuildGraph,
    ReleasePolicy,
    Seed,
    Stage,
    TransformTable,
    VerifyOptions,
    analyze_seed,
    verify_bootstrap,
)
from bootstrap_verifier.errors import TransformLookupError, VerificationLimitError


def table(rows):
    return TransformTable([((key,), output) for key, output in rows])


class GenerationEngineTests(unittest.TestCase):
    def test_all_stages_read_previous_snapshot_and_converge(self):
        make_a = Stage(
            id="make_a",
            produces="a",
            requires=("b",),
            table=table(
                [
                    (b"b0", b"a1"),
                    (b"b1", b"a1"),
                    (b"b2", b"a2"),
                ]
            ),
        )
        make_b = Stage(
            id="make_b",
            produces="b",
            requires=("a",),
            table=table(
                [
                    (b"a0", b"b1"),
                    (b"a1", b"b2"),
                    (b"a2", b"b2"),
                ]
            ),
        )
        graph = BuildGraph((make_a, make_b))

        # The stage dependency graph is a legal mutual cycle.
        self.assertEqual(graph.cyclic_stage_groups(), (("make_a", "make_b"),))
        self.assertEqual(
            set(graph.dependency_edges()),
            {("make_a", "make_b", "a"), ("make_b", "make_a", "b")},
        )

        seed = Seed("first", {"a": b"a0", "b": b"b0"})
        analysis = analyze_seed(seed, graph)

        # Exact raw trajectories, with every transition using the prior snapshot.
        self.assertEqual(
            [dict(snapshot) for snapshot in analysis.raw_history[:-1]],
            [
                {"a": b"a0", "b": b"b0"},
                {"a": b"a1", "b": b"b1"},
                {"a": b"a1", "b": b"b2"},
                {"a": b"a2", "b": b"b2"},
            ],
        )
        self.assertIsNotNone(analysis.cycle)
        self.assertEqual(analysis.cycle.interval, (3, 4))
        self.assertEqual(analysis.cycle.length, 1)
        self.assertTrue(analysis.stable)
        self.assertEqual(analysis.stable_from_generation, 3)
        self.assertEqual(analysis.stable_public, {"a": b"a2", "b": b"b2"})

    def test_different_source_seeds_reach_same_public_output(self):
        compile_core = Stage(
            id="compile_core",
            produces="core",
            requires=("source",),
            table=table(
                [
                    (b"source-alice", b"core-final"),
                    (b"source-bob", b"core-final"),
                ]
            ),
        )
        link = Stage(
            id="link",
            produces="final",
            requires=("core",),
            table=table(
                [
                    (b"core-init", b"final-waiting"),
                    (b"core-final", b"final-release"),
                ]
            ),
        )
        graph = BuildGraph((compile_core, link))
        policy = ReleasePolicy(target_artifacts=("core", "final"))

        seeds = [
            Seed("alice", {"source": b"source-alice", "core": b"core-init", "final": b"old"}),
            Seed("bob", {"source": b"source-bob", "core": b"core-init", "final": b"old"}),
        ]
        report = verify_bootstrap(seeds, graph, policy)

        self.assertEqual(report.verdict, "PASS")
        self.assertTrue(report.passed)
        self.assertTrue(report.all_seeds_stable)
        self.assertTrue(report.cross_seed_consistent)
        self.assertEqual(report.divergences, [])
        self.assertEqual(
            report.common_public,
            {"core": b"core-final", "final": b"final-release"},
        )
        # Link lags one generation because it reads the previous core snapshot.
        for seed_report in report.seed_reports:
            self.assertEqual(seed_report.stable_from_generation, 2)

    def test_unknown_table_input_is_reported_as_seed_blocker(self):
        stage = Stage("only", "out", ("in",), table([(b"known", b"out")]))
        graph = BuildGraph((stage,))
        seed = Seed("bad", {"in": b"unknown", "out": b"generation-zero-out"})

        with self.assertRaises(TransformLookupError):
            analyze_seed(seed, graph)

        report = verify_bootstrap([seed], graph)
        self.assertFalse(report.passed)
        self.assertEqual(report.verdict, "FAIL")
        self.assertIn("no finite table row", report.blockers[0])
        self.assertEqual(report.seed_reports[0].status, "error")

    def test_explicit_max_rounds_stops_before_cycle(self):
        stage = Stage("loop", "x", ("x",), table([(b"a", b"b"), (b"b", b"a")]))
        graph = BuildGraph((stage,))
        seed = Seed("loop", {"x": b"a"})
        with self.assertRaises(VerificationLimitError):
            analyze_seed(seed, graph, options=VerifyOptions(max_rounds=1))


if __name__ == "__main__":
    unittest.main()
