import hashlib
import json
import unittest

from bootstrap_verifier import (
    BuildGraph,
    ReleasePolicy,
    Seed,
    Stage,
    TransformTable,
    VerifyOptions,
    verify_bootstrap,
)


def state(payload: str, tick: int, route: str, generated_at: str) -> bytes:
    return json.dumps(
        {
            "payload": payload,
            "tick": tick,
            "route": route,
            "generated_at": generated_at,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def public_project(raw: bytes) -> bytes:
    obj = json.loads(raw)
    for key in ("tick", "route", "generated_at"):
        obj.pop(key, None)
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


class TemporaryEqualityDivergenceTests(unittest.TestCase):
    def build_task(self):
        a0 = state("shared", 0, "alpha", "2026-01-01T00:00:00Z")
        a1 = state("shared", 1, "alpha", "2026-01-01T01:00:00Z")
        a2 = state("branch-alpha", 2, "alpha", "2026-01-01T02:00:00Z")

        b0 = state("shared", 0, "beta", "2026-02-01T00:00:00Z")
        b1 = state("shared", 1, "beta", "2026-02-01T01:00:00Z")
        b2 = state("branch-beta", 2, "beta", "2026-02-01T02:00:00Z")

        table = TransformTable(
            [
                ((a0,), a1),
                ((a1,), a2),
                ((a2,), a2),
                ((b0,), b1),
                ((b1,), b2),
                ((b2,), b2),
            ]
        )
        graph = BuildGraph((Stage("advance", "pkg", ("pkg",), table),))
        policy = ReleasePolicy(
            target_artifacts=("pkg",),
            normalizers={"pkg": public_project},
        )
        seeds = [Seed("source-alpha", {"pkg": a0}), Seed("source-beta", {"pkg": b0})]
        expected = {
            "a0": a0,
            "a1": a1,
            "a2": a2,
            "b0": b0,
            "b1": b1,
            "b2": b2,
        }
        return graph, policy, seeds, expected

    def test_temporary_public_equality_then_persistent_divergence(self):
        graph, policy, seeds, states = self.build_task()
        report = verify_bootstrap(seeds, graph, policy)

        self.assertFalse(report.passed)
        self.assertEqual(report.verdict, "FAIL")
        self.assertTrue(report.all_seeds_stable)
        self.assertFalse(report.cross_seed_consistent)
        self.assertIsNone(report.common_public)
        self.assertEqual(len(report.divergences), 1)

        divergence = report.divergences[0]
        self.assertEqual(divergence.seed_a, "source-alpha")
        self.assertEqual(divergence.seed_b, "source-beta")
        self.assertEqual(divergence.generation, 2)
        self.assertEqual(divergence.matched_generations, 2)
        self.assertEqual(divergence.equal_interval_half_open, (0, 2))
        self.assertEqual(divergence.artifact_id, "pkg")

        expected_public_a = public_project(states["a2"])
        expected_public_b = public_project(states["b2"])
        self.assertEqual(divergence.public_value_a, expected_public_a)
        self.assertEqual(divergence.public_value_b, expected_public_b)
        self.assertEqual(divergence.raw_value_a, states["a2"])
        self.assertEqual(divergence.raw_value_b, states["b2"])

        # Evidence hashes are independently recomputable with hashlib.
        self.assertEqual(
            divergence.public_hash_a,
            hashlib.sha256(expected_public_a).hexdigest(),
        )
        self.assertEqual(
            divergence.public_hash_b,
            hashlib.sha256(expected_public_b).hexdigest(),
        )
        self.assertEqual(divergence.public_hash_a, hashlib.sha256(public_project(states["a2"])).hexdigest())
        self.assertEqual(divergence.raw_hash_b, hashlib.sha256(states["b2"]).hexdigest())

        # Both trajectories enter a one-state raw cycle exactly at the first
        # divergent generation; the report gives the half-open interval [2, 3).
        self.assertEqual(divergence.cycle_a.interval, (2, 3))
        self.assertEqual(divergence.cycle_b.interval, (2, 3))
        self.assertEqual(divergence.phase_a, 0)
        self.assertEqual(divergence.phase_b, 0)
        self.assertFalse(divergence.eventually_reconverged)
        self.assertTrue(divergence.to_dict()["persistent_separation"])

        serialized = json.loads(report.to_json())
        first = serialized["divergences"][0]
        self.assertEqual(first["first_divergence_generation"], 2)
        self.assertEqual(first["equal_interval_half_open"], [0, 2])
        self.assertEqual(first["seed_a_evidence"]["public_hex"], expected_public_a.hex())
        self.assertEqual(first["seed_b_evidence"]["raw_hex"], states["b2"].hex())
        self.assertEqual(first["cycle_intervals"]["source-alpha"]["interval_half_open"], [2, 3])

        self.assertTrue(any("first differ at generation 2" in blocker for blocker in report.blockers))

    def test_transient_divergence_that_reconverges_passes_by_default_but_not_strict(self):
        shared_start_a = state("same-start", 0, "a", "t0")
        shared_start_b = state("same-start", 0, "b", "t0b")
        transient_a = state("transient-a", 1, "a", "t1a")
        transient_b = state("transient-b", 1, "b", "t1b")
        stable_raw = state("common-stable", 2, "common", "t2")

        table = TransformTable(
            [
                ((shared_start_a,), transient_a),
                ((transient_a,), stable_raw),
                ((shared_start_b,), transient_b),
                ((transient_b,), stable_raw),
                ((stable_raw,), stable_raw),
            ]
        )
        graph = BuildGraph((Stage("advance", "pkg", ("pkg",), table),))
        policy = ReleasePolicy(target_artifacts=("pkg",), normalizers={"pkg": public_project})
        seeds = [Seed("a", {"pkg": shared_start_a}), Seed("b", {"pkg": shared_start_b})]

        default_report = verify_bootstrap(seeds, graph, policy)
        self.assertTrue(default_report.passed)
        self.assertEqual(default_report.verdict, "PASS_WITH_TRANSIENT_PUBLIC_DIVERGENCE")
        self.assertEqual(len(default_report.divergences), 1)
        self.assertEqual(default_report.divergences[0].generation, 1)
        self.assertTrue(default_report.divergences[0].eventually_reconverged)
        self.assertFalse(default_report.divergences[0].persistent_separation)
        self.assertEqual(default_report.common_public["pkg"], public_project(stable_raw))

        strict_report = verify_bootstrap(
            seeds,
            graph,
            policy,
            VerifyOptions(strict_roundwise=True),
        )
        self.assertFalse(strict_report.passed)
        self.assertEqual(strict_report.verdict, "FAIL_STRICT_ROUNDWISE_MISMATCH")
        self.assertTrue(strict_report.converged)
        self.assertFalse(strict_report.strict_roundwise_consistent)


if __name__ == "__main__":
    unittest.main()
