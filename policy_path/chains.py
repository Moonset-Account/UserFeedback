"""候选链枚举：按签发关系在证书图上找出从信任根到目标实体的全部简单路径。

本模块只做图遍历，不解释策略。证书图中每张证书以 ``issuer -> subject``
参与连接；自命名（self-issued）凭证允许出现在信任根处表示密钥接替，
也允许出现在机构内部，环由 ``cert_id`` 访问集合阻断。
"""

from __future__ import annotations

from typing import Dict, List, Sequence, Set, Tuple

from .model import Cert, MissingLink, TrustAnchor

DEFAULT_MAX_DEPTH = 16


def _index(certs: Sequence[Cert]) -> Tuple[Dict[str, List[Cert]], Dict[str, Cert]]:
    by_subject: Dict[str, List[Cert]] = {}
    by_id: Dict[str, Cert] = {}
    for cert in certs:
        if cert.cert_id in by_id:
            raise ValueError(f"cert_id 重复: {cert.cert_id}")
        by_id[cert.cert_id] = cert
        by_subject.setdefault(cert.subject, []).append(cert)
    for siblings in by_subject.values():
        siblings.sort(key=lambda c: c.cert_id)
    return by_subject, by_id


def enumerate_chains(
    certs: Sequence[Cert],
    anchor: TrustAnchor,
    leaf: str,
    max_depth: int = DEFAULT_MAX_DEPTH,
) -> Tuple[Tuple[Tuple[str, ...], ...], Tuple[MissingLink, ...]]:
    """枚举候选链。

    :param certs: 已通过签名核验、按签发关系连接的证书集合。
    :param anchor: 指定信任根。
    :param leaf: 目标实体，可为 ``cert_id`` 或机构 ``subject`` 名称；
        匹配任一者的证书都作为链终点。
    :param max_depth: 单条链允许的最大证书数（防御性上限）。
    :returns: ``(完整候选链, 缺失连接)``；候选链为根到叶的 ``cert_id`` 元组，
        按确定性顺序排列；缺失连接记录无法继续向根连接的位置。
    """
    if max_depth < 1:
        raise ValueError("max_depth 必须 >= 1")
    by_subject, by_id = _index(certs)

    leaf_certs = [c for c in certs if c.cert_id == leaf or c.subject == leaf]
    if not leaf_certs:
        raise ValueError(f"目标实体不存在: {leaf}")
    leaf_certs.sort(key=lambda c: c.cert_id)

    complete: List[Tuple[str, ...]] = []
    missing: List[MissingLink] = []
    seen_chains: Set[Tuple[str, ...]] = set()
    seen_missing: Set[Tuple[str, ...]] = set()

    def walk_upward(path: List[Cert], visited: Set[str]) -> None:
        if len(path) > max_depth:
            return
        current = path[-1]

        if current.issuer == anchor.name:
            # 到达信任根：当前路径本身就是一条完整链。
            chain = tuple(c.cert_id for c in reversed(path))
            if chain not in seen_chains:
                seen_chains.add(chain)
                complete.append(chain)
            # 信任根的自命名密钥接替凭证可继续向上接续，
            # 它们只继承并收紧额度，不构成新的机构层级。
            rollovers = [
                c
                for c in by_subject.get(anchor.name, ())
                if c.is_self_issued and c.cert_id not in visited
            ]
            for rollover in rollovers:
                visited.add(rollover.cert_id)
                path.append(rollover)
                walk_upward(path, visited)
                path.pop()
                visited.remove(rollover.cert_id)
            return

        parents = by_subject.get(current.issuer, [])
        if not parents:
            key = (current.issuer, current.subject)
            if key not in seen_missing:
                seen_missing.add(key)
                missing.append(
                    MissingLink(
                        issuer=current.issuer,
                        subject=current.subject,
                        partial_chain=tuple(c.cert_id for c in reversed(path)),
                    )
                )
            return

        for parent in parents:
            if parent.cert_id in visited:
                continue
            visited.add(parent.cert_id)
            path.append(parent)
            walk_upward(path, visited)
            path.pop()
            visited.remove(parent.cert_id)

    for leaf_cert in leaf_certs:
        walk_upward([leaf_cert], {leaf_cert.cert_id})

    complete.sort()
    missing.sort(key=lambda m: (m.issuer, m.subject, m.partial_chain))
    return tuple(complete), tuple(missing)
