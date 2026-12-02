import json
import unittest

from bootstrap_verifier import (
    BuildGraph,
    ReleasePolicy,
    Seed,
    Stage,
    TransformTable,
    verify_bootstrap,
)


def envelope(payload: str, generated_at: str, route: str) -> bytes:
    return json.dumps(
        {
            "payload": payload,
            "generated_at": generated_at,
            "route": route,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


class PolymorphicCycleTests(unittest.TestCase):
    def test_raw_polymorphic_cycle_with_invariant_public_output_passes(self):
        raw_a = envelope("same-public-artifact", "2026-01-01T00:00:00Z", "left")
        raw_b = envelope("same-public-artifact", "2026-01-02T00:00:00Z", "right")

        # The finite table deliberately distinguishes the raw metadata fields;
        # each raw state advances to the other.  The release projection removes
        # both metadata fields before public comparison.
        table = TransformTable([((raw_a,), raw_b), ((raw_b,), raw_a)])
        graph = BuildGraph((Stage("rotate_metadata", "pkg", ("pkg",), table),))
        policy = ReleasePolicy(
            target_artifacts=("pkg",),
            normalizers={
                "pkg": lambda data: json.dumps(
                    {
                        key: value
                        for key, value in json.loads(data).items()
                        if key not in {"generated_at", "route"}
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            },
        )

        seeds = [
            Seed("seed-from-source-a", {"pkg": raw_a}),
            Seed("seed-from-source-b", {"pkg": raw_b}),
        ]
        report = verify_bootstrap(seeds, graph, policy)

        self.assertEqual(report.verdict, "PASS")
        self.assertTrue(report.passed)
        self.assertTrue(report.converged)
        self.assertTrue(report.cross_seed_consistent)
        self.assertEqual(report.divergences, [])
        self.assertEqual(len(report.seed_reports), 2)

        for seed_report in report.seed_reports:
            self.assertTrue(seed_report.stable)
            self.assertEqual(seed_report.stable_from_generation, 0)
            self.assertIsNotNone(seed_report.cycle)
            self.assertEqual(seed_report.cycle.interval, (0, 2))
            self.assertEqual(seed_report.cycle.length, 2)
            self.assertTrue(seed_report.public_cycle_constant)
            self.assertTrue(seed_report.internal_polymorphic_cycle)
            # The two raw cycle states have different SHA-256 values, while the
            # projected public cycle fingerprints are identical.
            self.assertEqual(len(seed_report.public_cycle_fingerprints), 2)
            self.assertEqual(
                seed_report.public_cycle_fingerprints[0],
                seed_report.public_cycle_fingerprints[1],
            )
            self.assertEqual(
                seed_report.stable_public["pkg"],
                b'{"payload":"same-public-artifact"}',
            )

        # The engine retained and used the original metadata bytes in transitions.
        run_a = report.runs["seed-from-source-a"]
        self.assertEqual(run_a.raw_history[0]["pkg"], raw_a)
        self.assertEqual(run_a.raw_history[1]["pkg"], raw_b)
        self.assertEqual(run_a.raw_at(100)["pkg"], raw_a if 100 % 2 == 0 else raw_b)

        # The report is JSON-serializable and carries recomputable evidence.
        encoded = report.to_json()
        restored = json.loads(encoded)
        self.assertEqual(restored["verdict"], "PASS")
        self.assertEqual(
            restored["seeds"][0]["cycle"]["interval_half_open"],
            [0, 2],
        )
        self.assertIn("sha256", restored["common_public_artifacts"]["pkg"])

    def test_raw_cycle_that_changes_public_bytes_fails_with_interval(self):
        public_one = json.dumps(
            {"payload": "one", "generated_at": "2026-01-01T00:00:00Z"},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        public_two = json.dumps(
            {"payload": "two", "generated_at": "2026-01-02T00:00:00Z"},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        table = TransformTable([((public_one,), public_two), ((public_two,), public_one)])
        graph = BuildGraph((Stage("rotate", "pkg", ("pkg",), table),))
        policy = ReleasePolicy(
            target_artifacts=("pkg",),
            normalizers={
                "pkg": lambda data: json.dumps(
                    {k: v for k, v in json.loads(data).items() if k != "generated_at"},
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode()
            },
        )

        report = verify_bootstrap([Seed("changing", {"pkg": public_one})], graph, policy)

        self.assertFalse(report.passed)
        self.assertEqual(report.verdict, "FAIL")
        seed_report = report.seed_reports[0]
        self.assertFalse(seed_report.stable)
        self.assertFalse(seed_report.public_cycle_constant)
        self.assertFalse(seed_report.internal_polymorphic_cycle)
        self.assertEqual(seed_report.cycle.interval, (0, 2))
        self.assertTrue(any("public artifacts are not constant" in b for b in report.blockers))


if __name__ == "__main__":
    unittest.main()
