"""离线邮件出站 DLP 决策模块的核心数据模型。

本模块只定义“解析后的 MIME 树 + 分级 + 收件方许可 + 客户端行为”的输入
结构，以及决策结果使用的基础类型。所有结构均为纯 Python 数据对象，
不依赖任何第三方库，也不进行任何网络访问。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable, Mapping, Optional, Sequence


# ---------------------------------------------------------------------------
# 内容分级
# ---------------------------------------------------------------------------

class Classification(str, Enum):
    """内容密级。rank 越大越敏感；收件方许可按“最高可接受密级”比较。"""

    PUBLIC = "public"                # 公开
    INTERNAL = "internal"            # 内部
    CONFIDENTIAL = "confidential"    # 机密
    SECRET = "secret"                # 绝密

    @property
    def rank(self) -> int:
        return _RANK[self]

    @property
    def chinese(self) -> str:
        return _CHINESE[self]

    def allows(self, level: "Classification | str") -> bool:
        """本密级（作为收件方上限）是否允许 ``level`` 的内容外发。"""
        return Classification.parse(level).rank <= self.rank

    @classmethod
    def parse(cls, value: "Classification | str") -> "Classification":
        if isinstance(value, Classification):
            return value
        key = str(value).strip().lower()
        if key in _ALIASES:
            return _ALIASES[key]
        raise ValueError(f"未知内容分级: {value!r}")


_RANK: dict[Classification, int] = {
    Classification.PUBLIC: 0,
    Classification.INTERNAL: 1,
    Classification.CONFIDENTIAL: 2,
    Classification.SECRET: 3,
}

_CHINESE: dict[Classification, str] = {
    Classification.PUBLIC: "公开",
    Classification.INTERNAL: "内部",
    Classification.CONFIDENTIAL: "机密",
    Classification.SECRET: "绝密",
}

_ALIASES: dict[str, Classification] = {
    "public": Classification.PUBLIC,
    "l1": Classification.PUBLIC,
    "公开": Classification.PUBLIC,
    "公共": Classification.PUBLIC,
    "internal": Classification.INTERNAL,
    "l2": Classification.INTERNAL,
    "内部": Classification.INTERNAL,
    "confidential": Classification.CONFIDENTIAL,
    "l3": Classification.CONFIDENTIAL,
    "机密": Classification.CONFIDENTIAL,
    "secret": Classification.SECRET,
    "l4": Classification.SECRET,
    "绝密": Classification.SECRET,
    "秘密": Classification.SECRET,
}


def strictest(levels: Iterable[Classification]) -> Optional[Classification]:
    """返回一组密级中最严格（rank 最小的上限视角不适用，这里取最高密级）。

    收件方许可是“上限”，多个收件方并存时有效上限取其中最低的那个
    （即 ``min rank`` 的许可）；本函数用于取最高内容密级等场景。
    """
    items = list(levels)
    if not items:
        return None
    return max(items, key=lambda c: c.rank)


def tightest_ceiling(policies: Sequence["RecipientPolicy"]) -> Optional[Classification]:
    """多个收件方许可并存时，外发结构必须满足最严格的那个上限。"""
    ceilings = [p.max_level for p in policies]
    if not ceilings:
        return None
    return min(ceilings, key=lambda c: c.rank)


# ---------------------------------------------------------------------------
# MIME 树
# ---------------------------------------------------------------------------

def normalize_content_id(raw: Optional[str]) -> Optional[str]:
    """规范化 Content-ID：去掉空白与成对尖括号。"""
    if raw is None:
        return None
    text = str(raw).strip()
    if len(text) >= 2 and text.startswith("<") and text.endswith(">"):
        text = text[1:-1]
    return text.strip() or None


@dataclass(eq=False)
class MimePart:
    """解析后的一个 MIME 部分（叶子正文、multipart 容器或嵌套邮件）。

    ``uid`` 是整棵树内稳定的标识，决策、客户端集合与引用位置都通过 uid
    引用部分；``path`` 是按子节点序号生成的定位串（如 ``0.0.1``），仅用于
    人类可读报告。
    """

    uid: str
    media_type: str = "text/plain"
    headers: dict[str, str] = field(default_factory=dict)
    content: Any = None
    children: list["MimePart"] = field(default_factory=list)
    disposition: Optional[str] = None          # "inline" / "attachment"
    filename: Optional[str] = None
    content_id: Optional[str] = None           # 已去掉尖括号
    content_location: Optional[str] = None
    approved: bool = False                     # 树内已批准的等价正文
    role: Optional[str] = None                 # 例如 "required-body" / "quarantine-notice"
    signed_covered: bool = False               # 显式标注：该节点是签名覆盖组的根
    tags: tuple[str, ...] = ()
    parent: Optional["MimePart"] = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        self.media_type = (self.media_type or "text/plain").lower()
        self.headers = {str(k).lower(): str(v) for k, v in self.headers.items()}
        if self.content_id is None:
            self.content_id = normalize_content_id(self.headers.get("content-id"))
        if self.content_location is None:
            loc = self.headers.get("content-location")
            self.content_location = loc.strip() if loc else None
        if self.disposition is None:
            disp = self.headers.get("content-disposition")
            if disp:
                self.disposition = disp.split(";", 1)[0].strip().lower() or None
        if self.filename is None:
            self.filename = _header_filename(self.headers.get("content-disposition"))

    # -- 结构判断 ---------------------------------------------------------
    @property
    def maintype(self) -> str:
        return self.media_type.split("/", 1)[0]

    @property
    def subtype(self) -> str:
        return self.media_type.split("/", 1)[1] if "/" in self.media_type else ""

    @property
    def is_multipart(self) -> bool:
        return self.maintype == "multipart"

    @property
    def is_alternative(self) -> bool:
        return self.media_type == "multipart/alternative"

    @property
    def is_related(self) -> bool:
        return self.media_type == "multipart/related"

    @property
    def is_signed(self) -> bool:
        return self.media_type == "multipart/signed"

    @property
    def is_message(self) -> bool:
        return self.media_type == "message/rfc822" or self.maintype == "message"

    @property
    def is_text_body(self) -> bool:
        return self.maintype == "text"

    @property
    def is_attachment(self) -> bool:
        if self.disposition == "attachment":
            return True
        if self.disposition == "inline":
            return False
        # 缺少 Content-Disposition 时，带文件名的非正文叶子按附件处理
        return self.filename is not None and not self.is_multipart and not self.is_text_body

    @property
    def is_inline_resource(self) -> bool:
        if self.disposition == "inline":
            return not self.is_text_body
        return self.maintype in {"image", "audio", "video"}

    def header(self, name: str, default: Optional[str] = None) -> Optional[str]:
        return self.headers.get(name.lower(), default)

    def descendant_uids(self) -> set[str]:
        result: set[str] = set()
        stack = list(self.children)
        while stack:
            node = stack.pop()
            result.add(node.uid)
            stack.extend(node.children)
        return result

    def iter_descendants(self) -> Iterable["MimePart"]:
        """按子节点顺序的深度优先前序遍历（父先于子、长幼有序）。"""
        for child in self.children:
            yield child
            yield from child.iter_descendants()


def _header_filename(disposition_header: Optional[str]) -> Optional[str]:
    if not disposition_header:
        return None
    for part in disposition_header.split(";"):
        part = part.strip()
        if part.lower().startswith("filename="):
            value = part[len("filename="):].strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
                value = value[1:-1]
            return value or None
    return None


class MimeTree:
    """带父指针、uid 索引与序号路径的 MIME 树。"""

    def __init__(self, root: MimePart):
        self.root = root
        self._index: dict[str, MimePart] = {}
        self._paths: dict[str, str] = {}
        self._link(root, None, (0,))

    def _link(self, node: MimePart, parent: Optional[MimePart], loc: tuple[int, ...]) -> None:
        node.parent = parent
        if node.uid in self._index and self._index[node.uid] is not node:
            raise ValueError(f"MIME 树中存在重复 uid: {node.uid!r}")
        self._index[node.uid] = node
        self._paths[node.uid] = ".".join(str(i) for i in loc)
        for i, child in enumerate(node.children):
            self._link(child, node, loc + (i,))

    def get(self, uid: str) -> MimePart:
        return self._index[uid]

    def find(self, uid: str) -> Optional[MimePart]:
        return self._index.get(uid)

    def has(self, uid: str) -> bool:
        return uid in self._index

    def path_of(self, uid: str) -> str:
        return self._paths[uid]

    def uid_at_path(self, path: str) -> Optional[str]:
        for uid, p in self._paths.items():
            if p == path:
                return uid
        return None

    def iter_parts(self) -> Iterable[MimePart]:
        yield self.root
        yield from self.root.iter_descendants()

    def all_uids(self) -> set[str]:
        return set(self._index)

    def ancestor_chain(self, uid: str) -> list[MimePart]:
        """从根到该节点（含）的祖先链。"""
        chain: list[MimePart] = []
        node = self._index.get(uid)
        while node is not None:
            chain.append(node)
            node = node.parent
        chain.reverse()
        return chain

    def is_ancestor(self, ancestor_uid: str, descendant_uid: str) -> bool:
        if ancestor_uid == descendant_uid:
            return True
        node = self._index.get(descendant_uid)
        if node is None:
            return False
        while node.parent is not None:
            node = node.parent
            if node.uid == ancestor_uid:
                return True
        return False

    def clone(self) -> "MimeTree":
        import copy

        return MimeTree(copy.deepcopy(self.root))


# ---------------------------------------------------------------------------
# 决策输入
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RecipientPolicy:
    """收件方许可：该收件方（或收件域）允许接收的最高内容密级。"""

    name: str
    max_level: Classification | str

    def __post_init__(self) -> None:
        object.__setattr__(self, "max_level", Classification.parse(self.max_level))


@dataclass(frozen=True)
class ClientBehavior:
    """一类客户端在输入邮件上的显示/另存/单独打开行为。

    ``displays``: 该客户端会渲染显示的部分 uid（正文选择结果、直接显示的
    内联资源等）。
    ``saves``: 该客户端会提供“另存为”或自动保存的附件部分 uid。
    ``opens_messages``: 该客户端会把嵌套 ``message/rfc822`` 附件单独打开的
    部分 uid；打开后其整棵子树都对该客户端可见。
    ``can_render``: 该客户端能够作为正文渲染的媒体类型；用于处置后判断
    幸存的已批准等价正文是否仍可读。
    ``prefer``: multipart/alternative 中的媒体类型偏好顺序。
    ``open_all_nested``: 为 True 时，树中所有嵌套邮件都视为会被单独打开。
    """

    name: str
    displays: frozenset[str] = field(default_factory=frozenset)
    saves: frozenset[str] = field(default_factory=frozenset)
    opens_messages: frozenset[str] = field(default_factory=frozenset)
    can_render: frozenset[str] = field(
        default_factory=lambda: frozenset({"text/plain", "text/html"})
    )
    prefer: tuple[str, ...] = ("text/html", "text/plain")
    open_all_nested: bool = False


@dataclass
class ApprovedBody:
    """一个已批准的等价正文候选。

    ``group_uid`` 指向它所等价的正文槽位：通常是 ``multipart/alternative``
    组的 uid，也可以是某个具体正文部分的 uid（用于无 alternative 的相关
    容器场景）。``root`` 是替换后放入外发结构的部分（可以是单个 text 部分，
    也可以是含 plain/html 的已批准 alternative 束）。
    """

    id: str
    group_uid: str
    root: MimePart
    classification: Classification | str = Classification.PUBLIC
    cost: Optional[float] = None
    tags: tuple[str, ...] = ()
    level_overrides: Mapping[str, Classification | str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.classification = Classification.parse(self.classification)
        self.level_overrides = {
            uid: Classification.parse(level) for uid, level in self.level_overrides.items()
        }

    @property
    def uid(self) -> str:
        return self.root.uid

    def levels(self) -> dict[str, Classification]:
        result: dict[str, Classification] = {self.root.uid: self.classification}
        for desc in self.root.iter_descendants():
            result.setdefault(desc.uid, self.classification)
        result.update(self.level_overrides)
        return result


@dataclass
class PublicCopy:
    """签名覆盖组的公共副本候选：整体替换签名组时放入的合规副本。"""

    id: str
    signed_unit_uid: str
    root: MimePart
    classification: Classification | str = Classification.PUBLIC
    cost: Optional[float] = None
    tags: tuple[str, ...] = ()
    level_overrides: Mapping[str, Classification | str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.classification = Classification.parse(self.classification)
        self.level_overrides = {
            uid: Classification.parse(level) for uid, level in self.level_overrides.items()
        }

    @property
    def uid(self) -> str:
        return self.root.uid

    def levels(self) -> dict[str, Classification]:
        result: dict[str, Classification] = {self.root.uid: self.classification}
        for desc in self.root.iter_descendants():
            result.setdefault(desc.uid, self.classification)
        result.update(self.level_overrides)
        return result


@dataclass(frozen=True)
class CostConfig:
    """各类处置的默认费用（抽象成本单位，数值越大代价越高）。"""

    quarantine: float = 2.0
    adopt_existing: float = 0.2       # 采用树内已有的已批准等价正文
    adopt_candidate: float = 1.0      # 采用外部提供的已批准正文候选
    replace_signed: float = 5.0       # 以公共副本整体替换签名组


@dataclass(frozen=True)
class RequiredBodySpec:
    """必需正文槽位说明。

    ``group_uid`` 为 None 时自动识别：第一个 multipart/alternative 组；
    若整棵树没有 alternative，则取第一个文本正文部分。
    ``approved_uids`` 显式指定树内哪些部分是“已批准的必需正文”载体
    （除部分自身的 ``approved=True`` 标记与 ApprovedBody 候选之外）。
    """

    group_uid: Optional[str] = None
    approved_uids: tuple[str, ...] = ()


@dataclass
class DecisionRequest:
    """一次离线 DLP 决策的完整输入。"""

    tree: MimeTree
    levels: Mapping[str, Classification | str]
    recipients: Sequence[RecipientPolicy]
    clients: Sequence[ClientBehavior]
    approved_bodies: Sequence[ApprovedBody] = ()
    public_copies: Sequence[PublicCopy] = ()
    required_body: RequiredBodySpec = field(default_factory=RequiredBodySpec)
    costs: CostConfig = field(default_factory=CostConfig)
    default_level: Classification | str = Classification.SECRET
    message_id: Optional[str] = None

    def __post_init__(self) -> None:
        self.levels = {
            uid: Classification.parse(level) for uid, level in self.levels.items()
        }
        self.default_level = Classification.parse(self.default_level)

    def level_for(self, uid: str) -> Classification:
        return self.levels.get(uid, self.default_level)

    @property
    def ceiling(self) -> Classification:
        ceiling = tightest_ceiling(self.recipients)
        if ceiling is None:
            return Classification.SECRET
        return ceiling

    @property
    def binding_recipient(self) -> Optional[RecipientPolicy]:
        if not self.recipients:
            return None
        return min(self.recipients, key=lambda p: p.max_level.rank)


def resolve_required_group(request: DecisionRequest) -> str:
    """返回必需正文槽位的 uid（alternative 组或主文本正文）。"""
    if request.required_body.group_uid:
        uid = request.required_body.group_uid
        if request.tree.has(uid):
            return uid
        raise ValueError(f"RequiredBodySpec.group_uid 在树中不存在: {uid!r}")
    for part in request.tree.iter_parts():
        if part.is_alternative:
            return part.uid
    for part in request.tree.iter_parts():
        if part.is_text_body and part.role != "quarantine-notice":
            return part.uid
    raise ValueError("MIME 树中找不到任何正文槽位（alternative 组或文本正文）")


def approved_carrier_uids(request: DecisionRequest) -> set[str]:
    """所有“已批准必需正文载体”的 uid：树内 approved 部分 + 候选根。"""
    uids: set[str] = set()
    for part in request.tree.iter_parts():
        if part.approved:
            uids.add(part.uid)
    for candidate in request.approved_bodies:
        uids.add(candidate.uid)
    return uids
