"""领域模型：证书、信任根、额度、核验结果。

所有对象均为不可变数据对象，便于测试与复现。策略标识使用普通字符串，
通配策略固定为 :data:`ANY_POLICY`，与具体机构业务策略 OID 风格的字符串
（例如 ``"1.2.3.4.1"`` 或业务编码 ``"BANK-VPN"``）互不混淆。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import FrozenSet, Optional, Sequence, Tuple

#: 通配策略标识（对应 X.500 anyPolicy）。
ANY_POLICY = "2.5.29.32.0"


class Status(str, Enum):
    """整条核验请求的总体状态。"""

    #: 至少有一项客户端要求的资格被策略链认可。
    QUALIFIED = "qualified"
    #: 不存在任何完整候选链：图中缺少签发关系所需的中间凭证。
    MISSING_INTERMEDIATE = "missing_intermediate"
    #: 候选链存在，但没有任何一条链能认可所要求的资格。
    NOT_QUALIFIED = "not_qualified"


class Reason(str, Enum):
    """单条候选链（或单根策略分支）终止/失败的原因。"""

    #: 缺少继续向上（向根方向）签发所需的中间凭证。
    MISSING_INTERMEDIATE = "missing_intermediate"
    #: 本可沿策略映射继续，但跨机构映射额度已耗尽，映射被抑制。
    MAPPING_SUPPRESSED = "mapping_suppressed"
    #: 通配策略额度耗尽，anyPolicy 不再能承担显式策略。
    ANY_POLICY_INHIBITED = "any_policy_inhibited"
    #: 显式策略宽限层数耗尽，而该层没有可接受的显式策略。
    EXPLICIT_POLICY_REQUIRED = "explicit_policy_required"
    #: 策略集合无法衔接（映射目标未被下一张证书列明等），明确无资格。
    POLICY_MISMATCH = "policy_mismatch"
    #: 终点策略无法映射回客户端要求的根端资格，明确无资格。
    LEAF_MISMATCH = "leaf_mismatch"
    #: 输入不合法。
    INVALID_INPUT = "invalid_input"


def _non_negative_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} 必须是非负整数，得到 {type(value).__name__}")
    if value < 0:
        raise ValueError(f"{name} 必须是非负整数，得到 {value}")
    return value


@dataclass(frozen=True)
class PolicyConstraints:
    """单张证书自带的策略约束（只能收紧、不能放松额度）。

    三个字段均为 ``None`` 表示该证书不约束对应额度；给出非负整数时，
    对应额度在进入该层时取 ``min(当前额度, 证书值)``。
    """

    inhibit_any_policy: Optional[int] = None
    inhibit_policy_mapping: Optional[int] = None
    require_explicit_policy: Optional[int] = None

    def __post_init__(self) -> None:
        for fname in (
            "inhibit_any_policy",
            "inhibit_policy_mapping",
            "require_explicit_policy",
        ):
            value = getattr(self, fname)
            if value is not None:
                _non_negative_int(value, fname)


@dataclass(frozen=True)
class Budgets:
    """三种非负深度额度（从信任根处独立初始化）。

    语义统一为“剩余可承受的普通下级层数”：

    * ``any_policy``：通配策略还能在多少个普通下级层内承担显式策略；
      为 0 时，该层的 anyPolicy 被抑制。
    * ``policy_mapping``：跨机构策略映射还能在多少个普通下级层内生效；
      为 0 时，该层的映射被抑制。
    * ``explicit_grace``：还允许多少个普通下级层暂缺显式策略；为 0 时，
      该层必须列明可接受的显式策略，否则该分支无资格。

    每个普通下级层消耗一层（三个额度各减 1，下限为 0）；
    自签（自命名 self-issued）密钥接替层不消耗额度，只能通过证书自带的
    :class:`PolicyConstraints` 收紧额度。
    """

    any_policy: int
    policy_mapping: int
    explicit_grace: int

    def __post_init__(self) -> None:
        _non_negative_int(self.any_policy, "any_policy")
        _non_negative_int(self.policy_mapping, "policy_mapping")
        _non_negative_int(self.explicit_grace, "explicit_grace")

    def tighten(self, constraints: Optional[PolicyConstraints]) -> "Budgets":
        """应用一张证书的约束（取 min），不改变原对象。"""
        if constraints is None:
            return self
        return Budgets(
            any_policy=(
                self.any_policy
                if constraints.inhibit_any_policy is None
                else min(self.any_policy, constraints.inhibit_any_policy)
            ),
            policy_mapping=(
                self.policy_mapping
                if constraints.inhibit_policy_mapping is None
                else min(self.policy_mapping, constraints.inhibit_policy_mapping)
            ),
            explicit_grace=(
                self.explicit_grace
                if constraints.require_explicit_policy is None
                else min(self.explicit_grace, constraints.require_explicit_policy)
            ),
        )

    def consume_layer(self) -> "Budgets":
        """普通下级层消耗一层（自签层不得调用本方法）。"""
        return Budgets(
            any_policy=max(0, self.any_policy - 1),
            policy_mapping=max(0, self.policy_mapping - 1),
            explicit_grace=max(0, self.explicit_grace - 1),
        )


@dataclass(frozen=True)
class Cert:
    """一张已通过签名核验的证书（策略视角）。

    :param cert_id: 图内唯一标识。
    :param subject: 本机构名称。
    :param issuer: 签发机构名称（须等于某张证书的 ``subject`` 或信任根名称）。
    :param policies: 本证书列明的策略标识集合，可含 :data:`ANY_POLICY`。
    :param mappings: 允许的跨机构策略映射 ``(签发方策略, 本方策略)`` 序列；
        映射由被签发证书声明，受 ``policy_mapping`` 额度控制。
    :param constraints: 本证书自带的收紧约束。
    :param self_issued: 是否为自命名（subject == issuer）的密钥接替凭证；
        为 ``None`` 时按 ``subject == issuer`` 自动判定。
    """

    cert_id: str
    subject: str
    issuer: str
    policies: FrozenSet[str] = field(default_factory=frozenset)
    mappings: Tuple[Tuple[str, str], ...] = ()
    constraints: Optional[PolicyConstraints] = None
    self_issued: Optional[bool] = None

    def __post_init__(self) -> None:
        if not isinstance(self.cert_id, str) or not self.cert_id:
            raise TypeError("cert_id 必须是非空字符串")
        if not isinstance(self.subject, str) or not self.subject:
            raise TypeError("subject 必须是非空字符串")
        if not isinstance(self.issuer, str) or not self.issuer:
            raise TypeError("issuer 必须是非空字符串")
        if not isinstance(self.policies, frozenset):
            object.__setattr__(self, "policies", frozenset(self.policies))
        for p in self.policies:
            if not isinstance(p, str) or not p:
                raise TypeError("policies 中的策略标识必须是非空字符串")
        normalized_mappings = []
        for pair in self.mappings:
            if (
                not isinstance(pair, tuple)
                or len(pair) != 2
                or not all(isinstance(x, str) and x for x in pair)
            ):
                raise TypeError("mappings 必须是 (str, str) 二元组序列")
            normalized_mappings.append((pair[0], pair[1]))
        object.__setattr__(self, "mappings", tuple(normalized_mappings))
        if self.self_issued is None:
            object.__setattr__(self, "self_issued", self.subject == self.issuer)
        elif not isinstance(self.self_issued, bool):
            raise TypeError("self_issued 必须是布尔值或 None")

    @property
    def is_self_issued(self) -> bool:
        return bool(self.self_issued)

    @property
    def has_explicit_policy(self) -> bool:
        """是否列明 anyPolicy 之外的显式策略。"""
        return any(p != ANY_POLICY for p in self.policies)


@dataclass(frozen=True)
class TrustAnchor:
    """指定信任根及其策略集合（每条候选链独立从该集合展开）。"""

    name: str
    policies: FrozenSet[str]

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise TypeError("信任根 name 必须是非空字符串")
        if not isinstance(self.policies, frozenset):
            object.__setattr__(self, "policies", frozenset(self.policies))
        if not self.policies:
            raise ValueError("信任根必须至少声明一个根策略")
        for p in self.policies:
            if not isinstance(p, str) or not p:
                raise TypeError("根策略标识必须是非空字符串")
            if p == ANY_POLICY:
                raise ValueError("信任根策略集合不得使用通配策略，须列明具体资格")


@dataclass(frozen=True)
class PolicyMatch:
    """一次策略衔接的展开记录。"""

    root_policy: str
    previous_policy: str
    matched_policy: str
    via_mapping: Optional[Tuple[str, str]]
    used_wildcard: bool


@dataclass(frozen=True)
class PolicyStep:
    """完整策略链上的一层（对应候选链中的一张非根证书）。"""

    layer: int
    cert_id: str
    subject: str
    issuer: str
    self_issued: bool
    budgets_before: Budgets
    budgets_after: Budgets
    matches: Tuple[PolicyMatch, ...]
    suppressed_mappings: Tuple[Tuple[str, str], ...]
    wildcard_inhibited: bool
    explicit_policy_satisfied: bool


@dataclass(frozen=True)
class QualificationResult:
    """一项可认可资格对应的一条完整策略链。"""

    required_policy: str
    chain: Tuple[str, ...]
    leaf_policy: str
    steps: Tuple[PolicyStep, ...]
    all_required_satisfied_in_this_chain: bool


@dataclass(frozen=True)
class MissingLink:
    """缺失的中间凭证定位信息。"""

    issuer: str
    subject: str
    partial_chain: Tuple[str, ...]


@dataclass(frozen=True)
class VerificationReport:
    """整条核验请求的报告。"""

    status: Status
    qualified: Tuple[QualificationResult, ...]
    required_policies: Tuple[str, ...]
    candidate_chains: Tuple[Tuple[str, ...], ...]
    missing_links: Tuple[MissingLink, ...]
    chain_failures: Tuple[Tuple[Tuple[str, ...], Tuple[Reason, ...]], ...]
    reason: Optional[Reason]

    @property
    def all_satisfied(self) -> bool:
        """客户端要求的全部资格是否都得到认可（可来自不同候选链）。"""
        return {q.required_policy for q in self.qualified} == set(
            self.required_policies
        )

    @property
    def single_chain_covers_all(self) -> bool:
        """是否存在一条候选链同时认可全部要求的资格。"""
        return any(
            q.all_required_satisfied_in_this_chain for q in self.qualified
        )


def dedupe_keep_order(items: Sequence[str]) -> Tuple[str, ...]:
    seen = set()
    out = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return tuple(out)
