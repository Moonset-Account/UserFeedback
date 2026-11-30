"""文书边界模块：脱敏文书的外发披露、外部批注与回并定位。

公开 API 见 README。子模块划分：

* ``models``   -- 段落图、公开片段、可引用范围、披露、批注等不可变值对象
* ``changes``  -- 四类变更记录与纯函数式批注锚点重定位引擎
* ``service``  -- 有状态的边界门面 :class:`BoundaryService`
* ``errors``   -- 模块内全部异常类型
"""

from .errors import (
    AccessDeniedError,
    BoundaryError,
    UnknownAnchorError,
    ValidationError,
)
from .changes import (
    ChangeLog,
    ChangeRecord,
    FailureCode,
    MergeRecord,
    ReplaceRecord,
    SplitRecord,
    SuspensionRecord,
    AnchorFailure,
    UpgradeRecord,
    relocate_anchor,
)
from .models import (
    AnchorCodec,
    AnnotationBatch,
    AnnotationItem,
    AnnotationStatus,
    CitableScope,
    Classification,
    Disclosure,
    ExternalAck,
    ExternalAnchorView,
    ExternalDisclosureView,
    FragmentPart,
    MergedAnnotation,
    ParagraphGraph,
    ParagraphNode,
    PublicFragment,
    Span,
    SubmissionOutcome,
    build_fragment,
)
from .service import BoundaryService

__all__ = [
    "AccessDeniedError",
    "AnchorCodec",
    "AnchorFailure",
    "AnnotationBatch",
    "AnnotationItem",
    "AnnotationStatus",
    "BoundaryError",
    "BoundaryService",
    "ChangeLog",
    "ChangeRecord",
    "CitableScope",
    "Classification",
    "Disclosure",
    "ExternalAck",
    "ExternalAnchorView",
    "ExternalDisclosureView",
    "FailureCode",
    "FragmentPart",
    "MergeRecord",
    "MergedAnnotation",
    "ParagraphGraph",
    "ParagraphNode",
    "PublicFragment",
    "ReplaceRecord",
    "Span",
    "SplitRecord",
    "SubmissionOutcome",
    "SuspensionRecord",
    "UnknownAnchorError",
    "UpgradeRecord",
    "build_fragment",
    "relocate_anchor",
]
