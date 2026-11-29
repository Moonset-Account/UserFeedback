"""Warning surface: inactive mounts, stray occluders, ineffective propagation."""

from __future__ import annotations

import unittest

from tests import helpers
import mountscope as ms


class WarningTests(unittest.TestCase):
    def test_inactive_mount_is_warned(self):
        s = helpers.scenario(
            targets=["/work/a", "/work/a/sub"],
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a/sub"]},
                {"source": "/srv/sample", "targets": ["/work/a"]},
            ],
        )
        report = ms.analyse(s)
        self.assertTrue(any("covered" in w for w in report.warnings))

    def test_superseded_mount_is_warned(self):
        s = helpers.scenario(
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a"]},
                {"source": "/srv/sample", "targets": ["/work/a"]},
            ],
        )
        report = ms.analyse(s)
        self.assertTrue(any("superseded" in w for w in report.warnings))

    def test_ineffective_propagation_is_warned(self):
        # Rule 1 propagates /work/a/sub, but rule 2 remounts /work/a *later* and
        # does not propagate.  Rule 2 is the nearest root, so rule 1's
        # propagation is a no-op.
        s = helpers.scenario(
            targets=["/work/a", "/work/a/sub"],
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a/sub"],
                 "priority": 0},
                {"source": "/srv/sample", "targets": ["/work/a"],
                 "priority": 1, "propagates": ["/work/a/sub"]},
                {"source": "/srv/other", "targets": ["/work/a"],
                 "priority": 2},
            ],
            hosts=helpers.tree(helpers.SAMPLE) + helpers.tree(helpers.OTHER),
        )
        report = ms.analyse(s)
        self.assertTrue(
            any("no effect" in warning for warning in report.warnings),
            report.warnings,
        )

    def test_effective_propagation_is_not_warned(self):
        s = helpers.scenario(
            targets=["/work/a", "/work/a/sub"],
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a/sub"],
                 "priority": 0},
                {"source": "/srv/other", "targets": ["/work/a"],
                 "priority": 1, "propagates": ["/work/a/sub"]},
            ],
            hosts=helpers.tree(helpers.SAMPLE) + helpers.tree(helpers.OTHER),
        )
        report = ms.analyse(s)
        self.assertFalse(
            any("no effect" in warning for warning in report.warnings),
            report.warnings,
        )

    def test_clean_scenario_has_no_warnings(self):
        self.assertEqual(ms.analyse(helpers.scenario()).warnings, ())


if __name__ == "__main__":
    unittest.main()
