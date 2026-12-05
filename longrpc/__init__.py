"""长连 RPC 双端会话状态机（纯本地合成实现，无任何网络访问）。

公开 API：
- frames: 帧定义与 JSON 编解码
- session: SenderSession / ReceiverSession / ProtocolError / State
- transport: 本地内存测试链路 Network（持久日志、乱序、重放）
"""

from .frames import (
    Frame,
    DataFrame,
    AckFrame,
    GrantFrame,
    PauseFrame,
    SealFrame,
    ResumeFrame,
    FrameError,
    frame_from_dict,
    frame_to_dict,
)
from .session import ProtocolError, State, SenderSession, ReceiverSession
from .transport import Network

__all__ = [
    "Frame",
    "DataFrame",
    "AckFrame",
    "GrantFrame",
    "PauseFrame",
    "SealFrame",
    "ResumeFrame",
    "FrameError",
    "frame_from_dict",
    "frame_to_dict",
    "ProtocolError",
    "State",
    "SenderSession",
    "ReceiverSession",
    "Network",
]
