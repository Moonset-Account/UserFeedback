"""Scenario validation and JSON parsing behaviour."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from _helpers import (
    CacheEntry,
    Grant,
    LockScreen,
    Redact,
    Rename,
    Scenario,
    Session,
    Thumbnail,
    ThumbnailArrival,
    UnlockScreen,
    Window,
    public_thumb,
    redacted_thumb,
    restricted_thumb,
)
from thumbaudit import (
    AuditValidationError,
    ScenarioFormatError,
    load_scenario,
    scenario_from_dict,
)


class ValidationTests(unittest.TestCase):
    def test_duplicate_window_ids_rejected(self):
        with self.assertRaises(AuditValidationError):
            Scenario(
                name="dup",
                thumbnails=[public_thumb("t1", "/a.png")],
                sessions=[Session("s1", "alice", 0)],
                windows=[
                    Window("w1", "s1", 1, 5, "t1"),
                    Window("w1", "s1", 6, 9, "t1"),
                ],
                caches=[],
                grants=[],
                events=[],
            )

    def test_unknown_window_reference_rejected(self):
        with self.assertRaises(AuditValidationError):
            Scenario(
                name="bad-cache",
                thumbnails=[public_thumb("t1", "/a.png")],
                sessions=[Session("s1", "alice", 0)],
                windows=[],
                caches=[CacheEntry("switch", "e1", 1, window_id="missing")],
                grants=[],
                events=[],
            )

    def test_cache_entry_requires_exactly_one_binding(self):
        for kwargs in (
            {},
            {"window_id": "w1", "thumbnail_id": "t1"},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(AuditValidationError):
                    Scenario(
                        name="binding",
                        thumbnails=[public_thumb("t1", "/a.png")],
                        sessions=[Session("s1", "alice", 0)],
                        windows=[Window("w1", "s1", 1, 5, "t1")],
                        caches=[CacheEntry("switch", "e1", 1, **kwargs)],
                        grants=[],
                        events=[],
                    )

    def test_explicit_binding_requires_origin_session(self):
        with self.assertRaises(AuditValidationError):
            Scenario(
                name="no-provenance",
                thumbnails=[public_thumb("t1", "/a.png")],
                sessions=[Session("s1", "alice", 0)],
                windows=[],
                caches=[CacheEntry("recent", "e1", 1, thumbnail_id="t1")],
                grants=[],
                events=[],
            )

    def test_overlapping_sessions_rejected(self):
        with self.assertRaises(AuditValidationError):
            Scenario(
                name="overlap",
                thumbnails=[public_thumb("t1", "/a.png")],
                sessions=[
                    Session("s1", "alice", 0, 10),
                    Session("s2", "bob", 5, 15),
                ],
                windows=[],
                caches=[],
                grants=[],
                events=[],
            )

    def test_redacted_replacement_must_be_public_and_match(self):
        with self.assertRaises(AuditValidationError):
            Scenario(
                name="redacted-sensitivity",
                thumbnails=[
                    public_thumb("t1", "/a.png"),
                    Thumbnail("t1r", 8, 8, "/a.png", "restricted", True, "t1"),
                ],
                sessions=[Session("s1", "alice", 0)],
                windows=[],
                caches=[],
                grants=[],
                events=[Redact(2, "t1", "t1r")],
            )

    def test_redact_replacement_must_be_marked_redacted(self):
        with self.assertRaises(AuditValidationError):
            Scenario(
                name="not-redacted",
                thumbnails=[
                    public_thumb("t1", "/a.png"),
                    public_thumb("t2", "/b.png"),
                ],
                sessions=[Session("s1", "alice", 0)],
                windows=[],
                caches=[],
                grants=[],
                events=[Redact(2, "t1", "t2")],
            )

    def test_grant_interval_must_be_positive(self):
        with self.assertRaises(AuditValidationError):
            Scenario(
                name="bad-grant",
                thumbnails=[restricted_thumb("t1", "/a.png")],
                sessions=[Session("s1", "alice", 0)],
                windows=[],
                caches=[],
                grants=[Grant("t1", "s1", 5, 5)],
                events=[],
            )

    def test_unlock_without_lock_rejected(self):
        with self.assertRaises(AuditValidationError):
            Scenario(
                name="bad-lock",
                thumbnails=[public_thumb("t1", "/a.png")],
                sessions=[Session("s1", "alice", 0)],
                windows=[],
                caches=[],
                grants=[],
                events=[UnlockScreen(3)],
            )

    def test_double_lock_rejected(self):
        with self.assertRaises(AuditValidationError):
            Scenario(
                name="double-lock",
                thumbnails=[public_thumb("t1", "/a.png")],
                sessions=[Session("s1", "alice", 0)],
                windows=[],
                caches=[],
                grants=[],
                events=[LockScreen(3), LockScreen(4)],
            )

    def test_arrival_after_close_rejected(self):
        with self.assertRaises(AuditValidationError):
            Scenario(
                name="late-too-late",
                thumbnails=[public_thumb("t1", "/a.png")],
                sessions=[Session("s1", "alice", 0)],
                windows=[Window("w1", "s1", 1, 5)],
                caches=[],
                grants=[],
                events=[ThumbnailArrival(5, "w1", "t1")],
            )

    def test_two_thumbnails_bound_to_one_window_rejected(self):
        with self.assertRaises(AuditValidationError):
            Scenario(
                name="double-bind",
                thumbnails=[public_thumb("t1", "/a.png"), public_thumb("t2", "/b.png")],
                sessions=[Session("s1", "alice", 0)],
                windows=[Window("w1", "s1", 1, 9, "t1")],
                caches=[],
                grants=[],
                events=[ThumbnailArrival(3, "w1", "t2")],
            )

    def test_tick_limit_below_known_endpoint_rejected(self):
        with self.assertRaises(AuditValidationError):
            Scenario(
                name="short-limit",
                thumbnails=[public_thumb("t1", "/a.png")],
                sessions=[Session("s1", "alice", 0, 10)],
                windows=[],
                caches=[],
                grants=[],
                events=[],
                tick_limit=4,
            )

    def test_negative_timestamps_rejected(self):
        with self.assertRaises(AuditValidationError):
            Scenario(
                name="negative",
                thumbnails=[public_thumb("t1", "/a.png")],
                sessions=[Session("s1", "alice", -1)],
                windows=[],
                caches=[],
                grants=[],
                events=[],
            )

    def test_thumbnail_dimensions_must_be_positive(self):
        with self.assertRaises(AuditValidationError):
            Scenario(
                name="zero-width",
                thumbnails=[Thumbnail("t1", 0, 180, "/a.png")],
                sessions=[Session("s1", "alice", 0)],
                windows=[],
                caches=[],
                grants=[],
                events=[],
            )

    def test_cache_added_before_window_opens_rejected(self):
        with self.assertRaises(AuditValidationError):
            Scenario(
                name="early-cache",
                thumbnails=[public_thumb("t1", "/a.png")],
                sessions=[Session("s1", "alice", 0)],
                windows=[Window("w1", "s1", 4, 9, "t1")],
                caches=[CacheEntry("recent", "e1", 2, window_id="w1")],
                grants=[],
                events=[],
            )

    def test_cache_added_after_window_closed_rejected(self):
        with self.assertRaises(AuditValidationError):
            Scenario(
                name="late-cache",
                thumbnails=[public_thumb("t1", "/a.png")],
                sessions=[Session("s1", "alice", 0)],
                windows=[Window("w1", "s1", 1, 5, "t1")],
                caches=[CacheEntry("recent", "e1", 5, window_id="w1")],
                grants=[],
                events=[],
            )

    def test_duplicate_event_rejected(self):
        with self.assertRaises(AuditValidationError):
            Scenario(
                name="dup-event",
                thumbnails=[public_thumb("t1", "/a.png")],
                sessions=[Session("s1", "alice", 0)],
                windows=[],
                caches=[],
                grants=[],
                events=[Rename(2, "t1", "/b.png"), Rename(2, "t1", "/c.png")],
            )


VALID_DICT = {
    "name": "json-roundtrip",
    "tick_limit": 12,
    "thumbnails": [
        {"id": "t1", "width": 320, "height": 180, "source": "/home/alice/a.png"},
        {
            "id": "t1r",
            "width": 16,
            "height": 16,
            "source": "/home/alice/a.png",
            "redacted": True,
            "redacted_from": "t1",
        },
        {
            "id": "t2",
            "width": 640,
            "height": 360,
            "source": "/home/bob/b.png",
            "sensitivity": "restricted",
        },
    ],
    "sessions": [
        {"id": "s1", "principal": "alice", "start": 0, "end": 6},
        {"id": "s2", "principal": "bob", "start": 6, "end": 12},
    ],
    "windows": [
        {"id": "w1", "session_id": "s1", "opened_at": 1, "closed_at": 5, "thumbnail_id": "t1"},
        {"id": "w2", "session_id": "s2", "opened_at": 7, "closed_at": 11, "thumbnail_id": "t2"},
    ],
    "cache_entries": [
        {"cache_id": "switcher", "entry_id": "a", "added_at": 2, "window_id": "w1"},
        {"cache_id": "recent", "entry_id": "b", "added_at": 8, "window_id": "w2",
         "evicted_at": 10},
    ],
    "grants": [
        {"thumbnail_id": "t2", "session_id": "s2", "granted_at": 7, "expires_at": 11}
    ],
    "events": [
        {"type": "redact", "at": 6, "thumbnail_id": "t1", "redacted_id": "t1r"},
        {"type": "rename", "at": 9, "thumbnail_id": "t2", "new_source": "/home/bob/c.png"},
        {"type": "lock_screen", "at": 11},
    ],
}


class JsonParsingTests(unittest.TestCase):
    def test_roundtrip_from_dict(self):
        scenario = scenario_from_dict(VALID_DICT)
        self.assertEqual(scenario.name, "json-roundtrip")
        self.assertEqual(len(scenario.windows), 2)
        self.assertEqual(scenario.window_map["w2"].thumbnail_id, "t2")

    def test_load_scenario_from_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scenario.json"
            path.write_text(json.dumps(VALID_DICT), encoding="utf-8")
            scenario = load_scenario(path)
        self.assertEqual(scenario.tick_limit, 12)

    def test_malformed_json_raises_format_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "broken.json"
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(ScenarioFormatError):
                load_scenario(path)

    def test_missing_file_raises_format_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ScenarioFormatError):
                load_scenario(Path(tmp) / "absent.json")

    def test_unknown_event_type_raises_format_error(self):
        data = json.loads(json.dumps(VALID_DICT))
        data["events"].append({"type": "teleport", "at": 3})
        with self.assertRaises(ScenarioFormatError):
            scenario_from_dict(data)

    def test_missing_field_raises_format_error(self):
        data = json.loads(json.dumps(VALID_DICT))
        del data["sessions"][0]["principal"]
        with self.assertRaises(ScenarioFormatError):
            scenario_from_dict(data)

    def test_inconsistent_scenario_wrapped_as_format_error(self):
        data = json.loads(json.dumps(VALID_DICT))
        data["windows"][0]["session_id"] = "ghost"
        with self.assertRaises(ScenarioFormatError):
            scenario_from_dict(data)

    def test_bool_is_not_accepted_as_int(self):
        data = json.loads(json.dumps(VALID_DICT))
        data["tick_limit"] = True
        with self.assertRaises(ScenarioFormatError):
            scenario_from_dict(data)


if __name__ == "__main__":
    unittest.main()
