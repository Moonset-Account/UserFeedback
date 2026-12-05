"""电网频率录音复核模块。

根据逐秒电网频率观测，在基准站记录中定位录音可能对应的起止秒，
并判断中间是否存在一次剪接。设备存在全段固定但未知的频率偏置，
逐点读数有给定误差，缺测点以 ``None`` 表示。

公开接口见 :class:`AlignmentCandidate` 与 :func:`find_alignments`。
"""

from .frequency_review import AlignmentCandidate, find_alignments

__all__ = ["AlignmentCandidate", "find_alignments"]
