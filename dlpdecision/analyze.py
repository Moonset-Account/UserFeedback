"""输入树分析：引用、客户端暴露面、分级违规、签名覆盖组。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .model import (
    Classification,
    ClientBehavior,
    DecisionRequest,
    MimePart,
    MimeTree,
)
from .references import ReferenceIndex, ReferenceLocation, resolve_references


@dataclass(frozen=True)
class SignedUnit:
    """一个被签名覆盖、只能整体替换的组。

    * ``envelope_uid``: 决策时整体替换的节点（``multipart/signed`` 信封，
      或显式标注 ``signed_covered`` 的节点）；
    * ``group_uid``: 签名实际覆盖的内容根（PGP/MIME 中为 signed 的第一个
      子节点）；
    * ``covered_uids``: 被覆盖的全部部分 uid。
    """

    unit_id: str
    envelope_uid: str
    group_uid: str
    signature_uid: Optional[str]
    covered_uids: frozenset[str]

    def covers(self, uid: str) -> bool:
        return uid in self.covered_uids


@dataclass
class Violation:
    """一个超出收件方许可上限的部分。"""

    uid: str
    path: str
    media_type: str
    level: Classification
    ceiling: Classification
    tags: tuple[str, ...]
    exposed_by: tuple[str, ...]
    reference_locations: tuple[ReferenceLocation, ...]
    signed_unit_id: Optional[str]
    is_attachment: bool
    part_name: Optional[str]

    def to_dict(self) -> dict:
        return {
            "uid": self.uid,
            "path": self.path,
            "media_type": self.media_type,
            "level": self.level.value,
            "level_chinese": self.level.chinese,
            "ceiling": self.ceiling.value,
            "tags": list(self.tags),
            "exposed_by": list(self.exposed_by),
            "reference_locations": [r.to_dict() for r in self.reference_locations],
            "signed_unit_id": self.signed_unit_id,
            "is_attachment": self.is_attachment,
            "part_name": self.part_name,
        }


def is_enforceable_content(part: MimePart) -> bool:
    """该部分是否为可处置的内容载体。

    multipart/* 是结构包装节点（其分级仍会在报告/引用中呈现，并用于定位
    签名组与替代组），合规闸门针对真正携带内容的部分：文本正文、
    图片/文档等叶子资源、以及作为附件的 message/rfc822 嵌套邮件。
    结构容器内若有超许可内容，一定由其内容部分的违规驱动处置。
    """
    return not part.is_multipart


@dataclass
class Analysis:
    request: DecisionRequest
    references: ReferenceIndex
    violations: list[Violation]
    exposure: dict[str, set[str]]          # client name -> 暴露的 uid 集合
    client_names: list[str]
    signed_units: list[SignedUnit]
    ceiling: Classification
    binding_recipient: Optional[str]

    # -- 便捷查询 ---------------------------------------------------------
    def violation_by_uid(self, uid: str) -> Optional[Violation]:
        for v in self.violations:
            if v.uid == uid:
                return v
        return None

    def signed_unit_for(self, uid: str) -> Optional[SignedUnit]:
        for unit in self.signed_units:
            if unit.covers(uid):
                return unit
        return None

    def exposure_of(self, client_name: str) -> set[str]:
        return self.exposure.get(client_name, set())


def detect_signed_units(tree: MimeTree) -> list[SignedUnit]:
    units: list[SignedUnit] = []
    for part in tree.iter_parts():
        if part.is_signed:
            envelope = part
            covered_root = part.children[0] if part.children else part
            signature_uid = None
            for child in part.children[1:]:
                if "signature" in child.media_type or child.header("protocol"):
                    signature_uid = child.uid
                    break
            covered = {covered_root.uid} | covered_root.descendant_uids()
            units.append(
                SignedUnit(
                    unit_id=f"signed:{envelope.uid}",
                    envelope_uid=envelope.uid,
                    group_uid=covered_root.uid,
                    signature_uid=signature_uid,
                    covered_uids=frozenset(covered),
                )
            )
        elif part.signed_covered:
            covered = {part.uid} | part.descendant_uids()
            units.append(
                SignedUnit(
                    unit_id=f"signed:{part.uid}",
                    envelope_uid=part.uid,
                    group_uid=part.uid,
                    signature_uid=None,
                    covered_uids=frozenset(covered),
                )
            )
    return units


def compute_exposure(
    request: DecisionRequest, references: ReferenceIndex
) -> dict[str, set[str]]:
    """计算每个客户端在原始树上的暴露面。

    种子来自客户端声明的 displays/saves/opens_messages；随后：
      * 已显示正文引用到的内联资源按容器解析结果闭包加入；
      * 被单独打开的嵌套邮件整棵子树视为可见（保守覆盖其全部部分）。
    """
    tree = request.tree
    exposure: dict[str, set[str]] = {}

    # 所有嵌套 message/rfc822 部分
    nested_messages = [p for p in tree.iter_parts() if p.is_message]

    for client in request.clients:
        exposed: set[str] = set()
        exposed.update(client.displays)
        exposed.update(client.saves)
        exposed.update(client.opens_messages)
        if client.open_all_nested:
            for msg in nested_messages:
                exposed.add(msg.uid)

        # 嵌套邮件单独打开 -> 整棵子树可见
        for msg_uid in list(exposed):
            node = tree.find(msg_uid)
            if node is None:
                continue
            if node.is_message:
                exposed.add(node.uid)
                exposed.update(node.descendant_uids())

        # 内联引用闭包：若引用者被暴露，则其解析目标资源也被显示
        changed = True
        while changed:
            changed = False
            for loc in references.locations:
                if loc.resolved and loc.referrer_uid in exposed and loc.target_uid:
                    if loc.target_uid not in exposed:
                        exposed.add(loc.target_uid)
                        changed = True
            # 新增暴露的嵌套邮件同样展开
            for uid in list(exposed):
                node = tree.find(uid)
                if node is not None and node.is_message:
                    before = len(exposed)
                    exposed.update(node.descendant_uids())
                    if len(exposed) != before:
                        changed = True

        # 只保留树中真实存在的 uid
        exposure[client.name] = {uid for uid in exposed if tree.has(uid)}
    return exposure


def analyze(request: DecisionRequest) -> Analysis:
    tree = request.tree
    ceiling = request.ceiling
    binding = request.binding_recipient.name if request.binding_recipient else None

    references = resolve_references(tree, level_of=request.level_for)
    exposure = compute_exposure(request, references)
    signed_units = detect_signed_units(tree)

    # target_uid -> 指向它的引用（仅保留解析成功的位置）
    refs_by_target: dict[str, list[ReferenceLocation]] = {}
    for loc in references.locations:
        if loc.resolved and loc.target_uid:
            refs_by_target.setdefault(loc.target_uid, []).append(loc)

    violations: list[Violation] = []
    for part in tree.iter_parts():
        if not is_enforceable_content(part):
            # 结构容器不作为独立违规/隔离目标；其内部内容部分会各自登记
            continue
        level = request.level_for(part.uid)
        if level.rank <= ceiling.rank:
            continue
        exposed_by = tuple(
            client.name
            for client in request.clients
            if part.uid in exposure.get(client.name, set())
        )
        unit = None
        for su in signed_units:
            if su.covers(part.uid):
                unit = su
                break
        violations.append(
            Violation(
                uid=part.uid,
                path=tree.path_of(part.uid),
                media_type=part.media_type,
                level=level,
                ceiling=ceiling,
                tags=part.tags,
                exposed_by=exposed_by,
                reference_locations=tuple(refs_by_target.get(part.uid, [])),
                signed_unit_id=unit.unit_id if unit else None,
                is_attachment=part.is_attachment or part.is_message,
                part_name=part.filename,
            )
        )

    return Analysis(
        request=request,
        references=references,
        violations=violations,
        exposure=exposure,
        client_names=[c.name for c in request.clients],
        signed_units=signed_units,
        ceiling=ceiling,
        binding_recipient=binding,
    )
