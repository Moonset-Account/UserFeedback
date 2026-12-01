"""领域模型：号段、保留位、校验规则、号码规划与输入记录。

本模块只描述数据形状与静态校验，不涉及分配算法。所有输入均为普通
数据类型或不可变数据类，便于以合成数据直接构造。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Segment:
    """外发号段。

    prefix 为固定前缀数字串；length 为本号段生成号码的总长度。同一
    :class:`NumberPlan` 内置各号段长度必须一致，前缀之间不得互相嵌套。
    """

    code: str
    prefix: str
    length: int


@dataclass(frozen=True)
class ReservedDigit:
    """保留位：position 处的字符必须等于 digit（0 基位置）。"""

    position: int
    digit: str


@dataclass(frozen=True)
class ChecksumRule:
    """带权校验位规则。

    计算方式（与进制无关的通用形式）：

        weighted = sum(weights[i] * value(character[positions[i]]))
        check_value = weighted % modulus
        check_character = alphabet[check_value]

    - ``positions`` 为参与加权的字符位置（0 基，可重复，按权重对应）。
    - ``alphabet`` 为校验字符表，默认 ``"0123456789"``；表长须等于
      ``modulus``，字符在表中的下标即其数值。
    - 被校验字符也必须在 alphabet 中，否则视为非法字符。
    - ``check_position`` 为校验位写入位置，一条规则可引用另一条规则
      已写出的校验位（通过依赖拓扑序决定计算顺序），但禁止循环依赖。
    """

    name: str
    check_position: int
    weights: tuple[int, ...]
    positions: tuple[int, ...]
    modulus: int
    alphabet: str = "0123456789"

    def __post_init__(self) -> None:
        if len(self.weights) != len(self.positions):
            raise ValueError(
                f"校验规则 {self.name!r} 的 weights 与 positions 长度必须一致"
            )
        if len(self.weights) == 0:
            raise ValueError(f"校验规则 {self.name!r} 至少需要一个加权位置")
        if self.modulus <= 0:
            raise ValueError(f"校验规则 {self.name!r} 的 modulus 必须为正整数")
        if len(self.alphabet) != self.modulus:
            raise ValueError(
                f"校验规则 {self.name!r} 的 alphabet 长度须等于 modulus={self.modulus}"
            )
        if len(set(self.alphabet)) != len(self.alphabet):
            raise ValueError(f"校验规则 {self.name!r} 的 alphabet 存在重复字符")
        if self.check_position < 0:
            raise ValueError(f"校验规则 {self.name!r} 的 check_position 非法")


@dataclass(frozen=True)
class NumberPlan:
    """完整的号码结构规划：长度、号段、保留位、两组校验规则。"""

    length: int
    segments: tuple[Segment, ...]
    reserved: tuple[ReservedDigit, ...] = ()
    checksum_rules: tuple[ChecksumRule, ...] = ()

    def __post_init__(self) -> None:
        if self.length <= 0:
            raise ValueError("号码长度必须为正整数")
        if not self.segments:
            raise ValueError("至少需要一个外发号段")
        codes = [s.code for s in self.segments]
        if len(set(codes)) != len(codes):
            raise ValueError("号段 code 不可重复")
        prefixes: list[str] = []
        for seg in self.segments:
            if seg.length != self.length:
                raise ValueError(
                    f"号段 {seg.code!r} 长度 {seg.length} 与规划长度 {self.length} 不一致"
                )
            if not seg.prefix.isdigit() or len(seg.prefix) >= self.length:
                raise ValueError(f"号段 {seg.code!r} 的前缀必须是短于总长度的数字串")
            for other in prefixes:
                if seg.prefix.startswith(other) or other.startswith(seg.prefix):
                    raise ValueError(
                        f"号段前缀 {seg.prefix!r} 与 {other!r} 互相嵌套，无法唯一识别"
                    )
            prefixes.append(seg.prefix)
        reserved_positions: set[int] = set()
        for rd in self.reserved:
            if not (0 <= rd.position < self.length):
                raise ValueError(f"保留位位置 {rd.position} 超出号码长度范围")
            if rd.position in reserved_positions:
                raise ValueError(f"保留位位置 {rd.position} 重复定义")
            reserved_positions.add(rd.position)
            if not rd.digit.isdigit() or len(rd.digit) != 1:
                raise ValueError(f"保留位 {rd.position} 的 digit 必须是单个数字")
        check_positions: set[int] = set()
        for rule in self.checksum_rules:
            if not (0 <= rule.check_position < self.length):
                raise ValueError(
                    f"校验规则 {rule.name!r} 的校验位位置超出号码长度范围"
                )
            if rule.check_position in check_positions:
                raise ValueError(
                    f"校验位位置 {rule.check_position} 被多条规则占用"
                )
            check_positions.add(rule.check_position)
            if rule.check_position in reserved_positions:
                raise ValueError(
                    f"位置 {rule.check_position} 同时是保留位与校验位"
                )
            for pos in rule.positions:
                if not (0 <= pos < self.length):
                    raise ValueError(
                        f"校验规则 {rule.name!r} 引用的位置 {pos} 超出范围"
                    )
            for ch in rule.alphabet:
                if not ch.isdigit() and not ch.isalpha():
                    raise ValueError(
                        f"校验规则 {rule.name!r} 的 alphabet 只允许数字或字母"
                    )
        self._rule_order()

    def _rule_order(self) -> tuple[ChecksumRule, ...]:
        """返回校验规则的拓扑计算顺序（被依赖者先算），有环则报错。"""
        by_pos = {r.check_position: r for r in self.checksum_rules}
        visited: dict[str, int] = {}  # 0=访问中 1=完成
        order: list[ChecksumRule] = []

        def visit(rule: ChecksumRule) -> None:
            state = visited.get(rule.name)
            if state == 1:
                return
            if state == 0:
                raise ValueError(f"校验规则存在循环依赖，涉及 {rule.name!r}")
            visited[rule.name] = 0
            for pos in rule.positions:
                dep = by_pos.get(pos)
                if dep is not None and dep.name != rule.name:
                    visit(dep)
            visited[rule.name] = 1
            order.append(rule)

        for rule in self.checksum_rules:
            visit(rule)
        return tuple(order)

    @property
    def rule_order(self) -> tuple[ChecksumRule, ...]:
        return self._rule_order()

    @property
    def check_positions(self) -> frozenset[int]:
        return frozenset(r.check_position for r in self.checksum_rules)

    @property
    def reserved_map(self) -> dict[int, str]:
        return {rd.position: rd.digit for rd in self.reserved}

    @property
    def prefix_map(self) -> dict[str, Segment]:
        return {s.prefix: s for s in self.segments}

    def segment_of(self, number: str) -> Segment | None:
        """按前缀识别号码所属号段；不匹配返回 None。"""
        for seg in self.segments:
            if number.startswith(seg.prefix):
                return seg
        return None


@dataclass(frozen=True)
class TableRecord:
    """关联表中的一条记录：某张表中的某个内部稳定编号。"""

    table: str
    person_id: str


@dataclass(frozen=True)
class Checkout:
    """历史已签出的假名。

    active=True 表示该假名仍被占用（本批任何人都不可再用）；
    active=False 表示已归还，仅作为历史记录，不再阻塞分配。
    """

    person_id: str
    pseudonym: str
    active: bool = True


@dataclass(frozen=True)
class AssignmentRequest:
    """一次去标识分配的完整输入。"""

    records: tuple[TableRecord, ...]
    plan: NumberPlan
    allowed_segments: dict[str, tuple[str, ...]] = field(default_factory=dict)
    checkouts: tuple[Checkout, ...] = ()
    cochange_groups: tuple[frozenset[str], ...] = ()
    internal_samples: frozenset[str] = frozenset()
    candidate_cap: int = 1_000_000
