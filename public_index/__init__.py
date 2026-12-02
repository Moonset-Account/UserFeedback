"""按公开受众重建检索索引的模块。

文档由词元、可复用的引用片段和保密段组成。本模块先把文档展开为
只含可见词元与“不可穿过分隔符”的公开视图，再完全基于公开视图
重建词典、位置表和文档长度，保证保密段的长度与用词不会泄漏到
外发包中。
"""

from .index import Match, PublicIndex, build_public_index
from .model import (
    CyclicReferenceError,
    Document,
    Fragment,
    Hidden,
    InvalidDocumentError,
    Ref,
    UnknownFragmentError,
)
from .view import Position, PublicView, expand_public_view

__all__ = [
    "CyclicReferenceError",
    "Document",
    "Fragment",
    "Hidden",
    "InvalidDocumentError",
    "Match",
    "Position",
    "PublicIndex",
    "PublicView",
    "Ref",
    "UnknownFragmentError",
    "build_public_index",
    "expand_public_view",
]
