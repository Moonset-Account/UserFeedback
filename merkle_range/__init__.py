"""有序 Merkle 树范围查询的出证与复核工具包。

公开 API 分组：

* 数据模型：:class:`Row`、:class:`CompositeKey`、:class:`KeyRange`
* 封存根：:class:`RootRegistry`、:class:`RootSeal`、:data:`EMPTY_ROOT`
* 出证方：:class:`ArchiveLibrary`
* 复核方：:class:`Verifier`、:class:`VerifiedPage`
* 凭据与线格式：:class:`ContinuationToken`、:class:`Page`、:class:`Slice`
* 异常：:class:`MerkleRangeError`、:class:`VerificationError`、
  :class:`TokenError`、:class:`UnknownVersionError`
"""

from .errors import (
    MerkleRangeError,
    TokenError,
    UnknownVersionError,
    VerificationError,
)
from .keys import CompositeKey, KeyRange
from .library import ArchiveLibrary
from .token import ContinuationToken
from .tree import EMPTY_ROOT, RootRegistry, RootSeal, Row, build_tree, root_digest
from .verifier import VerifiedPage, Verifier
from .wire import Page, Slice

__all__ = [
    "ArchiveLibrary",
    "CompositeKey",
    "ContinuationToken",
    "EMPTY_ROOT",
    "KeyRange",
    "MerkleRangeError",
    "Page",
    "RootRegistry",
    "RootSeal",
    "Row",
    "Slice",
    "TokenError",
    "UnknownVersionError",
    "VerificationError",
    "VerifiedPage",
    "Verifier",
    "build_tree",
    "root_digest",
]
