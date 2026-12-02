"""Byte-level receiver library for the sample line adapter.

The sample line adapter packs fixed-length containers into continuous
synchronous frames.  See :mod:`line_adapter.format` for the wire
layout, :class:`line_adapter.receiver.LineReceiver` for the receiving
side and :class:`line_adapter.encoder.LineEncoder` for a sample
transmitter used to build synthetic traffic.
"""

from .format import (
    CODE_NEGATIVE,
    CODE_NONE,
    CODE_POSITIVE,
    FrameFormat,
    action_to_code,
    code_to_action,
)
from .receiver import (
    REQUIRED_CONSISTENT_FRAMES,
    BytePos,
    Container,
    Gap,
    LineReceiver,
)
from .encoder import LineEncoder

__all__ = [
    "CODE_NEGATIVE",
    "CODE_NONE",
    "CODE_POSITIVE",
    "REQUIRED_CONSISTENT_FRAMES",
    "BytePos",
    "Container",
    "FrameFormat",
    "Gap",
    "LineEncoder",
    "LineReceiver",
    "action_to_code",
    "code_to_action",
]
