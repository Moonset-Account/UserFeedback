"""测试共享夹具：全部基于本地合成数据与测试密钥。"""

import os
import sys
import unittest

# 兼容 `python3 -I -m unittest discover -s tests`：隔离模式不会把
# 工作区根目录加入 sys.path，这里显式补上 securecast 包所在目录。
_WORKSPACE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _WORKSPACE_ROOT not in sys.path:
    sys.path.insert(0, _WORKSPACE_ROOT)

from securecast import (
    FRAME_TYPE_DATA,
    FRAME_TYPE_XOR,
    Frame,
    Manifest,
    Receiver,
    build_sample_session,
    compute_frame_tag,
    flip_frame_tag,
)
from securecast.samples import derive_test_keys, make_data_frame


class SecurecastTestCase(unittest.TestCase):
    """带默认 6 块合成会话的测试基类。"""

    def setUp(self) -> None:
        self.session = build_sample_session()
        self.receiver = Receiver(
            self.session.manifest,
            self.session.frame_key,
            self.session.block_key,
        )

    def ingest_all(self):
        for frame in self.session.frames:
            self.receiver.ingest_frame(frame)

    def frame_by_seq(self, seq: int) -> Frame:
        return next(f for f in self.session.frames if f.seq == seq)

    def make_alt_version(self, frame: Frame) -> Frame:
        """用同一序号重新签一版内容不同、但标签合法的帧。"""

        alt_payload = bytes(b ^ 0x5A for b in frame.payload)
        tag = compute_frame_tag(
            self.session.frame_key,
            frame.frame_type,
            frame.seq,
            frame.indices,
            alt_payload,
        )
        return Frame(
            frame.frame_type,
            frame.seq,
            frame.indices,
            alt_payload,
            tag,
            frame.line,
        )

    def make_alt_data_frame(self, seq: int, index: int, payload: bytes) -> Frame:
        return make_data_frame(
            self.session.frame_key, seq, index, payload, line=0
        )
