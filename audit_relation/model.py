"""审计表、线性关系、行对应关系以及证明/报告的数据结构。

公开侧只持有 :class:`PublicTable`（版本、字段顺序、审核编号、每列承诺）；
秘密侧 :class:`SecretTable` 额外持有各列原值与独立盲因子，仅供证明生成方
使用，永远不会进入证明对象或核验 transcript。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

from .errors import SpecError, TableFormatError
from .group import GroupParams
from .pedersen import Pedersen


# ---------------------------------------------------------------------------
# 表与列
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TableHeader:
    """一份审计表的公开表头绑定信息。

    ``field_order`` 是有序字段名元组，其下标即承诺矩阵的列下标；
    挑战 transcript 会逐字绑定该顺序，因此调换字段顺序会使旧证明失效。
    """

    table_id: str
    version: str
    field_order: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.table_id, str) or not self.table_id:
            raise SpecError("table_id 必须是非空字符串")
        if not isinstance(self.version, str) or not self.version:
            raise SpecError("version 必须是非空字符串")
        if (
            not isinstance(self.field_order, tuple)
            or not self.field_order
            or any(not isinstance(name, str) or not name for name in self.field_order)
        ):
            raise SpecError("field_order 必须是非空字符串元组")
        if len(set(self.field_order)) != len(self.field_order):
            raise SpecError("field_order 中存在重复字段名，列顺序无法唯一确定")

    @property
    def column_count(self) -> int:
        return len(self.field_order)


@dataclass(frozen=True)
class PublicTable:
    """核验方可见的审计表：表头 + 每行审核编号 + 每行每列的 Pedersen 承诺。"""

    header: TableHeader
    audit_ids: tuple[str, ...]
    commitments: tuple[tuple[int, ...], ...]

    def __post_init__(self) -> None:
        if not isinstance(self.header, TableHeader):
            raise TableFormatError("header 必须是 TableHeader")
        if not isinstance(self.audit_ids, tuple) or any(
            not isinstance(aid, str) or not aid for aid in self.audit_ids
        ):
            raise TableFormatError("audit_ids 必须是非空字符串元组")
        if not isinstance(self.commitments, tuple):
            raise TableFormatError("commitments 必须是二维元组")
        if len(self.commitments) != len(self.audit_ids):
            raise TableFormatError(
                f"承诺行数 {len(self.commitments)} 与审核编号数 "
                f"{len(self.audit_ids)} 不一致"
            )
        width = self.header.column_count
        for i, row in enumerate(self.commitments):
            if not isinstance(row, tuple) or len(row) != width:
                raise TableFormatError(
                    f"第 {i} 行承诺列数 {len(row) if isinstance(row, tuple) else '?'} "
                    f"与字段顺序列数 {width} 不一致"
                )
            for c in row:
                if isinstance(c, bool) or not isinstance(c, int):
                    raise TableFormatError(f"第 {i} 行存在非整数承诺: {c!r}")

    @property
    def row_count(self) -> int:
        return len(self.audit_ids)


@dataclass(frozen=True)
class SecretTable:
    """证明方持有的审计表秘密开口：原值矩阵与每列独立盲因子矩阵。"""

    header: TableHeader
    audit_ids: tuple[str, ...]
    values: tuple[tuple[int, ...], ...]
    blinds: tuple[tuple[int, ...], ...]

    def __post_init__(self) -> None:
        if not isinstance(self.header, TableHeader):
            raise TableFormatError("header 必须是 TableHeader")
        n = len(self.audit_ids)
        if any(not isinstance(aid, str) or not aid for aid in self.audit_ids):
            raise TableFormatError("audit_ids 必须是非空字符串元组")
        width = self.header.column_count
        for name, matrix in (("values", self.values), ("blinds", self.blinds)):
            if not isinstance(matrix, tuple) or len(matrix) != n:
                raise TableFormatError(f"{name} 行数与审核编号数不一致")
            for i, row in enumerate(matrix):
                if not isinstance(row, tuple) or len(row) != width:
                    raise TableFormatError(f"{name} 第 {i} 行列数与字段顺序不一致")
                for x in row:
                    if isinstance(x, bool) or not isinstance(x, int):
                        raise TableFormatError(f"{name} 第 {i} 行存在非整数")

    def public(self, group: GroupParams) -> PublicTable:
        """用本组参数对每个单元格的 ``(value, blind)`` 生成 Pedersen 承诺。"""
        pedersen = Pedersen(group)
        commitments = tuple(
            tuple(
                pedersen.commit(value, blind)
                for value, blind in zip(value_row, blind_row)
            )
            for value_row, blind_row in zip(self.values, self.blinds)
        )
        return PublicTable(self.header, self.audit_ids, commitments)


def make_secret_table(
    header: TableHeader,
    audit_ids: Sequence[str],
    values: Sequence[Sequence[int]],
    blinds: Optional[Sequence[Sequence[int]]] = None,
    group: Optional[GroupParams] = None,
    rng=None,
) -> SecretTable:
    """构造 :class:`SecretTable`。

    ``blinds`` 缺省时必须提供 ``group``，模块会为**每个列单元格**独立抽取
    盲因子（满足“各列承诺都独立加盲”）。
    """
    audit_tuple = tuple(audit_ids)
    value_tuple = tuple(tuple(int(v) for v in row) for row in values)
    if blinds is None:
        if group is None:
            raise SpecError("未提供 blinds 时必须提供 group 以生成独立盲因子")
        pedersen = Pedersen(group)
        blind_tuple = tuple(
            tuple(pedersen.random_scalar(rng) for _ in range(header.column_count))
            for _ in value_tuple
        )
    else:
        blind_tuple = tuple(tuple(int(r) for r in row) for row in blinds)
    return SecretTable(header, audit_tuple, value_tuple, blind_tuple)


# ---------------------------------------------------------------------------
# 线性关系规格
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Term:
    """甲表线性组合中的一项：``coefficient * field_order[column]``。"""

    column: int
    coefficient: int


@dataclass(frozen=True)
class Relation:
    """题面关系：``Σ a_j * A[col_j] = B[b_column] + constant``（模群阶 q）。

    系数与常数可以是任意整数（包括负数或超过 q 的整数），协议在生成与
    核验两侧都按给定阶 q 规约后再进入 transcript 与群运算。
    """

    a_terms: tuple[Term, ...]
    b_column: int
    constant: int

    def __init__(
        self,
        a_terms: Sequence[Term],
        b_column: int,
        constant: int,
    ) -> None:
        if not isinstance(a_terms, (tuple, list)) or len(a_terms) == 0:
            raise SpecError("Relation.a_terms 至少包含一个 Term")
        object.__setattr__(self, "a_terms", tuple(a_terms))
        object.__setattr__(self, "b_column", b_column)
        object.__setattr__(self, "constant", constant)


@dataclass(frozen=True)
class NormalizedRelation:
    """按群阶 q 规约后的关系（内部使用，保证 transcript 确定性）。"""

    a_terms: tuple[Term, ...]
    b_column: int
    constant: int


# ---------------------------------------------------------------------------
# 行对应关系（同一审核编号可出现多行）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RowEndpoint:
    """一行在某张表中的绑定坐标。

    ``sequence`` 是该审核编号在本表中按行位置出现的序号（从 1 开始），
    与 ``row_index``（整表行下标，从 0 开始）一起消除“同一审核编号多行”
    造成的歧义。
    """

    audit_id: str
    row_index: int
    sequence: int


@dataclass(frozen=True)
class RowLink:
    """甲表一行与乙表一行的逐行对应声明。"""

    a: RowEndpoint
    b: RowEndpoint


def sequence_at(audit_ids: Sequence[str], row_index: int) -> int:
    """返回 ``audit_ids[row_index]`` 在该位置之前（含）的出现序号（1 起）。"""
    aid = audit_ids[row_index]
    return 1 + sum(1 for i in range(row_index) if audit_ids[i] == aid)


def resolve_endpoint(table: Any, row_index: int) -> RowEndpoint:
    """根据表与行下标解析完整的 :class:`RowEndpoint`。"""
    audit_ids = table.audit_ids
    if not isinstance(row_index, int) or isinstance(row_index, bool):
        raise RowBindingError(f"行下标必须是整数，得到 {row_index!r}")
    if not (0 <= row_index < len(audit_ids)):
        raise RowBindingError(
            f"行下标 {row_index} 越界（表共 {len(audit_ids)} 行）"
        )
    aid = audit_ids[row_index]
    return RowEndpoint(audit_id=aid, row_index=row_index,
                       sequence=sequence_at(audit_ids, row_index))


def resolve_link(table_a: Any, table_b: Any, a_row: int, b_row: int) -> RowLink:
    """用两个行下标构造一条解析好的 :class:`RowLink`。"""
    return RowLink(
        a=resolve_endpoint(table_a, a_row),
        b=resolve_endpoint(table_b, b_row),
    )


def resolve_links(
    table_a: Any,
    table_b: Any,
    pairs: Sequence[tuple[int, int]],
) -> tuple[RowLink, ...]:
    """批量把 ``(甲行下标, 乙行下标)`` 对解析为 :class:`RowLink`。"""
    return tuple(resolve_link(table_a, table_b, ai, bi) for ai, bi in pairs)


def links_by_audit_sequence(table_a: Any, table_b: Any) -> tuple[RowLink, ...]:
    """按 ``(审核编号, 出现序号)`` 建立逐行对应。

    对甲表中每个按位置出现的行，配对乙表中同一审核编号的同序号行；
    乙表缺少对应行时抛 :class:`RowBindingError`。乙表多出的同编号行不在
    本次核验范围内（合规方可只核验指定行集）。
    """
    def _groups(audit_ids: Sequence[str]):
        groups: dict[str, list[int]] = {}
        for i, aid in enumerate(audit_ids):
            groups.setdefault(aid, []).append(i)
        return groups

    groups_a = _groups(table_a.audit_ids)
    groups_b = _groups(table_b.audit_ids)
    links: list[RowLink] = []
    for aid, a_indexes in groups_a.items():
        b_indexes = groups_b.get(aid, [])
        for occurrence, ai in enumerate(a_indexes):
            if occurrence >= len(b_indexes):
                raise RowBindingError(
                    f"乙表中审核编号 {aid!r} 只有 {len(b_indexes)} 行，"
                    f"无法逐行对应甲表的第 {occurrence + 1} 行（甲表下标 {ai}）"
                )
            links.append(resolve_link(table_a, table_b, ai, b_indexes[occurrence]))
    # 保持甲表行位置顺序，便于报告与证明行对齐。
    links.sort(key=lambda link: link.a.row_index)
    return tuple(links)


# ---------------------------------------------------------------------------
# 证明与核验报告
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RowProof:
    """单行的 Schnorr 盲因子差知识证明（Fiat-Shamir 非交互形式）。

    - ``context_digest``：绑定两表版本/字段顺序/系数/常数/群参数/行链接的
      上下文摘要（十六进制）；
    - ``challenge``：由完整 transcript（含随机数承诺 ``nonce``）派生的挑战 e；
    - ``nonce``：``T = h^k``；
    - ``response``：``s = k + e*R mod q``，其中 R 是盲因子差。

    证明对象不含任何列值或盲因子。
    """

    context_digest: str
    challenge: int
    nonce: int
    response: int


@dataclass(frozen=True)
class RelationProof:
    """一组行的线性关系证明；``rows[i]`` 对应 ``links[i]``。"""

    links: tuple[RowLink, ...]
    rows: tuple[RowProof, ...]


# 核验结果代码（稳定的公开错误码，便于调用方程序化处理）。
OK = "OK"
ROW_INDEX_OUT_OF_RANGE = "ROW_INDEX_OUT_OF_RANGE"
LINK_METADATA_MISMATCH = "LINK_METADATA_MISMATCH"
AUDIT_SEQUENCE_MISMATCH = "AUDIT_SEQUENCE_MISMATCH"
AUDIT_ID_MISMATCH = "AUDIT_ID_MISMATCH"
DUPLICATE_ROW_BINDING = "DUPLICATE_ROW_BINDING"
CONTEXT_MISMATCH = "CONTEXT_MISMATCH"
PROOF_MALFORMED = "PROOF_MALFORMED"
PROOF_INVALID = "PROOF_INVALID"
PROOF_COUNT_MISMATCH = "PROOF_COUNT_MISMATCH"

# 绑定类错误的报告优先级（数字越小越优先作为该行的主错误码）。
BINDING_CODE_PRIORITY: tuple[str, ...] = (
    ROW_INDEX_OUT_OF_RANGE,
    LINK_METADATA_MISMATCH,
    AUDIT_SEQUENCE_MISMATCH,
    AUDIT_ID_MISMATCH,
    DUPLICATE_ROW_BINDING,
)


@dataclass(frozen=True)
class RowResult:
    """单行核验结果，包含分层检查位与人类可读的中文明细。"""

    position: int
    code: str
    ok: bool
    binding_ok: bool
    context_ok: bool
    equation_ok: Optional[bool]
    a_row: Optional[int]
    b_row: Optional[int]
    audit_a: Optional[str]
    audit_b: Optional[str]
    detail: str


@dataclass(frozen=True)
class VerificationReport:
    """整批行的核验报告；``ok`` 为所有行全部通过时才为真。"""

    ok: bool
    results: tuple[RowResult, ...]
    global_errors: tuple[str, ...] = field(default_factory=tuple)

    @property
    def failed_rows(self) -> tuple[RowResult, ...]:
        return tuple(r for r in self.results if not r.ok)

    def codes(self) -> list[str]:
        return [r.code for r in self.results]

    def summary(self) -> str:
        if self.ok:
            return f"核验通过：{len(self.results)} 行全部满足线性关系且盲因子差证明有效。"
        lines = [f"核验未通过：{len(self.failed_rows)}/{len(self.results)} 行失败。"]
        for result in self.failed_rows:
            lines.append(f"  - [{result.code}] {result.detail}")
        for error in self.global_errors:
            lines.append(f"  - [GLOBAL] {error}")
        return "\n".join(lines)

    def assert_ok(self) -> None:
        """全部通过时静默返回；否则抛 :class:`ProofVerificationError`。"""
        if not self.ok:
            from .errors import ProofVerificationError

            raise ProofVerificationError(self.summary())
