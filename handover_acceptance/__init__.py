"""交接清单验收模块（合成状态表，防御性访问控制）。

仅消费提交给验收的合成状态表，不进行任何联网或真实设备访问。
公开 API 见模块级文档与 README。
"""

from .acceptance import (
    evaluate,
    evaluate_state,
    load_state,
    evaluate_file,
)
from .model import (
    State,
    ValidationError,
)
from .ranges import (
    merge_ranges,
    complement_ranges,
    ranges_equal,
)

__all__ = [
    "evaluate",
    "evaluate_state",
    "load_state",
    "evaluate_file",
    "State",
    "ValidationError",
    "merge_ranges",
    "complement_ranges",
    "ranges_equal",
]
