import _bootstrap  # noqa: F401  # 导入即修正 sys.path
import json
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from printer_match.loader import load_package
from printer_match.matcher import match_evidence


PACKAGE_CUMULATIVE = {
    "step_range": {"min": 0.08, "max": 0.12},
    "receipt": {
        "markers": [
            {"marker_id": "M0", "required": True},
            {"marker_id": "M1", "required": True},
            {"marker_id": "M2", "required": False},
        ],
        "constraints": [
            {"left": 0, "right": 1, "distance": 30.0},
            {"left": 1, "right": 2, "distance": 40.0},
        ],
    },
    "sessions": [
        {
            "session_id": "printer-A",
            "events": [
                {"line": 1, "steps": 100},
                {"line": 2, "steps": 200},
                {"line": 3, "steps": 300},
                {"line": 4, "steps": 400},
                {"line": 5, "steps": 500},
            ],
        },
        {
            "session_id": "printer-B",
            "events": [
                {"line": 1, "steps": 100},
                {"line": 2, "steps": 500},
                {"line": 3, "steps": 1100},
            ],
        },
    ],
}

PACKAGE_DELTA = {
    "step_range": {"min": 0.08, "max": 0.12},
    "receipt": {
        "markers": [{"marker_id": "M0"}, {"marker_id": "M1"}],
        "constraints": [{"left": 0, "right": 1, "distance": 15.0}],
    },
    "sessions": [
        {
            "session_id": "backfeed",
            "events": [
                {"line": 1, "step_delta": 100},
                {"line": 2, "step_delta": 300},   # 累计 400
                {"line": 3, "step_delta": -150},  # 回退到累计 250
                {"line": 4, "step_delta": 350},   # 累计 600
            ],
        }
    ],
}


class LoaderTest(unittest.TestCase):
    def _write(self, payload: dict) -> Path:
        temp_dir = tempfile.mkdtemp()
        path = Path(temp_dir) / "package.json"
        path.write_text(
            json.dumps(payload), encoding="utf-8"
        )
        return path

    def test_load_cumulative_package_and_match(self):
        evidence, sessions = load_package(
            self._write(PACKAGE_CUMULATIVE)
        )
        self.assertEqual(
            [m.marker_id for m in evidence.markers], ["M0", "M1", "M2"]
        )
        self.assertEqual(evidence.required_indices, (0, 1))
        self.assertEqual(
            sessions[0].line_to_steps,
            {1: 100, 2: 200, 3: 300, 4: 400, 5: 500},
        )
        result = match_evidence(evidence, sessions)
        # 真相：M0=行2(200), M1=行5(500)，300 步 * 0.1 = 30。
        matched_ids = {match.session_id for match in result.sessions}
        self.assertEqual(matched_ids, {"printer-A"})
        signatures = {
            tuple((a.marker_id, a.line) for a in match.assignments)
            for match in result.sessions
        }
        self.assertIn((("M0", 2), ("M1", 5)), signatures)
        truth = next(
            match
            for match in result.sessions
            if tuple(a.line for a in match.assignments) == (2, 5)
        )
        self.assertEqual(truth.step_per_move, Fraction(1, 10))

    def test_step_delta_is_integrated_including_negative_backfeed(self):
        evidence, sessions = load_package(self._write(PACKAGE_DELTA))
        session = sessions[0]
        self.assertEqual(
            session.line_to_steps, {1: 100, 2: 400, 3: 250, 4: 600}
        )
        self.assertTrue(session.has_backfeed())
        result = match_evidence(evidence, sessions)
        # 物理位置 250 -> 400 对应行 3 -> 行 2：行3 打印时已回退到更靠上
        # 的纸面，因此纸面自上而下的标记拿到的行号不单调，uses_backfeed
        # 为真；150 步 * 0.1 = 15。
        backfeed_matches = [
            match for match in result.sessions if match.uses_backfeed
        ]
        self.assertTrue(backfeed_matches)
        target = next(
            match
            for match in backfeed_matches
            if [a.line for a in match.assignments] == [3, 2]
        )
        self.assertEqual(
            [(a.marker_id, a.line, a.steps) for a in target.assignments],
            [("M0", 3, 250), ("M1", 2, 400)],
        )
        # 同时确认存在行号单调的普通解（如行1 -> 行3），两类解释都保留。
        monotone = [
            match
            for match in result.sessions
            if not match.uses_backfeed
        ]
        self.assertTrue(monotone)
        self.assertIn(
            [1, 3],
            [[a.line for a in match.assignments] for match in monotone],
        )

    def test_mixed_step_forms_are_rejected(self):
        payload = {
            "step_range": {"min": 0.08, "max": 0.12},
            "receipt": {
                "markers": [{"marker_id": "M0"}, {"marker_id": "M1"}],
                "constraints": [
                    {"left": 0, "right": 1, "distance": 10.0}
                ],
            },
            "sessions": [
                {
                    "session_id": "bad",
                    "events": [
                        {"line": 1, "steps": 100},
                        {"line": 2, "step_delta": 50},
                    ],
                }
            ],
        }
        with self.assertRaises(ValueError):
            load_package(self._write(payload))

    def test_result_dict_is_json_serializable_and_round_trips(self):
        evidence, sessions = load_package(
            self._write(PACKAGE_CUMULATIVE)
        )
        result = match_evidence(evidence, sessions)
        encoded = json.dumps(result.to_dict())  # 不应抛 TypeError
        decoded = json.loads(encoded)
        truth = next(
            match
            for match in decoded["matched_sessions"]
            if [a["line"] for a in match["assignments"]] == [2, 5]
        )
        self.assertEqual(
            truth["step_per_move"]["numerator"], 1
        )
        self.assertEqual(
            truth["step_per_move"]["denominator"], 10
        )
        # 行2 累计 200 步 * 0.1 = 纸面位置 20；行5 为 50。
        positions = [a["paper_position"] for a in truth["assignments"]]
        self.assertEqual(positions, [20.0, 50.0])


if __name__ == "__main__":
    unittest.main()
