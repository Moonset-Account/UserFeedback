"""Acceptance verification and report rendering."""

from __future__ import annotations

import json
import unittest

from _helpers import (
    CacheEntry,
    Redact,
    Scenario,
    Session,
    Window,
    public_thumb,
    redacted_thumb,
)
from thumbaudit import (
    hidden_reasons,
    render_report,
    replay,
    result_to_json,
    verify,
)


def _leaky_scenario() -> Scenario:
    return Scenario(
        name="leaky",
        thumbnails=[
            public_thumb("t_a", "/home/alice/taxes.png"),
            redacted_thumb("t_a_blur", "/home/alice/taxes.png", "t_a"),
        ],
        sessions=[Session("s_alice", "alice", 0, 5), Session("s_bob", "bob", 5, 15)],
        windows=[Window("w_alice", "s_alice", 1, 6, "t_a")],
        caches=[CacheEntry("switcher", "e1", 2, window_id="w_alice")],
        grants=[],
        events=[],
    )


def _clean_scenario() -> Scenario:
    return Scenario(
        name="clean",
        thumbnails=[
            public_thumb("t_a", "/home/alice/taxes.png"),
            redacted_thumb("t_a_blur", "/home/alice/taxes.png", "t_a"),
        ],
        sessions=[Session("s_alice", "alice", 0, 5), Session("s_bob", "bob", 5, 15)],
        windows=[Window("w_alice", "s_alice", 1, 6, "t_a")],
        caches=[CacheEntry("switcher", "e1", 2, window_id="w_alice")],
        grants=[],
        events=[Redact(5, "t_a", "t_a_blur")],
    )


class VerifyTests(unittest.TestCase):
    def test_leak_is_reported_as_failure(self):
        outcome = verify(_leaky_scenario())
        self.assertFalse(outcome.ok)
        codes = [f.code for f in outcome.failures]
        self.assertEqual(codes, ["cross_session_leak"])
        with self.assertRaises(AssertionError):
            outcome.raise_for_failures()

    def test_clean_scenario_passes(self):
        outcome = verify(_clean_scenario())
        self.assertTrue(outcome.ok)
        outcome.raise_for_failures()  # no-op

    def test_required_visible_and_hidden(self):
        outcome = verify(
            _clean_scenario(),
            required_visible=[
                ("switcher", "e1", 2, "t_a"),
                # After the redaction at tick 5 the entry shows the replacement.
                ("switcher", "e1", 5, "t_a_blur"),
            ],
            required_hidden=[("switcher", "e1", 15)],
        )
        self.assertTrue(outcome.ok, [str(f) for f in outcome.failures])

    def test_wrong_thumbnail_expected(self):
        outcome = verify(
            _clean_scenario(),
            required_visible=[("switcher", "e1", 2, "t_a_blur")],
        )
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.failures[0].code, "wrong_thumbnail")

    def test_expected_hidden_but_visible_fails(self):
        outcome = verify(
            _clean_scenario(),
            required_hidden=[("switcher", "e1", 3)],
        )
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.failures[0].code, "expected_hidden")

    def test_missing_observation_reported(self):
        outcome = verify(
            _clean_scenario(),
            required_visible=[("switcher", "e1", 99, "t_a")],
        )
        self.assertEqual(outcome.failures[0].code, "missing_observation")

    def test_expect_no_leaks_can_be_disabled(self):
        outcome = verify(_leaky_scenario(), expect_no_leaks=False)
        self.assertTrue(outcome.ok)
        self.assertEqual(len(outcome.result.leaks), 1)


class ReportTests(unittest.TestCase):
    def test_report_has_expected_sections_and_leak(self):
        result = replay(_leaky_scenario())
        text = render_report(result)
        self.assertIn("scenario: leaky", text)
        self.assertIn("== timeline", text)
        self.assertIn("== leaks", text)
        self.assertIn("== per-cache summary", text)
        self.assertIn("switcher/e1", text)
        self.assertIn("first_tick=5", text)

    def test_clean_report_says_none(self):
        text = render_report(replay(_clean_scenario()))
        self.assertIn("  none", text)

    def test_report_ticks_filter(self):
        text = render_report(replay(_leaky_scenario()), ticks=[2, 5])
        self.assertIn("t=2", text)
        self.assertIn("t=5", text)
        self.assertNotIn("t=3 ", text)

    def test_json_roundtrips(self):
        result = replay(_leaky_scenario())
        payload = json.loads(result_to_json(result))
        self.assertEqual(payload["scenario"], "leaky")
        self.assertEqual(len(payload["leaks"]), 1)
        leak = payload["leaks"][0]
        self.assertEqual(leak["cache_id"], "switcher")
        self.assertEqual(leak["first_tick"], 5)
        self.assertEqual(leak["ticks"], [5, 6, 7, 8, 9, 10, 11, 12, 13, 14])
        self.assertTrue(payload["observations"])

    def test_json_carries_thumbnail_dimensions(self):
        payload = json.loads(result_to_json(replay(_leaky_scenario())))
        by_id = {t["thumbnail_id"]: t for t in payload["thumbnails"]}
        self.assertEqual(by_id["t_a"]["width"], 320)
        self.assertEqual(by_id["t_a"]["height"], 180)
        self.assertEqual(by_id["t_a_blur"]["width"], 16)
        self.assertTrue(by_id["t_a_blur"]["redacted"])
        self.assertEqual(by_id["t_a"]["source"], "/home/alice/taxes.png")

    def test_hidden_reason_counts(self):
        result = replay(_leaky_scenario())
        counts = hidden_reasons(result.observations)
        self.assertIn("no_active_session", counts)
        self.assertGreater(counts["no_active_session"], 0)


if __name__ == "__main__":
    unittest.main()
