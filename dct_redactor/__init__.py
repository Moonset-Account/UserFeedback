"""档案室灰度照片打码发布器。

公开 API 见 ``dct_redactor.publisher`` 与 ``dct_redactor.package``。
"""

from .geometry import CropRect, MaskRect, ReleaseRequest
from .package import Package, BlockEntry, parse_package, render_public
from .publisher import publish, build_package, pixels_to_coeffs

__all__ = [
    "CropRect",
    "MaskRect",
    "ReleaseRequest",
    "Package",
    "BlockEntry",
    "parse_package",
    "render_public",
    "publish",
    "build_package",
    "pixels_to_coeffs",
]
