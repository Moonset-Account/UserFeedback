"""声明模型:字段、条件约束、消息布局与共同兼容声明。

审计可见的信息只有:
  * 两版的字段声明(名称、偏移、长度、长度单位);
  * 低位有效的补齐规则(取值右对齐,超出字段长度的高位视为补齐并被忽略);
  * 条件字段约束(条件成立时要求必须成立);
  * 哪些字段参与许可判定,以及判定表达式本身。

取值域约定:每个枚举取值不超过 16 位(0..65535)。
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Callable, Dict, Mapping, Optional, Tuple

MAX_VALUE_BITS = 16
MAX_VALUE = (1 << MAX_VALUE_BITS) - 1


class Unit(Enum):
    """字段偏移/长度的单位。"""

    BITS = 1
    BYTES = 8


@dataclass(frozen=True)
class Field:
    """一个字段声明。offset/length 以 unit 为单位;length 为 0 表示零长选段。

    零长选段不覆盖任何物理位,解码值恒为 0(空选段的精确定义)。
    """

    name: str
    offset: int
    length: int
    unit: Unit = Unit.BITS

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("field name must be non-empty")
        if self.offset < 0:
            raise ValueError(f"field {self.name}: offset must be >= 0")
        if self.length < 0:
            raise ValueError(f"field {self.name}: length must be >= 0")

    @property
    def bit_offset(self) -> int:
        return self.offset * self.unit.value

    @property
    def bit_length(self) -> int:
        return self.length * self.unit.value

    @property
    def mask(self) -> int:
        """低位有效:仅低 bit_length 位参与取值。"""
        if self.bit_length == 0:
            return 0
        return (1 << self.bit_length) - 1

    def bit_positions(self) -> range:
        return range(self.bit_offset, self.bit_offset + self.bit_length)


# 谓词/判定均以 {字段名: 取值} 的环境为输入。
Predicate = Callable[[Mapping[str, int]], bool]


@dataclass(frozen=True)
class Constraint:
    """条件字段约束:condition 成立(分支被触发)时 requirement 必须成立。"""

    label: str
    condition: Predicate
    requirement: Predicate


@dataclass
class Layout:
    """一版消息布局。

    decision: 许可判定表达式,输入解码后的字段环境,输出 bool。
    decision_fields: 声明参与许可判定的字段名(审计信息的一部分)。
    constraints: 条件字段约束;许可结论 = 所有约束满足 且 decision 为真。
    """

    name: str
    fields: Tuple[Field, ...]
    decision: Predicate
    decision_fields: Tuple[str, ...] = ()
    constraints: Tuple[Constraint, ...] = ()

    def __post_init__(self) -> None:
        names = [f.name for f in self.fields]
        if len(set(names)) != len(names):
            raise ValueError(f"layout {self.name}: duplicate field names")
        unknown = set(self.decision_fields) - set(names)
        if unknown:
            raise ValueError(
                f"layout {self.name}: decision fields not declared: {sorted(unknown)}"
            )
        used = set()
        for f in self.fields:
            for pos in f.bit_positions():
                if pos in used:
                    raise ValueError(
                        f"layout {self.name}: fields overlap at bit {pos}"
                    )
                used.add(pos)

    def field_by_name(self, name: str) -> Optional[Field]:
        for f in self.fields:
            if f.name == name:
                return f
        return None

    def decode(self, message: int) -> Dict[str, int]:
        """从物理报文(非负整数,位 0 为最低位)解码各字段取值。

        跨字节/跨机器字边界的字段通过任意精度整数位移精确提取;
        零长字段恒解码为 0。
        """
        if message < 0:
            raise ValueError("message must be a non-negative integer")
        env: Dict[str, int] = {}
        for f in self.fields:
            if f.bit_length == 0:
                env[f.name] = 0
            else:
                env[f.name] = (message >> f.bit_offset) & f.mask
        return env


@dataclass
class CompatDecl:
    """共同兼容声明:layout 名 -> 字段名 -> 允许取值集合。

    一条物理报文属于共同兼容范围,当且仅当两版各自解码出的
    所有已声明字段取值都落在对应取值域内。未声明的字段不受限。
    取值按低位有效规则解释:domain 中的值会先按字段长度掩码。
    """

    domains: Mapping[str, Mapping[str, frozenset]]

    def __post_init__(self) -> None:
        norm: Dict[str, Dict[str, frozenset]] = {}
        for layout_name, fmap in self.domains.items():
            nf: Dict[str, frozenset] = {}
            for fname, values in fmap.items():
                vs = frozenset(int(v) for v in values)
                for v in vs:
                    if v < 0 or v > MAX_VALUE:
                        raise ValueError(
                            f"domain {layout_name}.{fname}: value {v} exceeds "
                            f"{MAX_VALUE_BITS} bits"
                        )
                nf[fname] = vs
            norm[layout_name] = nf
        self.domains = norm

    def domain_for(self, layout_name: str, field_name: str) -> Optional[frozenset]:
        return self.domains.get(layout_name, {}).get(field_name)

    def effective_domain(self, layout_name: str, fld: Field) -> Optional[frozenset]:
        """声明域按低位有效规则掩码后的实际取值域;零长字段恒为 {0}。"""
        if fld.bit_length == 0:
            declared = self.domain_for(layout_name, fld.name)
            if declared is None:
                return frozenset({0})
            masked = frozenset(v & fld.mask for v in declared)
            return masked & {0}
        declared = self.domain_for(layout_name, fld.name)
        if declared is None:
            return None
        return frozenset(v & fld.mask for v in declared)
