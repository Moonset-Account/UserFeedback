"""翻拍取证库（recapture_forensics）。

场景：保全照片旁放置一张已知亮度的阶梯卡。待核对图片可能经历若干次
翻拍，每个候选设备提供一张有限灰阶映射表，每次映射后立即取整；部分卡
格只留下读数区间（而非确定读数）。

本库只做纯函数式、离线、确定性的防御性一致性判断：

1. 枚举在最大翻拍次数内、满足设备先后限制、且能同时解释全部卡格的
   设备序列，返回所有可行代数（及每一代对应的序列）；
2. 对争议像素，在卡格共同认可的序列上，计算其原始灰阶的所有可能值，
   并对两个候选原色分别给出逐代灰阶轨迹；
3. 区分“证物不符（没有任何可行代数）”与“代数无法确定（多个可行
   代数）”，后者不得误报为不符。

全部输入均为合成的整数灰阶数据，不接触任何真实账户、设备或外部系统。
"""

from .model import (
    Reading,
    Device,
    Cell,
    DeviceOrdering,
    Verdict,
    make_table,
    make_identity_table,
)
from .solver import (
    ForensicsCase,
    CaseResult,
    Explanation,
    PixelReport,
    solve,
    possible_origins,
    explain_pixel,
)

__all__ = [
    "Reading",
    "Device",
    "Cell",
    "DeviceOrdering",
    "Verdict",
    "make_table",
    "make_identity_table",
    "ForensicsCase",
    "CaseResult",
    "Explanation",
    "PixelReport",
    "solve",
    "possible_origins",
    "explain_pixel",
]
