"""Tests for the domain model, pattern matching and outcome matrix."""

import unittest

from pipeorch.model import (
    BuildConfig,
    BuildStatus,
    FaultCondition,
    ForbiddenPattern,
    ImageStartTime,
    Instance,
    InstanceValidationError,
    NORMAL_ID,
    condition_matches,
    pattern_matches,
)
from pipeorch.matrix import build_outcome_matrix, equivalence_classes, observability_report
from pipeorch.synthetic import demo_instance, indistinguishable_instance


class TestPatternMatching(unittest.TestCase):
    def test_pattern_is_conjunction(self):
        pat = {"os": "linux", "cc": "gcc"}
        self.assertTrue(pattern_matches(pat, {"os": "linux", "cc": "gcc", "opt": "on"}))
        self.assertFalse(pattern_matches(pat, {"os": "linux", "cc": "clang"}))
        self.assertFalse(pattern_matches(pat, {"os": "windows", "cc": "gcc"}))
        # Missing switch is not a match.
        self.assertFalse(pattern_matches({"opt": "lto"}, {"os": "linux"}))

    def test_condition_max_three_literals(self):
        with self.assertRaises(ValueError):
            FaultCondition("too_many", {"a": "1", "b": "2", "c": "3", "d": "4"})
        FaultCondition("three_ok", {"a": "1", "b": "2", "c": "3"})
        with self.assertRaises(ValueError):
            FaultCondition("empty", {})

    def test_image_profile_ordering(self):
        ImageStartTime(cold=10, hot=1)
        with self.assertRaises(ValueError):
            ImageStartTime(cold=1, hot=10)
        with self.assertRaises(ValueError):
            ImageStartTime(cold=-1, hot=0)


class TestInstanceValidation(unittest.TestCase):
    def test_missing_image_profile_rejected(self):
        with self.assertRaises(InstanceValidationError):
            Instance(
                configs=[BuildConfig("c0", {"k": "v"}, "mystery-image")],
                conditions=[],
                image_times={},
            )

    def test_duplicate_ids_rejected(self):
        cfg = BuildConfig("c0", {"k": "v"}, "img")
        with self.assertRaises(InstanceValidationError):
            Instance(
                configs=[cfg, BuildConfig("c0", {"k": "w"}, "img")],
                conditions=[],
                image_times={"img": ImageStartTime(10, 1)},
            )

    def test_allowed_config_matching_forbidden_is_contradiction(self):
        with self.assertRaises(InstanceValidationError):
            Instance(
                configs=[BuildConfig("c0", {"os": "linux", "cc": "gcc"}, "img")],
                conditions=[],
                image_times={"img": ImageStartTime(10, 1)},
                forbidden=[ForbiddenPattern({"os": "linux", "cc": "gcc"})],
            )

    def test_envelope_bounds_enforced(self):
        times = {"img": ImageStartTime(10, 1)}
        seven = [BuildConfig(f"c{i}", {"k": str(i)}, "img") for i in range(7)]
        with self.assertRaises(InstanceValidationError):
            Instance(configs=seven, conditions=[], image_times=times)
        # Override is allowed for exploratory use.
        inst = Instance(configs=seven, conditions=[], image_times=times, strict_bounds=False)
        self.assertEqual(len(inst.configs), 7)

        four_conds = [FaultCondition(f"f{i}", {"k": str(i)}) for i in range(4)]
        five_conds = four_conds + [FaultCondition("f5", {"k": "5"})]
        with self.assertRaises(InstanceValidationError):
            Instance(
                configs=[BuildConfig("c0", {"k": "0"}, "img")],
                conditions=five_conds,
                image_times=times,
            )
        with self.assertRaises(InstanceValidationError):
            Instance(
                configs=[BuildConfig("c0", {"k": "0"}, "img")],
                conditions=four_conds,
                image_times=times,
                max_rounds=4,
            )
        with self.assertRaises(InstanceValidationError):
            Instance(
                configs=[BuildConfig("c0", {"k": "0"}, "img")],
                conditions=four_conds,
                image_times=times,
                slots=3,
            )

    def test_normal_id_reserved(self):
        with self.assertRaises(InstanceValidationError):
            Instance(
                configs=[BuildConfig("c0", {"k": "v"}, "img")],
                conditions=[FaultCondition(NORMAL_ID, {"k": "v"})],
                image_times={"img": ImageStartTime(10, 1)},
            )


class TestOutcomeMatrix(unittest.TestCase):
    def test_demo_matrix_matches_hand_computed_vectors(self):
        inst = demo_instance()
        m = build_outcome_matrix(inst)
        self.assertEqual(m.scenario_ids, ("normal", "f_gcc_on", "f_win", "f_clang_off", "f_linux_clang"))
        expected = {
            "normal": (False, False, False, False, False, False),
            "f_gcc_on": (True, False, False, True, False, False),
            "f_win": (False, False, False, True, True, False),
            "f_clang_off": (False, False, False, False, True, True),
            "f_linux_clang": (False, False, True, False, False, True),
        }
        for sid, vec in expected.items():
            self.assertEqual(m.vector(sid), vec, msg=sid)
        # Observation mapping.
        self.assertIs(m.observation("f_gcc_on", "c0"), BuildStatus.FAILURE)
        self.assertIs(m.observation("normal", "c3"), BuildStatus.SUCCESS)
        # At most one condition active: rows are alternative scenarios.
        self.assertTrue(condition_matches(inst.conditions[0], inst.configs[0]))

    def test_equivalence_classes_demo_all_singleton(self):
        inst = demo_instance()
        classes = equivalence_classes(build_outcome_matrix(inst))
        self.assertEqual(len(classes), 5)
        self.assertTrue(all(c.is_singleton for c in classes))

    def test_forbidden_only_condition_is_equivalent_to_normal(self):
        inst = indistinguishable_instance()
        m = build_outcome_matrix(inst)
        classes = equivalence_classes(m)
        groups = [c.scenario_ids for c in classes]
        self.assertIn(("normal", "f_lto"), groups)
        # f_lto has no matching allowed config.
        rep = {r.condition_id: r for r in observability_report(inst, m, classes)}
        self.assertEqual(rep["f_lto"].matched_config_ids, ())
        self.assertIn("fb-linux-gcc-lto", rep["f_lto"].blocked_by_forbidden)
        self.assertEqual(rep["f_lto"].indistinguishable_from, ("normal",))
        # The other two conditions remain observable.
        self.assertEqual(set(rep["f_gcc"].matched_config_ids), {"a", "c"})
        self.assertEqual(rep["f_linux_clang"].matched_config_ids, ("b",))

    def test_forbidden_patterns_do_not_match_allowed_configs(self):
        inst = demo_instance()
        for cfg in inst.configs:
            for fb in inst.forbidden:
                self.assertFalse(
                    pattern_matches(fb.pattern, cfg.values),
                    msg=f"{cfg.id} unexpectedly matches {fb.name}",
                )


if __name__ == "__main__":
    unittest.main()
