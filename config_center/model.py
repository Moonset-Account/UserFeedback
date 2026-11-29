"""值对象与提交操作。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple

from .errors import (
    InvalidGroupName,
    InvalidMaskTarget,
    InvalidNamespaceName,
    InvalidOverrideTarget,
    InvalidRenameTarget,
    InvalidServiceName,
    InvalidValueType,
)

# 名字规则：非空、首尾无空白、不含空白 / 控制字符，长度上限 128。
_NAME_RE = re.compile(r"^[^\s\x00-\x1f\x7f]+$")
_MAX_NAME_LEN = 128


def _normalize_name(value: object, label: str, exc: type[Exception]) -> str:
    if not isinstance(value, str):
        raise exc(f"{label}必须是字符串，收到 {type(value).__name__}")
    if not value:
        raise exc(f"{label}不能为空")
    if len(value) > _MAX_NAME_LEN:
        raise exc(f"{label}长度不能超过 {_MAX_NAME_LEN}")
    if not _NAME_RE.match(value):
        raise exc(f"{label}不合法：不允许空白或控制字符：{value!r}")
    return value


def normalize_namespace_name(value: object) -> str:
    """校验并返回命名空间名字。"""
    return _normalize_name(value, "命名空间名字", InvalidNamespaceName)


def normalize_service_name(value: object) -> str:
    """校验并返回服务名字。"""
    return _normalize_name(value, "服务名字", InvalidServiceName)


def normalize_group_name(value: object) -> str:
    """校验并返回应用组名字（即它占用的命名空间名）。"""
    return _normalize_name(value, "应用组名字", InvalidGroupName)


class Tier(Enum):
    """三层覆盖的来源层级；rank 越小优先级越低。"""

    GLOBAL = "global"
    NAMESPACE = "namespace"
    SERVICE = "service"

    @property
    def rank(self) -> int:
        return _TIER_RANK[self]


_TIER_RANK = {Tier.GLOBAL: 0, Tier.NAMESPACE: 1, Tier.SERVICE: 2}


@dataclass(frozen=True)
class GroupId:
    """应用组的稳定身份；与组当前名字无关，改名不改变身份。"""

    raw: str

    def __post_init__(self) -> None:
        if not isinstance(self.raw, str) or not self.raw:
            raise InvalidGroupName("组身份必须是非空字符串")

    def __str__(self) -> str:
        return self.raw


@dataclass(frozen=True)
class Ident:
    """一层名字。全局层不携带命名空间 / 服务。

    用 :meth:`global_` / :meth:`namespace` / :meth:`service` 构造，
    避免 "全局层却带服务" 这类不合法组合。
    """

    namespace: Optional[str] = None
    service: Optional[str] = None
    tier: Tier = Tier.GLOBAL

    @classmethod
    def global_(cls) -> "Ident":
        return cls(None, None, Tier.GLOBAL)

    @classmethod
    def namespace(cls, namespace: str) -> "Ident":
        return cls(normalize_namespace_name(namespace), None, Tier.NAMESPACE)

    @classmethod
    def service(cls, namespace: str, service: str) -> "Ident":
        return cls(
            normalize_namespace_name(namespace),
            normalize_service_name(service),
            Tier.SERVICE,
        )

    def __post_init__(self) -> None:
        if not isinstance(self.tier, Tier):
            raise InvalidOverrideTarget(f"未知层级：{self.tier!r}")
        if self.tier is Tier.GLOBAL:
            if self.namespace is not None or self.service is not None:
                raise InvalidOverrideTarget("全局层不能携带命名空间或服务")
        elif self.tier is Tier.NAMESPACE:
            if self.namespace is None or self.service is not None:
                raise InvalidOverrideTarget("命名空间层必须且只能携带命名空间")
        else:
            if self.namespace is None or self.service is None:
                raise InvalidOverrideTarget("服务层必须同时携带命名空间与服务")

    def __str__(self) -> str:
        if self.tier is Tier.GLOBAL:
            return "global"
        if self.tier is Tier.NAMESPACE:
            return f"namespace:{self.namespace}"
        return f"service:{self.namespace}/{self.service}"


@dataclass(frozen=True)
class MaskTarget:
    """显式屏蔽标记。

    ``namespace`` 必填，``service`` 可选：

    * 服务屏蔽 ``(ns, svc)``：隐藏命名空间层与全局层，服务不继承默认值；
    * 命名空间屏蔽 ``(ns, None)``：隐藏全局层，命名空间内未单独覆盖的
      服务都不继承全局默认值。

    屏蔽只影响它自身层以下的回退，本层显式覆盖仍然优先生效。
    """

    namespace: str
    service: Optional[str] = None

    @classmethod
    def for_namespace(cls, namespace: str) -> "MaskTarget":
        return cls(normalize_namespace_name(namespace), None)

    @classmethod
    def for_service(cls, namespace: str, service: str) -> "MaskTarget":
        return cls(normalize_namespace_name(namespace), normalize_service_name(service))

    def __post_init__(self) -> None:
        if not isinstance(self.namespace, str) or not self.namespace:
            raise InvalidMaskTarget("屏蔽目标必须指定命名空间")
        normalize_namespace_name(self.namespace)
        if self.service is not None:
            if not isinstance(self.service, str) or not self.service:
                raise InvalidMaskTarget("服务屏蔽必须指定非空服务名")
            normalize_service_name(self.service)

    def sort_key(self) -> Tuple[int, str, str]:
        return (0 if self.service is None else 1, self.namespace, self.service or "")

    def __str__(self) -> str:
        if self.service is None:
            return f"mask:{self.namespace}/*"
        return f"mask:{self.namespace}/{self.service}"


@dataclass(frozen=True)
class ResolvedValue:
    """某个 key 的生效值与出处。

    ``tier`` / ``namespace`` / ``service`` 描述实际提供该值的覆盖层。
    相等性同时比较 key、值的**类型**、值本身与提供者，因此数值相同但
    提供者变化时两个结果不相等，差量会如实包含该 key。
    """

    key: str
    value: Any
    tier: Tier
    namespace: Optional[str] = None
    service: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.key, str) or not self.key:
            raise InvalidOverrideTarget("key 必须是非空字符串")
        if not isinstance(self.tier, Tier):
            raise InvalidOverrideTarget(f"未知层级：{self.tier!r}")
        Ident(self.namespace, self.service, self.tier)  # 校验三层组合

    @property
    def provider(self) -> Ident:
        """提供者所在的层与路径。"""
        return Ident(self.namespace, self.service, self.tier)

    def is_same_value(self, other: "ResolvedValue") -> bool:
        """只比较值（含类型），忽略提供者。"""
        return (
            self.key == other.key
            and type(self.value) is type(other.value)
            and self.value == other.value
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ResolvedValue):
            return NotImplemented
        return (
            self.key == other.key
            and type(self.value) is type(other.value)
            and self.value == other.value
            and self.tier is other.tier
            and self.namespace == other.namespace
            and self.service == other.service
        )

    def __hash__(self) -> int:
        return hash(
            (
                self.key,
                type(self.value).__name__,
                repr(self.value),
                self.tier,
                self.namespace,
                self.service,
            )
        )

    def __str__(self) -> str:
        return f"{self.provider} -> {self.value!r}"


@dataclass(frozen=True)
class GroupState:
    """应用组在某个时刻的可见状态（稳定身份 + 当前名字）。"""

    group_id: GroupId
    name: str


# ------------------------------------------------------------- 提交操作 --


def validate_value(value: object) -> Any:
    """接受 str / int / float / bool / None；拒绝 NaN 与其它类型。"""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if isinstance(value, float) and value != value:  # NaN
            raise InvalidValueType("值不能是 NaN")
        return value
    if isinstance(value, str):
        return value
    raise InvalidValueType(
        f"值必须是 str / int / float / bool / None，收到 {type(value).__name__}"
    )


def _validate_key(key: object) -> str:
    if not isinstance(key, str) or not key:
        raise InvalidOverrideTarget("key 必须是非空字符串")
    return key


@dataclass(frozen=True)
class CreateGroup:
    """新建应用组，占用一个命名空间名。``group_id`` 省略时自动分配。"""

    name: str
    group_id: Optional[str] = None

    def __post_init__(self) -> None:
        normalize_group_name(self.name)
        if self.group_id is not None:
            if not isinstance(self.group_id, str) or not self.group_id:
                raise InvalidGroupName("group_id 必须是非空字符串")


@dataclass(frozen=True)
class SetOverride:
    """新增 / 修改某个 key 在某一层的覆盖值。"""

    ident: Ident
    key: str
    value: Any

    def __post_init__(self) -> None:
        if not isinstance(self.ident, Ident):
            raise InvalidOverrideTarget("ident 必须是 Ident")
        _validate_key(self.key)
        validate_value(self.value)


@dataclass(frozen=True)
class RemoveOverride:
    """删除某个 key 在某一层的覆盖；删除后按层回退（可能被屏蔽隔离）。"""

    ident: Ident
    key: str

    def __post_init__(self) -> None:
        if not isinstance(self.ident, Ident):
            raise InvalidOverrideTarget("ident 必须是 Ident")
        _validate_key(self.key)


@dataclass(frozen=True)
class AddMask:
    """新增一条显式屏蔽标记；重复添加为幂等操作。"""

    target: MaskTarget

    def __post_init__(self) -> None:
        if not isinstance(self.target, MaskTarget):
            raise InvalidMaskTarget("target 必须是 MaskTarget")


@dataclass(frozen=True)
class RemoveMask:
    """删除一条显式屏蔽标记，使被隔离的默认值重新可见。"""

    target: MaskTarget

    def __post_init__(self) -> None:
        if not isinstance(self.target, MaskTarget):
            raise InvalidMaskTarget("target 必须是 MaskTarget")


@dataclass(frozen=True)
class RenameGroup:
    """一次搬迁：应用组 ``group`` 从 ``old_name`` 改名为 ``new_name``。

    提交内其它路径引用仍写原组身份（``old_name`` 路径）；它们按提交前的
    名字解析到组身份，因此搬迁后自动落在新路径上。``new_name`` 在提交
    开始时必须没有被任何组占用（即使占用者也在本提交迁走），否则拒绝。
    """

    group: GroupId
    old_name: str
    new_name: str

    def __post_init__(self) -> None:
        if not isinstance(self.group, GroupId):
            raise InvalidRenameTarget("group 必须是 GroupId")
        old = normalize_group_name(self.old_name)
        new = normalize_group_name(self.new_name)
        if old == new:
            raise InvalidRenameTarget("搬迁的新旧名字不能相同")

    @property
    def old(self) -> str:
        return normalize_group_name(self.old_name)

    @property
    def new(self) -> str:
        return normalize_group_name(self.new_name)


# ``RenameOp`` 是更贴合题面用词的别名。
RenameOp = RenameGroup


# ------------------------------------------------------------- 提交结果 --


@dataclass(frozen=True)
class CommitResult:
    """一次提交的结果：提交 id、写入历史的序号、提交后的全部组状态。"""

    commit_id: str
    seq: int
    groups: Mapping[GroupId, GroupState] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "groups", MappingProxyType(dict(self.groups)))


@dataclass(frozen=True)
class Change:
    """某个订阅序号上的差量；``updates[key] is None`` 表示该 key 变为缺失。"""

    seq: int
    commit_id: str
    updates: Mapping[str, Optional[ResolvedValue]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "updates", MappingProxyType(dict(self.updates)))

    def __len__(self) -> int:
        return len(self.updates)

    def __bool__(self) -> bool:
        return bool(self.updates)


@dataclass(frozen=True)
class Subscription:
    """订阅句柄：绑定到组身份 + 服务名，因此组改名后仍连续。"""

    subscription_id: str
    group_id: GroupId
    namespace: str
    service: str
    cursor: int
    values: Mapping[str, ResolvedValue] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))


@dataclass(frozen=True)
class PollResult:
    """一次 ``poll`` 的结果。

    ``changes`` 按 seq 升序，只包含有实际变化的提交；``cursor`` 是本次
    返回后应保存的游标；``values`` 是该游标处的完整生效值快照。
    """

    cursor: int
    namespace: str
    service: str
    changes: Tuple[Change, ...] = ()
    values: Mapping[str, ResolvedValue] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "changes", tuple(self.changes))
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))

    @property
    def is_empty(self) -> bool:
        return not self.changes


@dataclass(frozen=True)
class Snapshot:
    """某一历史序号处的整份只读快照。

    ``globals`` / ``namespaces`` / ``services`` 都是 ``key -> ResolvedValue``
    的只读映射，``services`` 以 ``(命名空间, 服务)`` 为键。
    """

    seq: int
    globals: Mapping[str, ResolvedValue] = field(default_factory=dict)
    namespaces: Mapping[str, Mapping[str, ResolvedValue]] = field(default_factory=dict)
    services: Mapping[Tuple[str, str], Mapping[str, ResolvedValue]] = field(
        default_factory=dict
    )
    groups: Mapping[GroupId, GroupState] = field(default_factory=dict)
    masks: Tuple[MaskTarget, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "globals", MappingProxyType(dict(self.globals)))
        object.__setattr__(
            self,
            "namespaces",
            MappingProxyType(
                {ns: MappingProxyType(dict(vals)) for ns, vals in self.namespaces.items()}
            ),
        )
        object.__setattr__(
            self,
            "services",
            MappingProxyType(
                {
                    key: MappingProxyType(dict(vals))
                    for key, vals in self.services.items()
                }
            ),
        )
        object.__setattr__(self, "groups", MappingProxyType(dict(self.groups)))
        object.__setattr__(self, "masks", tuple(self.masks))

    def service(self, namespace: str, service: str) -> Mapping[str, ResolvedValue]:
        """取某服务的生效值，等价于同一 ``seq`` 处的 ``resolve(namespace, service)``。

        即使该服务从未有过服务层覆盖，也会按命名空间层 / 全局层与屏蔽规则算出
        结果；命名空间不存在时返回空映射。
        """
        base = self.namespaces.get(namespace)
        if base is None:
            return MappingProxyType({})

        service_masked = MaskTarget(namespace, service) in self.masks

        merged: Dict[str, ResolvedValue] = {}
        # ``base`` 只含命名空间层与（未被命名空间屏蔽时的）全局层。
        # 服务屏蔽会同时隔离这两层，因此整层丢弃。
        if not service_masked:
            merged.update(base)
        for key, resolved in self.services.get((namespace, service), {}).items():
            merged[key] = resolved
        return MappingProxyType({key: merged[key] for key in sorted(merged)})


# --------------------------------------------------------------------------
# 差量应用工具
# --------------------------------------------------------------------------


def apply_change(
    values: Mapping[str, ResolvedValue], change: Change
) -> Dict[str, ResolvedValue]:
    """把一条差量应用到值映射上，返回新的普通字典。"""
    out: Dict[str, ResolvedValue] = dict(values)
    for key, resolved in change.updates.items():
        if resolved is None:
            out.pop(key, None)
        else:
            out[key] = resolved
    return out


def apply_changes(
    values: Mapping[str, ResolvedValue], changes: Iterable[Change]
) -> Dict[str, ResolvedValue]:
    """按顺序应用多条差量。

    回放不变式：``apply_changes(游标处快照, poll.changes)`` 与在该游标处
    直接读取得到的值映射完全相等（含值与出处）。
    """
    current: Dict[str, ResolvedValue] = dict(values)
    for change in changes:
        current = apply_change(current, change)
    return current
