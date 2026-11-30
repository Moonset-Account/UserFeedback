"""Shared fixtures for the normstats tests."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import normstats  # noqa: E402


class WorkspaceCase(unittest.TestCase):
    """Base case providing a temp dir and a helper to build reports."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmpdir = self._tmp.name

    def log_path(self, name: str = "commit.jsonl") -> str:
        return os.path.join(self.tmpdir, name)

    def normalizer(self, name: str = "commit.jsonl") -> normstats.Normalizer:
        return normstats.Normalizer(self.log_path(name))

    @staticmethod
    def summary(valid, padding: int = 0, **groups):
        return normstats.channel_summary(valid, padding=padding, **groups)

    @staticmethod
    def attempt(step, slot, attempt_no, **channels):
        return normstats.Attempt(step, slot, attempt_no, dict(channels))

    def assertClose(self, actual, expected, places: int = 9, msg: str = "") -> None:
        if expected is None or actual is None:
            self.assertEqual(actual, expected, msg)
            return
        self.assertAlmostEqual(actual, expected, places=places,
                               msg=msg or f"{actual!r} != {expected!r}")

    def assertStatsClose(self, step_stats, channel, mean, popvar,
                         count=None, msg: str = "") -> None:
        stats = step_stats[channel]
        if count is not None:
            self.assertEqual(stats.count, count, msg)
        if mean is None:
            self.assertIsNone(stats.mean, msg)
            self.assertIsNone(stats.population_variance, msg)
            return
        self.assertClose(stats.mean, mean, msg=msg)
        self.assertClose(stats.population_variance, popvar, msg=msg)
