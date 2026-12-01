"""把选中的动作集应用到 MIME 树，生成“同一份合规外发结构”，并复核。"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Optional

from .actions import Action, ActionKind
from .model import (
    Classification,
    ClientBehavior,
    DecisionRequest,
    MimePart,
    MimeTree,
    resolve_required_group,
)


QUARANTINE_NOTICE_ROLE = "quarantine-notice"


@dataclass
class OutboundMessage:
    """应用动作后的外发结构（新树 + 该树使用的分级表）。"""

    tree: MimeTree
    levels: dict[str, Classification]
    applied: tuple[Action, ...]
    notices: dict[str, str] = field(default_factory=dict)  # notice uid -> 原目标 uid


def _notice_text(action: Action, tree: MimeTree) -> str:
    path = tree.path_of(action.target_uid) if tree.has(action.target_uid) else action.target_uid
    name = action.part_name or action.target_uid
    return (
        "【数据防泄漏（DLP）隔离通知】\n"
        f"原部分：{name}（定位 {path}，类型见原 MIME 头）\n"
        f"内容密级：{action.level.chinese}（{action.level.value}）\n"
        f"处置：{action.reason}\n"
        "该部分已被隔离，未包含在本外发邮件中；如需内容请走合规审批流程。\n"
    )


def _replace_in_parent(tree: MimeTree, target_uid: str, replacement: MimePart) -> None:
    target = tree.get(target_uid)
    parent = target.parent
    if parent is None:
        # 目标就是树根：直接更换树根并重建索引（真实 MIME 根通常是容器，
        # 此分支仅为健壮性保留）。
        replacement.parent = None
        tree.root = replacement
        tree._index.clear()
        tree._paths.clear()
        tree._link(replacement, None, (0,))
        return
    idx = next(i for i, ch in enumerate(parent.children) if ch.uid == target_uid)
    parent.children[idx] = replacement
    replacement.parent = parent


def apply_actions(request: DecisionRequest, actions: list[Action] | tuple[Action, ...]) -> OutboundMessage:
    """在深拷贝的树上依次应用动作，返回新的外发结构。

    搜索器保证同一方案内动作目标两两不重叠；这里仍按目标深度排序以增强
    健壮性（先处理深层目标）。
    """
    src_tree = request.tree
    tree = src_tree.clone()
    levels: dict[str, Classification] = dict(request.levels)

    # 候选部分的分级先注册
    for cand in list(request.approved_bodies) + list(request.public_copies):
        levels.update(cand.levels())

    ordered = sorted(
        actions,
        key=lambda a: len(src_tree.ancestor_chain(a.target_uid)),
        reverse=True,
    )

    notices: dict[str, str] = {}
    for action in ordered:
        if not tree.has(action.target_uid):
            # 目标已被上层动作移除（重叠方案不应进入验证；此处防御性跳过）
            continue

        if action.kind is ActionKind.QUARANTINE:
            notice_uid = f"dlp-notice-{action.id.replace(':', '-')}"
            notice = MimePart(
                uid=notice_uid,
                media_type="text/plain",
                headers={
                    "Content-Type": 'text/plain; charset="utf-8"',
                    "Content-Disposition": "inline",
                    "X-DLP-Action": action.id,
                },
                content=_notice_text(action, tree),
                disposition="inline",
                role=QUARANTINE_NOTICE_ROLE,
                tags=("dlp-quarantine-notice",),
            )
            _replace_in_parent(tree, action.target_uid, notice)
            levels[notice_uid] = Classification.PUBLIC
            notices[notice_uid] = action.target_uid

        elif action.kind in (ActionKind.ADOPT_BODY, ActionKind.REPLACE_SIGNED):
            carrier = _find_carrier_root(request, action)
            if carrier is None:
                raise ValueError(f"动作 {action.id} 找不到载体根 {action.carrier_uid}")
            replacement = copy.deepcopy(carrier)
            # 候选载体可能与树内 uid 冲突（极少见），保留其声明 uid
            _replace_in_parent(tree, action.target_uid, replacement)
            # 重新注册该子树分级（深拷贝后 uid 不变）
            for uid, level in _carrier_levels(request, action).items():
                levels[uid] = level

    out_tree = MimeTree(tree.root)
    # 分级表只保留输出树中实际存在的 uid
    out_levels = {uid: levels.get(uid, request.default_level) for uid in out_tree.all_uids()}
    return OutboundMessage(tree=out_tree, levels=out_levels, applied=tuple(actions), notices=notices)


def _find_carrier_root(request: DecisionRequest, action: Action) -> Optional[MimePart]:
    if action.candidate_id and action.kind is ActionKind.ADOPT_BODY:
        for cand in request.approved_bodies:
            if cand.id == action.candidate_id:
                return cand.root
    if action.candidate_id and action.kind is ActionKind.REPLACE_SIGNED:
        for copy in request.public_copies:
            if copy.id == action.candidate_id:
                return copy.root
    # 树内已有的批准载体（例如 alternative 组内的 approved 兄弟正文）
    if request.tree.has(action.carrier_uid or ""):
        return request.tree.get(action.carrier_uid or "")
    return None


def _carrier_levels(request: DecisionRequest, action: Action) -> dict[str, Classification]:
    if action.kind is ActionKind.ADOPT_BODY:
        for cand in request.approved_bodies:
            if cand.id == action.candidate_id:
                return cand.levels()
    if action.kind is ActionKind.REPLACE_SIGNED:
        for copy in request.public_copies:
            if copy.id == action.candidate_id:
                return copy.levels()
    return {action.carrier_uid: request.level_for(action.carrier_uid or "")} if action.carrier_uid else {}


# ---------------------------------------------------------------------------
# 输出结构复核
# ---------------------------------------------------------------------------

@dataclass
class ReadabilityResult:
    client: str
    readable: bool
    selected_uid: Optional[str]
    approved_zone: tuple[str, ...]
    reason: str


@dataclass
class Verification:
    compliant: bool
    remaining_violations: list[dict] = field(default_factory=list)
    readability: dict[str, ReadabilityResult] = field(default_factory=dict)
    structural_errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.compliant and all(r.readable for r in self.readability.values()) and not self.structural_errors


def _select_body_node(client: ClientBehavior, slot: MimePart) -> Optional[MimePart]:
    """在正文槽位中按客户端能力/偏好选出实际渲染的正文节点。"""
    if slot.is_text_body:
        return slot if slot.media_type in client.can_render else None
    if slot.is_alternative:
        renderable = [
            ch for ch in slot.children
            if ch.is_text_body and ch.media_type in client.can_render
        ]
        for preferred in client.prefer:
            for ch in renderable:
                if ch.media_type == preferred:
                    return ch
        return renderable[0] if renderable else None
    # 槽位是已批准的 multipart 束（如 mixed/related 包裹的 alternative）
    for ch in slot.children:
        if ch.is_alternative:
            selected = _select_body_node(client, ch)
            if selected is not None:
                return selected
        if ch.is_text_body and ch.media_type in client.can_render:
            return ch
    return None


def _approved_zone_uids(out: OutboundMessage, request: DecisionRequest, required_group_uid: str) -> set[str]:
    """输出树中属于“已批准必需正文”的 uid 集合（批准载体整棵子树算批准区）。"""
    zone: set[str] = set()
    # 请求显式指定的已批准必需正文载体
    for uid in request.required_body.approved_uids:
        node = out.tree.find(uid)
        if node is not None:
            zone.add(node.uid)
            zone.update(node.descendant_uids())
    # 树内带 approved 标记的存活部分及其子树
    for part in out.tree.iter_parts():
        if part.approved:
            zone.add(part.uid)
            zone.update(part.descendant_uids())
    # 本次方案采用的候选载体（正文采用与签名组整体替换都属于批准载体）
    for action in out.applied:
        if action.kind in (ActionKind.ADOPT_BODY, ActionKind.REPLACE_SIGNED) and action.carrier_uid:
            node = out.tree.find(action.carrier_uid)
            if node is not None:
                zone.add(node.uid)
                zone.update(node.descendant_uids())
    # 必需组本身若保留（未发生 adopt），其 approved 子正文已由上面的标记覆盖；
    # 若请求显式把必需组标记为 approved，也计入。
    req_group = out.tree.find(required_group_uid)
    if req_group is not None and req_group.approved:
        zone.add(req_group.uid)
        zone.update(req_group.descendant_uids())
    return zone


def verify_outbound(
    request: DecisionRequest,
    out: OutboundMessage,
    required_group_uid: str,
) -> Verification:
    """复核外发结构：

    * C1 合规：输出树中不存在高于收件方最严许可的部分；
    * C2 可读：每个客户端都能在必需正文槽位读到已批准的必需正文；
    * 结构：每个客户端至少具备一种可渲染正文媒体类型。
    """
    ceiling = request.ceiling
    remaining: list[dict] = []
    for node in out.tree.iter_parts():
        if node.is_multipart:
            # 结构容器不单独作为分级合规对象（见 analyze.is_enforceable_content）
            continue
        uid = node.uid
        level = out.levels.get(uid, request.default_level)
        if level.rank > ceiling.rank:
            remaining.append(
                {
                    "uid": uid,
                    "path": out.tree.path_of(uid),
                    "level": level.value,
                    "media_type": node.media_type,
                }
            )

    structural_errors: list[str] = []
    slot = _required_slot(out, request, required_group_uid)
    if slot is None:
        structural_errors.append(
            f"输出结构中找不到必需正文槽位 {required_group_uid}（可能被动作误删）"
        )

    zone = _approved_zone_uids(out, request, required_group_uid)
    readability: dict[str, ReadabilityResult] = {}
    for client in request.clients:
        if slot is None:
            readability[client.name] = ReadabilityResult(
                client.name, False, None, tuple(sorted(zone)), "必需正文槽位缺失"
            )
            continue
        selected = _select_body_node(client, slot)
        if selected is None:
            readability[client.name] = ReadabilityResult(
                client.name,
                False,
                None,
                tuple(sorted(zone)),
                f"客户端 {client.name} 的可渲染类型 {sorted(client.can_render)} "
                f"无法渲染槽位 {slot.uid}（{slot.media_type}）中的任何正文",
            )
            continue
        if selected.uid in zone:
            readability[client.name] = ReadabilityResult(
                client.name,
                True,
                selected.uid,
                tuple(sorted(zone)),
                f"客户端 {client.name} 渲染 {selected.uid}（{selected.media_type}），"
                f"该部分属于已批准必需正文",
            )
        else:
            readability[client.name] = ReadabilityResult(
                client.name,
                False,
                selected.uid,
                tuple(sorted(zone)),
                f"客户端 {client.name} 会渲染 {selected.uid}（{selected.media_type}），"
                f"但它不在已批准必需正文集合中",
            )

    return Verification(
        compliant=not remaining,
        remaining_violations=remaining,
        readability=readability,
        structural_errors=structural_errors,
    )


def _required_slot(out: OutboundMessage, request: DecisionRequest, required_group_uid: str) -> Optional[MimePart]:
    """定位输出树中必需正文当前占据的槽位根节点。"""
    # 若针对必需组发生了 adopt，槽位被载体根替换；从动作找存活载体
    for action in out.applied:
        if (
            action.kind is ActionKind.ADOPT_BODY
            and action.target_uid == required_group_uid
            and action.carrier_uid
        ):
            node = out.tree.find(action.carrier_uid)
            if node is not None:
                return node
    # 若必需槽位位于某个被整体替换的签名覆盖组内，槽位随公共副本迁移
    for action in out.applied:
        if (
            action.kind is ActionKind.REPLACE_SIGNED
            and action.carrier_uid
            and request.tree.is_ancestor(action.target_uid, required_group_uid)
        ):
            node = out.tree.find(action.carrier_uid)
            if node is not None:
                return node
    node = out.tree.find(required_group_uid)
    if node is not None:
        return node
    # 必需组被某个上层动作（如整封嵌套邮件隔离）移除的情况：调用方会报结构错误
    return None
