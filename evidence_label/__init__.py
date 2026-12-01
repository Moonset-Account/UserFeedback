"""证物纸标复核库。

纸标上只剩一串黑白游程（runs，长度序列，颜色固定为黑/白交替且首元素为黑）。
本库在给定的码字->条空宽度映射、宽度允许误差、起止标、校验同余式以及最多允许
丢失的分隔数下，对游程进行正向/倒向扫描复核，输出全部不同的合法证物编号、
扫描方向与缺口（丢失分隔符）位置。

设计要点见 README 与 :mod:`evidence_label.decoder`。
"""

from .model import (
    EvidenceMatch,
    LabelSpec,
    ModularChecksum,
    build_runs,
)
from .decoder import LabelDecoder, verify_label

__all__ = [
    "EvidenceMatch",
    "LabelSpec",
    "ModularChecksum",
    "LabelDecoder",
    "build_runs",
    "verify_label",
]
