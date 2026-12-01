"""JSON 输入输出往返测试。"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fragment_match import dump_pieces, load_pieces
from fragment_match.synthetic import two_piece_missing_teeth


class JsonIoTests(unittest.TestCase):

    def test_dump_and_load_roundtrip(self):
        pieces = list(two_piece_missing_teeth())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pieces.json"
            dump_pieces(pieces, path)
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn("pieces", payload)
            loaded = load_pieces(path)
        self.assertEqual(loaded, tuple(pieces))

    def test_load_accepts_bare_array(self):
        pieces = list(two_piece_missing_teeth())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bare.json"
            path.write_text(
                json.dumps([p.to_dict() for p in pieces]),
                encoding="utf-8",
            )
            self.assertEqual(load_pieces(path), tuple(pieces))


if __name__ == "__main__":
    unittest.main()
