"""内联引用解析：严格按“所属容器”查找资源标识。

规则（对应题面“内联引用按所属容器查找”）：

* ``cid:xxx`` 引用只在引用者所在的引用容器（最近的
  ``multipart/related``；若没有则为当前 MIME 实体根，嵌套
  ``message/rfc822`` 的内嵌邮件是独立实体）的资源池中解析；
* ``Content-Location`` / 相对 URL 引用同理，在同一容器内按
  Content-Location（及其 basename）匹配；
* 不会做全局 cid -> part 的映射，因此两个容器复用同一资源标识
  （例如都使用 ``Content-ID: <logo>``）时会分别解析到各自容器内
  密级不同的资源；
* 在本容器内找不到时记录为 ``resolved=False``，绝不跨容器“猜”目标。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from .model import MimePart, MimeTree

# cid:token，token 结束于空白、引号、尖括号、右括号等 URL 分隔符
_CID_RE = re.compile(r"cid:\s*([^\s\"'<>()]+)", re.IGNORECASE)
# HTML 属性中的 URL：src="..." / href='...' 等
_ATTR_URL_RE = re.compile(
    r"""(?:src|href|xlink:href|data-src)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""",
    re.IGNORECASE,
)
# 裸 Content-Location 风格相对引用在纯文本中的扫描保持保守，仅匹配显式属性。
_ABS_URL_RE = re.compile(r"^[a-z][a-z0-9+.-]*:", re.IGNORECASE)


@dataclass(frozen=True)
class ReferenceLocation:
    """一条内联引用及其在所属容器内的解析结果（引用位置）。"""

    scope_uid: str
    scope_path: str
    referrer_uid: str
    referrer_path: str
    token: str                 # 原始引用串，如 "cid:logo"
    identifier: str            # 规范化标识，如 "logo"
    scheme: str                # "cid" | "location"
    target_uid: Optional[str] = None
    target_path: Optional[str] = None
    target_level: Optional[str] = None
    resolved: bool = False
    occurrences: int = 1

    def to_dict(self) -> dict:
        return {
            "scope_uid": self.scope_uid,
            "scope_path": self.scope_path,
            "referrer_uid": self.referrer_uid,
            "referrer_path": self.referrer_path,
            "token": self.token,
            "identifier": self.identifier,
            "scheme": self.scheme,
            "target_uid": self.target_uid,
            "target_path": self.target_path,
            "target_level": self.target_level,
            "resolved": self.resolved,
            "occurrences": self.occurrences,
        }


@dataclass
class ReferenceIndex:
    """引用解析的完整结果。"""

    locations: list[ReferenceLocation] = field(default_factory=list)
    #: target_uid -> 指向它的引用位置
    targeting: dict[str, list[ReferenceLocation]] = field(default_factory=dict)
    #: (scope_uid, identifier) -> target_uid，供调试/复核
    scope_map: dict[tuple[str, str], str] = field(default_factory=dict)

    def refs_for_target(self, uid: str) -> list[ReferenceLocation]:
        return list(self.targeting.get(uid, ()))


def _basename(location: str) -> str:
    return location.rstrip("/").split("/")[-1].split("?")[0].split("#")[0].lower()


def _scope_roots(tree: MimeTree) -> dict[str, MimePart]:
    """确定每个节点所属的引用容器根 uid。

    容器边界：
      1. 每个 ``multipart/related`` 节点自身是一个容器；
      2. 整棵树的根是兜底容器；
      3. ``message/rfc822`` 附件的内嵌实体（其第一个子节点）开启新容器，
         嵌套邮件里的 related 会再形成自己的容器。
    """
    scope_of: dict[str, str] = {}

    def walk(node: MimePart, current_scope: str) -> None:
        scope = current_scope
        if node.is_related:
            scope = node.uid
        elif node is tree.root:
            scope = node.uid
        elif node.is_message and node.children:
            # 嵌套邮件是独立 MIME 实体：进入其内嵌根时重置容器
            embedded = node.children[0]
            walk(embedded, embedded.uid if embedded.is_related else embedded.uid)
            scope_of[node.uid] = scope  # message 包装节点本身仍归属外层
            # 内嵌子树已由上面的 walk 处理；为避免重复，直接返回
            return
        scope_of[node.uid] = scope
        for child in node.children:
            walk(child, scope)

    walk(tree.root, tree.root.uid)
    return scope_of


def _build_scope_pools(tree: MimeTree, scope_of: dict[str, str]) -> dict[str, dict[str, MimePart]]:
    """为每个容器构建 标识符 -> 资源部分 的池（不含嵌套容器内部）。"""
    pools: dict[str, dict[str, MimePart]] = {}
    for part in tree.iter_parts():
        scope_uid = scope_of.get(part.uid)
        if scope_uid is None:
            continue
        # 资源只登记到“自己所属的容器”；容器根本身也可被引用
        pool = pools.setdefault(scope_uid, {})
        if part.content_id:
            pool.setdefault(f"cid:{part.content_id.lower()}", part)
            pool.setdefault(part.content_id.lower(), part)
        if part.content_location:
            loc = part.content_location.strip()
            pool.setdefault(f"loc:{loc.lower()}", part)
            pool.setdefault(_basename(loc), part)

    # 每个容器至少包含容器根本身的标识（兜底）
    for scope_uid in set(scope_of.values()):
        pools.setdefault(scope_uid, {})
    return pools


def _extract_tokens(content: Any) -> list[tuple[str, str, str]]:
    """从正文内容中抽取引用 token。

    返回 ``(scheme, raw_token, identifier)`` 列表（去重前的原始出现）。
    """
    if content is None:
        return []
    if isinstance(content, bytes):
        try:
            text = content.decode("utf-8", errors="replace")
        except Exception:
            return []
    else:
        text = str(content)
    found: list[tuple[str, str, str]] = []

    # cid: 引用（无论出现在属性值还是正文文本中）只由 CID 正则抽取一次
    for match in _CID_RE.finditer(text):
        ident = match.group(1).strip()
        found.append(("cid", f"cid:{ident}", ident))

    for match in _ATTR_URL_RE.finditer(text):
        url = next(g for g in match.groups() if g is not None)
        url = url.strip()
        if not url:
            continue
        if url.lower().startswith("cid:"):
            # 已由 _CID_RE 覆盖
            continue
        if _ABS_URL_RE.match(url):
            # 绝对 URL（http/https/mailto/data 等）不是 MIME 容器内引用
            continue
        found.append(("location", url, _basename(url)))
    return found


def resolve_references(tree: MimeTree, level_of=None) -> ReferenceIndex:
    """解析整棵树中的内联引用，返回带作用域信息的 :class:`ReferenceIndex`。

    ``level_of(uid) -> Classification`` 可选，用于在结果中回填目标密级。
    """
    scope_of = _scope_roots(tree)
    pools = _build_scope_pools(tree, scope_of)
    index = ReferenceIndex()

    def level_str(uid: str) -> Optional[str]:
        if level_of is None:
            return None
        try:
            return getattr(level_of(uid), "value", str(level_of(uid)))
        except Exception:
            return None

    for referrer in tree.iter_parts():
        if not referrer.is_text_body:
            continue
        tokens = _extract_tokens(referrer.content)
        if not tokens:
            continue
        scope_uid = scope_of.get(referrer.uid, tree.root.uid)
        scope_node = tree.find(scope_uid) or tree.root
        pool = pools.get(scope_uid, {})

        # 合并同一 (scheme, identifier) 的多次出现
        aggregated: dict[tuple[str, str], dict[str, object]] = {}
        for scheme, raw, ident in tokens:
            key = (scheme, ident.lower())
            entry = aggregated.get(key)
            if entry is None:
                aggregated[key] = {"raw": raw, "ident": ident, "count": 1}
            else:
                entry["count"] = int(entry["count"]) + 1

        for (scheme, ident_lower), entry in aggregated.items():
            raw = str(entry["raw"])
            ident = str(entry["ident"])
            count = int(entry["count"])
            target: Optional[MimePart] = None
            if scheme == "cid":
                target = pool.get(f"cid:{ident_lower}") or pool.get(ident_lower)
            else:
                target = pool.get(f"loc:{ident_lower}") or pool.get(ident_lower)

            loc = ReferenceLocation(
                scope_uid=scope_uid,
                scope_path=tree.path_of(scope_uid),
                referrer_uid=referrer.uid,
                referrer_path=tree.path_of(referrer.uid),
                token=raw,
                identifier=ident,
                scheme=scheme,
                target_uid=target.uid if target else None,
                target_path=tree.path_of(target.uid) if target else None,
                target_level=level_str(target.uid) if target else None,
                resolved=target is not None,
                occurrences=count,
            )
            index.locations.append(loc)
            if target is not None:
                index.targeting.setdefault(target.uid, []).append(loc)
                index.scope_map[(scope_uid, ident_lower)] = target.uid

    return index
