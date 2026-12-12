"""项目实现的兼容入口。

核心实现位于 :mod:`stream_transcriber`；本模块仅做重新导出，方便以
``import solution`` / ``from solution import StreamingTranscriber`` 等
常见命名方式调用。
"""

from stream_transcriber import (  # noqa: F401
    Event,
    IncompleteStreamError,
    StreamParseError,
    StreamingTranscriber,
    StreamParser,
    Transcriber,
    TranscriptionResult,
    iter_events,
    parse_stream,
    transcribe,
    transcribe_bundle,
    transcribe_bytes,
    transcribe_chunks,
    main,
)

__all__ = [
    "Event",
    "IncompleteStreamError",
    "StreamParseError",
    "StreamingTranscriber",
    "StreamParser",
    "Transcriber",
    "TranscriptionResult",
    "iter_events",
    "parse_stream",
    "transcribe",
    "transcribe_bundle",
    "transcribe_bytes",
    "transcribe_chunks",
    "main",
]
