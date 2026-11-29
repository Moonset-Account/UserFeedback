"""配置中心引擎：提交事务、快照解析、订阅回放。

设计要点
--------
* 应用组（``GroupId``）是稳定身份；组的当前名字就是它占用的命名空间名。
  命名空间层 / 服务层覆盖与屏蔽标记都**按组身份**存储，因此改名天然地把
  它们带到新路径；而提交内的路径引用按**提交前**的名字解析，于是仍然
  指向原组身份。
* 每次成功提交都会生成一份不可变状态快照（``seq`` 从 1 递增）。订阅回放
  逐份快照做差量，保证“旧游标 + 依次应用差量”与“直接读最新快照”完全一致，
  且提供者变化（数值不变）也会出现在差量里。
* 所有校验在写入历史之前完成；任何异常都不推进序号、不改动状态，自动分配
  的组身份计数器也只在提交成功后提交。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .errors import (
    DuplicateCreateName,
    DuplicateGroupRename,
    DuplicateLegacyIdentity,
    DuplicateSubscriptionId,
    GroupNameOccupied,
    InvalidCommitId,
    InvalidOperation,
    InvalidSubscriptionId,
    LegacyIdentityAlreadyExists,
    NewNameAlreadyExists,
    RenameNameMismatch,
    StaleCursor,
    UnknownGroup,
    UnknownSubscription,
    UnresolvedGroupReference,
)
from .model import (
    AddMask,
    Change,
    CommitResult,
    CreateGroup,
    GroupId,
    GroupState,
    MaskTarget,
    PollResult,
    RemoveMask,
    RemoveOverride,
    RenameGroup,
    ResolvedValue,
    SetOverride,
    Snapshot,
    Subscription,
    Tier,
    normalize_namespace_name,
    normalize_service_name,
    validate_value,
)

_OPERATION_TYPES = (
    CreateGroup,
    RenameGroup,
    SetOverride,
    RemoveOverride,
    AddMask,
    RemoveMask,
)


# --------------------------------------------------------------------------
# 内部不可变状态
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class _State:
    """某一提交后的完整配置状态（构造时冻结为只读视图）。"""

    groups: Mapping[GroupId, str]
    global_overrides: Mapping[str, Any]
    namespace_overrides: Mapping[GroupId, Mapping[str, Any]]
    service_overrides: Mapping[Tuple[GroupId, str], Mapping[str, Any]]
    masks: frozenset  # frozenset[tuple[GroupId, Optional[str]]]

    def __post_init__(self) -> None:
        object.__setattr__(self, "groups", MappingProxyType(dict(self.groups)))
        object.__setattr__(
            self, "global_overrides", MappingProxyType(dict(self.global_overrides))
        )
        object.__setattr__(
            self,
            "namespace_overrides",
            MappingProxyType(
                {
                    gid: MappingProxyType(dict(layer))
                    for gid, layer in self.namespace_overrides.items()
                }
            ),
        )
        object.__setattr__(
            self,
            "service_overrides",
            MappingProxyType(
                {
                    key: MappingProxyType(dict(layer))
                    for key, layer in self.service_overrides.items()
                }
            ),
        )
        object.__setattr__(self, "masks", frozenset(self.masks))

    def name_to_group(self) -> Dict[str, GroupId]:
        return {name: gid for gid, name in self.groups.items()}

    # ---------------------------------------------------------- 解析 --

    def resolve_group(self, gid: GroupId, service: str) -> Dict[str, ResolvedValue]:
        """解析某组下某服务的全部生效值。

        优先级：服务层 > 命名空间层 > 全局层。屏蔽标记只隔离**更低**的层：

        * 服务屏蔽 ``(gid, service)`` 隐藏命名空间层与全局层；
        * 命名空间屏蔽 ``(gid, None)`` 隐藏全局层（对本组所有服务生效）。
        """
        if gid not in self.groups:
            raise UnknownGroup(f"组身份 {gid} 在该快照中不存在")
        return self._resolve_group(gid, service)

    def resolve_group_or_empty(
        self, gid: GroupId, service: str
    ) -> Dict[str, ResolvedValue]:
        """同 :meth:`resolve_group`，但组尚未诞生时返回空映射。

        订阅回放会穿越“组还不存在”的历史提交，此时该服务没有任何值。
        """
        if gid not in self.groups:
            return {}
        return self._resolve_group(gid, service)

    def _resolve_group(self, gid: GroupId, service: str) -> Dict[str, ResolvedValue]:
        name = self.groups[gid]
        service_masked = (gid, service) in self.masks
        namespace_masked = (gid, None) in self.masks
        hide_namespace = service_masked
        hide_global = service_masked or namespace_masked

        svc_layer = self.service_overrides.get((gid, service), {})
        ns_layer = self.namespace_overrides.get(gid, {})

        keys = set(self.global_overrides) | set(ns_layer) | set(svc_layer)

        result: Dict[str, ResolvedValue] = {}
        for key in sorted(keys):
            if key in svc_layer:
                result[key] = ResolvedValue(
                    key, svc_layer[key], Tier.SERVICE, name, service
                )
            elif not hide_namespace and key in ns_layer:
                result[key] = ResolvedValue(
                    key, ns_layer[key], Tier.NAMESPACE, name, None
                )
            elif not hide_global and key in self.global_overrides:
                result[key] = ResolvedValue(
                    key, self.global_overrides[key], Tier.GLOBAL
                )
        return result

    def resolve_namespace(self, gid: GroupId) -> Dict[str, ResolvedValue]:
        """解析命名空间层生效值（命名空间层 + 全局层，不涉及服务覆盖）。"""
        name = self.groups[gid]
        namespace_masked = (gid, None) in self.masks
        ns_layer = self.namespace_overrides.get(gid, {})

        keys = set(self.global_overrides) | set(ns_layer)

        result: Dict[str, ResolvedValue] = {}
        for key in sorted(keys):
            if key in ns_layer:
                result[key] = ResolvedValue(
                    key, ns_layer[key], Tier.NAMESPACE, name, None
                )
            elif not namespace_masked:
                result[key] = ResolvedValue(
                    key, self.global_overrides[key], Tier.GLOBAL
                )
        return result

    def resolve_global(self) -> Dict[str, ResolvedValue]:
        return {
            key: ResolvedValue(key, value, Tier.GLOBAL)
            for key, value in sorted(self.global_overrides.items())
        }

    def mask_targets(self) -> Tuple[MaskTarget, ...]:
        targets = [
            MaskTarget(self.groups[gid], service) for gid, service in self.masks
        ]
        return tuple(sorted(targets, key=lambda t: t.sort_key()))

    def service_keys(self) -> List[Tuple[GroupId, str]]:
        return sorted(self.service_overrides, key=lambda k: (self.groups[k[0]], k[1]))

    def snapshot(self, seq: int) -> Snapshot:
        return Snapshot(
            seq=seq,
            globals=self.resolve_global(),
            namespaces={
                self.groups[gid]: self.resolve_namespace(gid)
                for gid in sorted(self.groups, key=lambda g: self.groups[g])
            },
            services={
                (self.groups[gid], service): self.resolve_group(gid, service)
                for gid, service in self.service_keys()
            },
            groups={
                gid: GroupState(gid, name)
                for gid, name in sorted(
                    self.groups.items(), key=lambda kv: kv[1]
                )
            },
            masks=self.mask_targets(),
        )


def _empty_state() -> _State:
    return _State({}, {}, {}, {}, frozenset())


# --------------------------------------------------------------------------
# 校验与状态构建
# --------------------------------------------------------------------------


def _validate_ops(operations: Iterable[object]) -> List[object]:
    try:
        ops = list(operations)
    except TypeError as exc:
        raise InvalidOperation(f"operations 必须是可迭代对象：{exc}") from exc
    for index, op in enumerate(ops):
        if not isinstance(op, _OPERATION_TYPES):
            raise InvalidOperation(
                f"第 {index} 个操作类型不受支持：{type(op).__name__}；"
                f"允许 {', '.join(t.__name__ for t in _OPERATION_TYPES)}"
            )
    return ops


def _build_state(
    old: _State,
    operations: Sequence[object],
    auto_gid_factory: Callable[[set], GroupId],
) -> _State:
    """校验并构建新状态；不修改 ``old``。失败时异常向上抛，调用方不变更自身。"""

    pre_names: Dict[str, GroupId] = {name: gid for gid, name in old.groups.items()}
    groups: Dict[GroupId, str] = dict(old.groups)

    renames = [op for op in operations if isinstance(op, RenameGroup)]
    creates = [op for op in operations if isinstance(op, CreateGroup)]
    rest = [
        op for op in operations if not isinstance(op, (RenameGroup, CreateGroup))
    ]

    # ---------------------------------------------------------- 改名校验 --
    seen_renamed_groups: set = set()
    seen_targets: set = set()
    for op in renames:
        if op.group not in old.groups:
            raise UnknownGroup(f"搬迁引用了不存在的组身份：{op.group}")
        if op.group in seen_renamed_groups:
            raise DuplicateLegacyIdentity(f"同一提交内组 {op.group} 被搬迁了多次")
        seen_renamed_groups.add(op.group)

        current = old.groups[op.group]
        if op.old != current:
            raise RenameNameMismatch(
                f"搬迁的旧名字 {op.old!r} 与组 {op.group} 当前名字 {current!r} 不一致；"
                "提交内的路径引用必须指向原组身份"
            )
        if op.new in pre_names:
            raise NewNameAlreadyExists(
                f"新路径 {op.new!r} 提交前已有组（身份 {pre_names[op.new]}），拒绝该提交"
            )
        if op.new in seen_targets:
            raise DuplicateGroupRename(
                f"新路径 {op.new!r} 在同一提交内被作为搬迁目标出现了多次"
            )
        seen_targets.add(op.new)

    # ---------------------------------------------------------- 新建校验 --
    # 先处理显式 group_id，保证自动分配能避开本提交内显式占用的身份。
    creates_sorted = sorted(
        creates, key=lambda op: (op.group_id is None, op.name)
    )
    seen_create_names: set = set()
    created: Dict[str, GroupId] = {}
    used_ids: set = set(old.groups)
    for op in creates_sorted:
        if op.name in pre_names:
            raise GroupNameOccupied(
                f"新建组名 {op.name!r} 已被组 {pre_names[op.name]} 占用"
            )
        if op.name in seen_targets:
            raise GroupNameOccupied(
                f"新建组名 {op.name!r} 与本提交内某个搬迁目标冲突"
            )
        if op.name in seen_create_names:
            raise DuplicateCreateName(f"同一提交内重复新建组名 {op.name!r}")
        seen_create_names.add(op.name)
        if op.group_id is not None:
            gid = GroupId(op.group_id)
            if gid in used_ids:
                raise LegacyIdentityAlreadyExists(
                    f"新建组使用了已存在的组身份：{gid}"
                )
        else:
            gid = auto_gid_factory(used_ids)
        used_ids.add(gid)
        created[op.name] = gid

    # ---------------------------------------------------------- 引用解析 --
    def resolve_reference(namespace: str) -> GroupId:
        gid = pre_names.get(namespace)
        if gid is not None:
            return gid
        if namespace in created:
            return created[namespace]
        if namespace in seen_targets:
            raise UnresolvedGroupReference(
                f"路径 {namespace!r} 是本次搬迁的目标路径；"
                "提交内的路径引用必须指向原组身份"
            )
        raise UnknownGroup(f"路径 {namespace!r} 没有对应的应用组")

    # ---------------------------------------------------------- 落位 --
    for op in creates_sorted:
        groups[created[op.name]] = op.name
    for op in renames:
        groups[op.group] = op.new

    global_overrides: Dict[str, Any] = dict(old.global_overrides)
    namespace_overrides: Dict[GroupId, Dict[str, Any]] = {
        gid: dict(layer) for gid, layer in old.namespace_overrides.items()
    }
    service_overrides: Dict[Tuple[GroupId, str], Dict[str, Any]] = {
        key: dict(layer) for key, layer in old.service_overrides.items()
    }
    masks: set = set(old.masks)

    for op in rest:
        if isinstance(op, SetOverride):
            value = validate_value(op.value)
            if op.ident.tier is Tier.GLOBAL:
                global_overrides[op.key] = value
                continue
            assert op.ident.namespace is not None
            gid = resolve_reference(op.ident.namespace)
            if op.ident.tier is Tier.NAMESPACE:
                layer = namespace_overrides.setdefault(gid, {})
            else:
                assert op.ident.service is not None
                layer = service_overrides.setdefault((gid, op.ident.service), {})
            layer[op.key] = value
        elif isinstance(op, RemoveOverride):
            if op.ident.tier is Tier.GLOBAL:
                global_overrides.pop(op.key, None)
                continue
            assert op.ident.namespace is not None
            gid = resolve_reference(op.ident.namespace)
            if op.ident.tier is Tier.NAMESPACE:
                layer: Optional[Dict[str, Any]] = namespace_overrides.get(gid)
            else:
                assert op.ident.service is not None
                layer = service_overrides.get((gid, op.ident.service))
            if layer is not None:
                layer.pop(op.key, None)
        elif isinstance(op, AddMask):
            assert op.target.namespace is not None
            masks.add((resolve_reference(op.target.namespace), op.target.service))
        elif isinstance(op, RemoveMask):
            assert op.target.namespace is not None
            masks.discard((resolve_reference(op.target.namespace), op.target.service))
        else:  # pragma: no cover - _validate_ops 已拦截
            raise InvalidOperation(f"不支持的操作：{type(op).__name__}")

    return _State(
        groups=groups,
        global_overrides=global_overrides,
        namespace_overrides=namespace_overrides,
        service_overrides=service_overrides,
        masks=frozenset(masks),
    )


# --------------------------------------------------------------------------
# 订阅内部状态
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class _Subscriber:
    subscription_id: str
    group_id: GroupId
    service: str
    cursor: int
    values: Mapping[str, ResolvedValue]


# --------------------------------------------------------------------------
# 公共入口
# --------------------------------------------------------------------------


class ConfigCenter:
    """配置中心：提交、快照读取与连续订阅。

    典型用法::

        center = ConfigCenter()
        center.commit("bootstrap", [CreateGroup("old")])
        gid = center.group_id("old")
        center.commit("seed", [
            SetOverride(Ident.global_(), "k", 1),
            SetOverride(Ident.namespace("old"), "k", 2),
        ])
        sub = center.subscribe("old", "orders")
        old_cursor = center.head
        center.commit("move", [RenameGroup(gid, "old", "new")])
        result = center.poll(sub.subscription_id, cursor=old_cursor)
    """

    def __init__(self) -> None:
        self._history: List[Tuple[int, str, _State]] = [(0, "", _empty_state())]
        self._subscribers: Dict[str, _Subscriber] = {}
        self._auto_group_counter = 0
        self._auto_sub_counter = 0

    # ------------------------------------------------------------- 历史 --

    @property
    def head(self) -> int:
        """当前历史序号（最新提交的 ``seq``；尚无提交时为 0）。"""
        return self._history[-1][0]

    @property
    def current_state(self) -> _State:
        return self._history[-1][2]

    def history(self) -> Tuple[Tuple[int, str], ...]:
        """``(seq, commit_id)`` 列表，含初始的 ``(0, "")``。"""
        return tuple((seq, commit_id) for seq, commit_id, _ in self._history)

    # ------------------------------------------------------------- 提交 --

    def commit(self, commit_id: str, operations: Iterable[object]) -> CommitResult:
        """原子地应用一批操作。

        ``operations`` 可包含任意多条 :class:`CreateGroup` /
        :class:`RenameGroup` / :class:`SetOverride` / :class:`RemoveOverride` /
        :class:`AddMask` / :class:`RemoveMask`，包括一次提交内多次搬迁。

        校验失败时抛出 :class:`ConfigCenterError` 子类，且不产生任何副作用。
        """
        if not isinstance(commit_id, str) or not commit_id:
            raise InvalidCommitId("commit_id 必须是非空字符串")
        ops = _validate_ops(operations)

        counter = self._auto_group_counter

        def factory(used: set) -> GroupId:
            nonlocal counter
            while True:
                counter += 1
                gid = GroupId(f"g{counter}")
                if gid not in used:
                    return gid

        new_state = _build_state(self.current_state, ops, factory)
        seq = self.head + 1

        # 全部校验通过后才写入历史与计数器。
        self._auto_group_counter = counter
        self._history.append((seq, commit_id, new_state))
        return CommitResult(
            commit_id=commit_id,
            seq=seq,
            groups=new_state.snapshot(seq).groups,
        )

    # ``apply_commit`` 是语义更直白的别名。
    apply_commit = commit

    # --------------------------------------------------------- 组与快照 --

    def groups(self) -> Mapping[GroupId, GroupState]:
        return self.current_state.snapshot(self.head).groups

    def group_id(self, namespace: str) -> GroupId:
        """按当前名字查组身份。"""
        normalize_namespace_name(namespace)
        gid = self.current_state.name_to_group().get(namespace)
        if gid is None:
            raise UnknownGroup(f"命名空间 {namespace!r} 没有对应的应用组")
        return gid

    def resolve(self, namespace: str, service: str) -> Dict[str, ResolvedValue]:
        """直接读取：某服务当前的全部生效值与出处（按键排序）。"""
        normalize_namespace_name(namespace)
        normalize_service_name(service)
        state = self.current_state
        gid = state.name_to_group().get(namespace)
        if gid is None:
            raise UnknownGroup(f"命名空间 {namespace!r} 没有对应的应用组")
        return state.resolve_group(gid, service)

    def get(self, namespace: str, service: str, key: str) -> Optional[ResolvedValue]:
        """直接读取单个 key；不存在时返回 ``None``。"""
        return self.resolve(namespace, service).get(key)

    def resolve_namespace(self, namespace: str) -> Dict[str, ResolvedValue]:
        """直接读取某命名空间的生效值（命名空间层 + 全局层）。"""
        gid = self.group_id(namespace)
        return self.current_state.resolve_namespace(gid)

    def resolve_global(self) -> Dict[str, ResolvedValue]:
        """直接读取全局层生效值。"""
        return self.current_state.resolve_global()

    def masks(self) -> Tuple[MaskTarget, ...]:
        """当前所有显式屏蔽标记（按命名空间 / 服务排序）。"""
        return self.current_state.mask_targets()

    def snapshot(self, group_id: GroupId, service: str) -> Dict[str, ResolvedValue]:
        """按组身份读取某服务的当前快照（组改名后仍可用）。"""
        state = self.current_state
        if group_id not in state.groups:
            raise UnknownGroup(f"组身份 {group_id} 不存在")
        return state.resolve_group(group_id, service)

    def snapshot_at(
        self, seq: int, group_id: GroupId, service: str
    ) -> Dict[str, ResolvedValue]:
        """读取历史某个 seq 处的服务快照（用于核对差量回放）。"""
        state = self._state_at(seq)
        if group_id not in state.groups:
            raise UnknownGroup(f"组身份 {group_id} 在 seq={seq} 时不存在")
        return state.resolve_group(group_id, service)

    def full_snapshot(self, seq: Optional[int] = None) -> Snapshot:
        """整份配置快照（默认当前 head）。"""
        target = self.head if seq is None else seq
        return self._state_at(target).snapshot(target)

    def _state_at(self, seq: int) -> _State:
        if isinstance(seq, bool) or not isinstance(seq, int):
            raise StaleCursor("seq 必须是整数")
        if seq < 0 or seq > self.head:
            raise StaleCursor(f"seq={seq} 超出范围 0..{self.head}")
        return self._history[seq][2]

    # ------------------------------------------------------------- 订阅 --

    def subscribe(
        self, namespace: str, service: str, subscription_id: Optional[str] = None
    ) -> Subscription:
        """为本配置中心登记一个连续订阅。

        订阅绑定 **组身份 + 服务名**，因此组改名后订阅自动跟随新路径。
        重连时可直接 ``poll(旧订阅 id, cursor=旧游标)``，无需重新登记。
        """
        normalize_namespace_name(namespace)
        normalize_service_name(service)
        gid = self.group_id(namespace)

        if subscription_id is None:
            self._auto_sub_counter += 1
            subscription_id = f"sub-{self._auto_sub_counter}"
        if not isinstance(subscription_id, str) or not subscription_id:
            raise InvalidSubscriptionId("subscription_id 必须是非空字符串")
        if subscription_id in self._subscribers:
            raise DuplicateSubscriptionId(
                f"订阅 id {subscription_id!r} 已存在，不能重复登记"
            )

        state = self.current_state
        values = state.resolve_group(gid, service)
        self._subscribers[subscription_id] = _Subscriber(
            subscription_id, gid, service, self.head, values
        )
        return Subscription(
            subscription_id=subscription_id,
            group_id=gid,
            namespace=state.groups[gid],
            service=service,
            cursor=self.head,
            values=values,
        )

    def subscription(self, subscription_id: str) -> Subscription:
        sub = self._get_subscriber(subscription_id)
        state = self.current_state
        return Subscription(
            subscription_id=sub.subscription_id,
            group_id=sub.group_id,
            namespace=state.groups[sub.group_id],
            service=sub.service,
            cursor=sub.cursor,
            values=state.resolve_group(sub.group_id, sub.service),
        )

    def resume(
        self,
        group_id: GroupId,
        service: str,
        cursor: int,
        subscription_id: Optional[str] = None,
    ) -> PollResult:
        """无状态重连：只凭组身份 + 服务 + 旧游标补齐差量。

        订阅者本地可能只剩下 ``(group_id, service, cursor)``（例如进程重启），
        不需要原先登记的订阅 id，也能拿到与 ``poll`` 相同的差量序列。

        ``subscription_id`` 若给出且已登记，则同时把该订阅的游标推进到 head。
        """
        normalize_service_name(service)
        state = self.current_state
        if group_id not in state.groups:
            raise UnknownGroup(f"组身份 {group_id} 不存在")
        self._check_cursor(cursor)

        result = self._build_poll(group_id, service, cursor)
        if subscription_id is not None:
            sub = self._get_subscriber(subscription_id)
            if sub.group_id != group_id or sub.service != service:
                raise InvalidSubscriptionId(
                    "给定订阅 id 绑定的组 / 服务与重连参数不一致"
                )
            self._subscribers[subscription_id] = replace(
                sub, cursor=result.cursor, values=dict(result.values)
            )
        return result

    def changes_between(
        self,
        group_id: GroupId,
        service: str,
        from_seq: int,
        to_seq: Optional[int] = None,
    ) -> Tuple[Change, ...]:
        """``from_seq``（不含）到 ``to_seq``（含）之间的差量序列。"""
        up_to = self.head if to_seq is None else to_seq
        self._check_cursor(from_seq)
        self._check_cursor(up_to)
        if to_seq is not None and to_seq < from_seq:
            raise StaleCursor("to_seq 不能小于 from_seq")
        state = self.current_state
        if group_id not in state.groups:
            raise UnknownGroup(f"组身份 {group_id} 不存在")
        return self._collect_changes(group_id, service, from_seq, up_to)

    def poll(
        self, subscription_id: str, cursor: Optional[int] = None
    ) -> PollResult:
        """回放差量。

        ``cursor`` 为调用方持有的旧游标（上一次收到的 ``seq``）；省略时使用
        订阅登记处保存的游标。返回按 seq 升序、只含真实变化的差量，以及最新
        的完整快照。``updates[key] is None`` 表示该 key 在该提交后不存在。

        订阅者拿旧游标重连时，传入旧游标即可；``apply_changes(cursor 处的
        直接读取, result.changes)`` 等于 ``result.values``。
        """
        sub = self._get_subscriber(subscription_id)
        if cursor is None:
            cursor = sub.cursor
        self._check_cursor(cursor)

        result = self._build_poll(sub.group_id, sub.service, cursor)
        self._subscribers[subscription_id] = replace(
            sub, cursor=result.cursor, values=dict(result.values)
        )
        return result

    # ------------------------------------------------------------ 内部 --

    def _build_poll(self, group_id: GroupId, service: str, cursor: int) -> PollResult:
        changes = self._collect_changes(group_id, service, cursor, self.head)
        head_state = self._history[self.head][2]
        final = head_state.resolve_group(group_id, service)
        return PollResult(
            cursor=self.head,
            namespace=head_state.groups[group_id],
            service=service,
            changes=changes,
            values=final,
        )

    def _collect_changes(
        self, group_id: GroupId, service: str, start: int, stop: int
    ) -> Tuple[Change, ...]:
        changes: List[Change] = []
        for seq in range(start + 1, stop + 1):
            before = self._history[seq - 1][2].resolve_group_or_empty(group_id, service)
            after = self._history[seq][2].resolve_group_or_empty(group_id, service)
            updates: Dict[str, Optional[ResolvedValue]] = {}
            for key in sorted(set(before) | set(after)):
                old_value = before.get(key)
                new_value = after.get(key)
                if old_value != new_value:  # 已包含“提供者变化”判定
                    updates[key] = new_value
            if updates:
                changes.append(
                    Change(
                        seq=seq,
                        commit_id=self._history[seq][1],
                        updates=updates,
                    )
                )
        return tuple(changes)

    def _check_cursor(self, cursor: object) -> None:
        if isinstance(cursor, bool) or not isinstance(cursor, int):
            raise StaleCursor("cursor 必须是整数")
        if cursor < 0 or cursor > self.head:
            raise StaleCursor(f"cursor={cursor} 超出范围 0..{self.head}")

    def _get_subscriber(self, subscription_id: str) -> _Subscriber:
        if not isinstance(subscription_id, str) or not subscription_id:
            raise InvalidSubscriptionId("subscription_id 必须是非空字符串")
        sub = self._subscribers.get(subscription_id)
        if sub is None:
            raise UnknownSubscription(f"未知订阅 id：{subscription_id!r}")
        return sub
