"""签认比对库 (signature_verify)。

公开 API 见各子模块文档，主要入口：

* :func:`signature_verify.reassembly.reassemble` -- 按会话及序号还原采样包，
  按抬笔标记切笔；重号异文或缺包只报告"采样不完整"。
* :func:`signature_verify.alignment.align_stroke` -- 单笔对齐：首末点分别
  对应，沿任一点列不得倒退或跳过点、允许相邻样点重复；按各点对最大平方
  距离取最小可能值（瓶颈），平局再按平方距离和择优。
* :func:`signature_verify.verify.verify_signature` -- 整次签认：旋转和平移
  集合全签名共选一次，在"必须先写"笔划对约束下求笔划双射对应，按瓶颈、
  距离和、模板笔序择优，返回对应关系与是否低于登记阈值，并逐笔说明超限。
"""

from .alignment import AlignmentResult, align_cost_matrix, align_stroke
from .geometry import Point, Transform, squared_distance
from .matching import find_best_correspondence
from .reassembly import Packet, Reassembly, reassemble
from .verify import (
    StrokeMatch,
    VerificationResult,
    verify_signature,
)

__all__ = [
    "Point",
    "Transform",
    "squared_distance",
    "Packet",
    "Reassembly",
    "reassemble",
    "AlignmentResult",
    "align_stroke",
    "align_cost_matrix",
    "find_best_correspondence",
    "StrokeMatch",
    "VerificationResult",
    "verify_signature",
]
