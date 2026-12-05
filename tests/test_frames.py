"""帧编解码与快照序列化的往返测试。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from longrpc import (  # noqa: E402
    AckFrame,
    DataFrame,
    FrameError,
    GrantFrame,
    PauseFrame,
    ResumeFrame,
    SealFrame,
    frame_from_dict,
    frame_to_dict,
)

FRAMES = [
    DataFrame(gen=0, offset=128, data=b"\x00\x01\xfe\xff"),
    AckFrame(gen=2, ack=64),
    GrantFrame(gen=2, granted=256),
    PauseFrame(gen=2, nonce=7, seal=100),
    SealFrame(gen=2, nonce=7, seal=96),
    ResumeFrame(gen=3, nonce=7, granted=120, window=24),
]


class FrameCodecTest(unittest.TestCase):
    def test_round_trip_all_kinds(self):
        for frame in FRAMES:
            with self.subTest(kind=frame.kind):
                encoded = frame_to_dict(frame)
                decoded = frame_from_dict(encoded)
                self.assertEqual(decoded, frame)
                # JSON 可序列化（dict 内只含基本类型）
                import json

                again = frame_from_dict(json.loads(json.dumps(encoded)))
                self.assertEqual(again, frame)

    def test_unknown_and_malformed_frames(self):
        with self.assertRaises(FrameError):
            frame_from_dict({"kind": "NOPE"})
        with self.assertRaises(FrameError):
            frame_from_dict({"kind": "DATA", "gen": 0})  # 缺字段
        with self.assertRaises(FrameError):
            frame_from_dict("not-a-dict")
        with self.assertRaises(FrameError):
            frame_from_dict(
                {"kind": "DATA", "gen": 0, "offset": 0, "data": "@@@"}
            )  # 非法 base64

    def test_frames_are_frozen(self):
        frame = AckFrame(gen=0, ack=1)
        with self.assertRaises(AttributeError):
            frame.ack = 2  # type: ignore[misc]


if __name__ == "__main__":
    unittest.main()
