"""Tests for record loading, JSON parsing and validation errors."""

import json
import unittest

from screen_replay import ReplayError, load_records
from screen_replay.engine import replay

from tests._helpers import base_snapshot, ev, rect


def raw_recording(snapshot=None, events=None):
    return {
        "snapshot": snapshot
        or base_snapshot(
            documents=[
                {
                    "document_id": "d1",
                    "url": "https://example.test/a",
                    "tab_id": "t1",
                    "lifecycle": "active",
                }
            ]
        ),
        "events": events or [],
    }


class TestLoader(unittest.TestCase):
    def test_loads_mapping_and_json_text(self):
        raw = raw_recording()
        from_mapping = load_records(raw)
        from_text = load_records(json.dumps(raw))
        from_bytes = load_records(json.dumps(raw).encode("utf-8"))
        self.assertEqual(len(from_mapping.events), 0)
        self.assertEqual(len(from_text.events), 0)
        self.assertEqual(len(from_bytes.events), 0)

    def test_end_to_end_replay_from_json(self):
        raw = raw_recording(
            events=[
                ev("window_moved", 10, window_id="w1",
                   rect=rect(0, 0, 40, 60)),
            ]
        )
        result = replay(load_records(json.dumps(raw)))
        segment = result.documents["d1"].visible_segments[0]
        self.assertEqual([a.area_px for a in segment.area_intervals], [10000, 2400])

    def test_to_dict_is_json_serializable(self):
        raw = raw_recording(
            events=[ev("recording_gap", 10, end=15, reason="test")]
        )
        result = replay(load_records(raw))
        encoded = json.dumps(result.to_dict())
        decoded = json.loads(encoded)
        self.assertIn("documents", decoded)
        self.assertEqual(decoded["gaps"][0]["start"], 10)

    def test_missing_snapshot_field(self):
        raw = raw_recording()
        del raw["snapshot"]["monitors"]
        with self.assertRaises(ReplayError):
            load_records(raw)

    def test_empty_monitor_list_rejected(self):
        snapshot = base_snapshot()
        snapshot["monitors"] = []
        with self.assertRaises(ReplayError):
            load_records({"snapshot": snapshot, "events": []})

    def test_unknown_event_type_rejected(self):
        raw = raw_recording(events=[{"type": "nope", "time": 1}])
        with self.assertRaises(ReplayError):
            load_records(raw)

    def test_event_missing_payload_field(self):
        raw = raw_recording(events=[{"type": "tab_attached", "time": 1}])
        with self.assertRaises(ReplayError):
            load_records(raw)

    def test_invalid_lifecycle_rejected(self):
        snapshot = base_snapshot(
            documents=[
                {"document_id": "d1", "url": "u", "tab_id": "t1",
                 "lifecycle": "zombie"}
            ]
        )
        with self.assertRaises(ReplayError):
            load_records({"snapshot": snapshot, "events": []})

    def test_bad_json_text_rejected(self):
        with self.assertRaises(ReplayError):
            load_records("{not json")

    def test_snapshot_tab_referencing_missing_window_rejected(self):
        snapshot = base_snapshot(
            tabs=[{"tab_id": "t1", "window_id": "ghost", "selected": True}]
        )
        with self.assertRaises(ReplayError):
            replay(load_records({"snapshot": snapshot, "events": []}))

    def test_unknown_document_event_rejected_at_replay(self):
        raw = raw_recording(
            events=[ev("document_activated", 5, document_id="ghost")]
        )
        with self.assertRaises(ReplayError):
            replay(load_records(raw))

    def test_negative_gap_rejected(self):
        raw = raw_recording(events=[ev("recording_gap", 10, end=5)])
        with self.assertRaises(ReplayError):
            load_records(raw)


if __name__ == "__main__":
    unittest.main()
