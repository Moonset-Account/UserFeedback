"""核心数据模型：标量/行、带重数的袋、关系、基表规格与查询输入域。

题面约定（在本模块及求值器中严格执行）：

* 每个基表给出至多 4 个**候选元组**（按给定顺序），每个候选有一个
  ``cap``（最大重数）；一个实例由重数向量 ``k`` 决定，候选 ``i`` 在实例中
  出现 ``k_i`` 份相同行，``0 <= k_i <= cap_i``。
* 两张对照查询树与枚举过程共享同一个 :class:`QueryDomain`，每个向量只构造
  一次实例，两棵树（以及树内对同一表的多次引用）读到的是同一套基表取值。
* ``nullable`` 声明哪些列允许 NULL；候选元组在非可空列上出现 NULL 属于
  规格错误。
* ``unique_keys`` 中的每个键是一组列；SQL 风格唯一约束下，**键中任一列
  为 NULL 的行不参与唯一性冲突**，因此可以存在多份含空键的相同行。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Iterator, Mapping

from bagquery.errors import SpecError

#: 题面合成数据只需要整数、字符串与 NULL（用 ``None`` 表示）。
Scalar = "int | str | None"
#: 一行是按列顺序排列的标量元组；``None`` 即 SQL NULL。
Row = tuple[Any, ...]


def scalar_sort_key(value: Any) -> tuple[int, Any]:
    """让含 ``None`` 与混合类型的行也能确定性排序的键。

    Python 3 中 ``None`` 与 ``int``/``str`` 不能直接比较，这里给每类值
    一个固定的类型次序：NULL < 数值 < 字符串 < 其他。
    """
    if value is None:
        return (0, None)
    if isinstance(value, bool):  # bool 是 int 的子类，单独归到数值组
        return (1, int(value))
    if isinstance(value, (int, float)):
        return (1, float(value))
    if isinstance(value, str):
        return (2, value)
    return (3, repr(value))


def row_sort_key(row: Row) -> tuple[tuple[int, Any], ...]:
    """行的确定性排序键（逐列使用 :func:`scalar_sort_key`）。"""
    return tuple(scalar_sort_key(v) for v in row)


@dataclass(frozen=True)
class DiffEntry:
    """两侧输出袋中某一行的重数差异。"""

    row: Row
    q1_count: int
    q2_count: int

    @property
    def delta(self) -> int:
        """``q1_count - q2_count``，正数表示左侧查询树输出更多。"""
        return self.q1_count - self.q2_count

    def to_dict(self) -> dict[str, Any]:
        return {
            "row": list(self.row),
            "q1_count": self.q1_count,
            "q2_count": self.q2_count,
            "delta": self.delta,
        }


class Bag:
    """袋（多重集）：行元组 -> 非负重数。

    所有“变更”方法都返回新的 :class:`Bag`，因此求值过程中扫描得到的
    基表袋不会被修改，同一实例可被多棵树/多次引用安全共享。
    """

    __slots__ = ("_counts",)

    def __init__(self, counts: Mapping[Row, int] | None = None) -> None:
        self._counts: dict[Row, int] = {}
        if counts:
            for row, count in counts.items():
                count = int(count)
                if count < 0:
                    raise ValueError("Bag 重数不能为负")
                if count > 0:
                    self._counts[tuple(row)] = count

    @classmethod
    def from_rows(cls, rows: Iterable[Row]) -> "Bag":
        """把“展开后的行列表”（相同行重复出现）收成袋。"""
        counts: dict[Row, int] = {}
        for row in rows:
            key = tuple(row)
            counts[key] = counts.get(key, 0) + 1
        return cls(counts)

    def add(self, row: Row, count: int = 1) -> "Bag":
        """返回把 ``row`` 增加 ``count`` 份后的新袋。"""
        count = int(count)
        if count <= 0:
            raise ValueError("add 的重数必须为正")
        key = tuple(row)
        new_counts = dict(self._counts)
        new_counts[key] = new_counts.get(key, 0) + count
        return Bag(new_counts)

    def merge(self, other: "Bag") -> "Bag":
        """袋并（重数相加，对应 SQL ``UNION ALL`` 的袋语义）。"""
        new_counts = dict(self._counts)
        for row, count in other._counts.items():
            new_counts[row] = new_counts.get(row, 0) + count
        return Bag(new_counts)

    __add__ = merge

    def count(self, row: Row) -> int:
        """某一行的当前重数（不存在为 0）。"""
        return self._counts.get(tuple(row), 0)

    def as_dict(self) -> dict[Row, int]:
        """返回底层计数映射的副本。"""
        return dict(self._counts)

    def items(self) -> Iterable[tuple[Row, int]]:
        return self._counts.items()

    def rows(self) -> tuple[Row, ...]:
        return tuple(self._counts.keys())

    def distinct_count(self) -> int:
        """不同行的数量（去重后的行数）。"""
        return len(self._counts)

    def total_count(self) -> int:
        """袋中所有行份的总数（含重复）。"""
        return sum(self._counts.values())

    def diff(self, other: "Bag") -> tuple[DiffEntry, ...]:
        """列出两个袋重数不同的所有行，按行的确定性键排序。"""
        rows = set(self._counts) | set(other._counts)
        entries = [
            DiffEntry(row, self._counts.get(row, 0), other._counts.get(row, 0))
            for row in rows
            if self._counts.get(row, 0) != other._counts.get(row, 0)
        ]
        entries.sort(key=lambda entry: row_sort_key(entry.row))
        return tuple(entries)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Bag):
            return NotImplemented
        return self._counts == other._counts

    def __len__(self) -> int:
        return len(self._counts)

    def __repr__(self) -> str:  # pragma: no cover - 调试辅助
        return f"Bag({self._counts!r})"


@dataclass(frozen=True)
class Relation:
    """一个带列名模式的关系：列名元组 + 袋。"""

    columns: tuple[str, ...]
    bag: Bag


#: 一次枚举构造出的数据库实例：表名 -> 关系。
Instance = dict[str, Relation]


@dataclass(frozen=True)
class Slot:
    """重数向量中的一个槽位：某张表的第 ``candidate_index`` 个候选元组。"""

    table: str
    candidate_index: int
    row: Row
    cap: int

    @property
    def label(self) -> str:
        return f"{self.table}#{self.candidate_index}"


@dataclass(frozen=True)
class TableSpec:
    """一张基表的规格。

    :param name: 表名（在输入域内唯一）。
    :param columns: 列名，非空且唯一。
    :param candidates: 允许的候选元组，1..4 个，每个元数等于列数；
        顺序即题面“给定候选顺序”。
    :param caps: 与 candidates 等长的逐候选最大重数，均为非负整数。
    :param nullable: 允许出现 NULL 的列名集合。
    :param unique_keys: 唯一键列表，每个键是列名元组。
    """

    name: str
    columns: tuple[str, ...]
    candidates: tuple[Row, ...]
    caps: tuple[int, ...]
    nullable: frozenset[str] = frozenset()
    unique_keys: tuple[tuple[str, ...], ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise SpecError("表名必须是非空字符串")

        if not isinstance(self.columns, (tuple, list)):
            raise SpecError(f"表 {self.name!r} 的 columns 必须是序列")
        columns = tuple(self.columns)
        if not columns:
            raise SpecError(f"表 {self.name!r} 至少需要一列")
        if any(not isinstance(c, str) for c in columns):
            raise SpecError(f"表 {self.name!r} 的列名必须都是字符串: {columns!r}")
        if len(set(columns)) != len(columns):
            raise SpecError(f"表 {self.name!r} 的列名重复: {columns!r}")

        if not isinstance(self.candidates, (tuple, list)):
            raise SpecError(f"表 {self.name!r} 的 candidates 必须是序列")
        candidates = tuple(tuple(row) for row in self.candidates)
        if not isinstance(self.caps, (tuple, list)):
            raise SpecError(f"表 {self.name!r} 的 caps 必须是与候选等长的序列")
        caps = tuple(self.caps)
        if not 1 <= len(candidates) <= 4:
            raise SpecError(
                f"表 {self.name!r} 的候选元组数必须在 1..4 之间，实际 {len(candidates)}"
            )
        if len(caps) != len(candidates):
            raise SpecError(
                f"表 {self.name!r} 的 caps 长度 {len(caps)} 与候选数 "
                f"{len(candidates)} 不一致"
            )
        for i, cap in enumerate(caps):
            if isinstance(cap, bool) or not isinstance(cap, int) or cap < 0:
                raise SpecError(
                    f"表 {self.name!r} 第 {i} 个候选的重数上限非法: {cap!r}"
                )

        nullable = frozenset(self.nullable)
        unknown_nullable = nullable.difference(columns)
        if unknown_nullable:
            raise SpecError(
                f"表 {self.name!r} 的 nullable 含未知列: {sorted(unknown_nullable)}"
            )

        keys = tuple(tuple(key) for key in self.unique_keys)
        for key in keys:
            if not key:
                raise SpecError(f"表 {self.name!r} 存在空唯一键")
            unknown = [c for c in key if c not in columns]
            if unknown:
                raise SpecError(
                    f"表 {self.name!r} 唯一键 {key!r} 引用未知列 {unknown}"
                )

        for i, row in enumerate(candidates):
            if len(row) != len(columns):
                raise SpecError(
                    f"表 {self.name!r} 第 {i} 个候选元组 {row!r} 元数 "
                    f"{len(row)} 与列数 {len(columns)} 不一致"
                )
            for col_index, value in enumerate(row):
                if value is None and columns[col_index] not in nullable:
                    raise SpecError(
                        f"表 {self.name!r} 第 {i} 个候选元组在非可空列 "
                        f"{columns[col_index]!r} 上为 NULL；请把该列加入 nullable"
                    )

        object.__setattr__(self, "columns", columns)
        object.__setattr__(self, "candidates", candidates)
        object.__setattr__(self, "caps", caps)
        object.__setattr__(self, "nullable", nullable)
        object.__setattr__(self, "unique_keys", keys)

    @classmethod
    def uniform_cap(
        cls,
        name: str,
        columns: Iterable[str],
        candidates: tuple[Row, ...],
        cap: int = 1,
        nullable: Iterable[str] = (),
        unique_keys: Iterable[tuple[str, ...]] = (),
    ) -> "TableSpec":
        """所有候选共用同一个重数上限时的便捷构造。"""
        return cls(
            name=name,
            columns=tuple(columns),
            candidates=tuple(candidates),
            caps=(int(cap),) * len(candidates),
            nullable=frozenset(nullable),
            unique_keys=tuple(unique_keys),
        )

    def column_index(self, name: str) -> int:
        return self.columns.index(name)


@dataclass(frozen=True)
class QueryDomain:
    """两棵查询树共享的基表输入域（最多 3 张表、每表最多 4 个候选）。"""

    tables: tuple[TableSpec, ...]

    def __post_init__(self) -> None:
        tables = tuple(self.tables)
        if not 1 <= len(tables) <= 3:
            raise SpecError(f"输入域最多包含 3 张表，实际 {len(tables)}")
        names = [t.name for t in tables]
        if len(set(names)) != len(names):
            raise SpecError(f"表名必须唯一，重复: {names}")
        object.__setattr__(self, "tables", tables)

    @property
    def slots(self) -> tuple[Slot, ...]:
        """按“表输入顺序 -> 候选给定顺序”展平的全部重数槽位。"""
        result: list[Slot] = []
        for table in self.tables:
            for i, (row, cap) in enumerate(zip(table.candidates, table.caps)):
                result.append(Slot(table.name, i, row, cap))
        return tuple(result)

    @property
    def slot_labels(self) -> tuple[str, ...]:
        return tuple(slot.label for slot in self.slots)

    def table(self, name: str) -> TableSpec:
        for table in self.tables:
            if table.name == name:
                return table
        raise SpecError(f"输入域中不存在表 {name!r}")

    def caps_vector(self) -> tuple[int, ...]:
        return tuple(slot.cap for slot in self.slots)

    def raw_vector_count(self) -> int:
        """未施加任何约束时的重数向量总数：``prod(cap_i + 1)``。"""
        total = 1
        for cap in self.caps_vector():
            total *= cap + 1
        return total

    def iter_vectors(self) -> Iterator[tuple[int, ...]]:
        """按题面规定顺序枚举全部重数向量。

        次序键为 ``(sum(k_i) 基表总行数, k 向量按槽位顺序的字典序)``，
        即先按总行数从少到多，同一总行数内按候选顺序取字典序最小。
        """
        caps = self.caps_vector()
        n = len(caps)
        current = [0] * n

        def emit_for_sum(total: int) -> Iterator[tuple[int, ...]]:
            def rec(pos: int, remaining: int) -> Iterator[tuple[int, ...]]:
                if pos == n:
                    if remaining == 0:
                        yield tuple(current)
                    return
                max_future = sum(caps[pos + 1 :])
                lower = max(0, remaining - max_future)
                upper = min(caps[pos], remaining)
                for value in range(lower, upper + 1):
                    current[pos] = value
                    yield from rec(pos + 1, remaining - value)
                current[pos] = 0

            yield from rec(0, total)

        for total in range(sum(caps) + 1):
            yield from emit_for_sum(total)

    def vector_label(self, vector: tuple[int, ...]) -> str:
        parts = [f"{label}={value}" for label, value in zip(self.slot_labels, vector)]
        return "(" + ", ".join(parts) + ")"

    def build_instance(self, vector: tuple[int, ...]) -> Instance:
        """按重数向量构造共享实例：同一候选的多份行并入同一个袋。"""
        slots = self.slots
        if len(vector) != len(slots):
            raise SpecError(
                f"重数向量长度 {len(vector)} 与槽位数 {len(slots)} 不一致"
            )
        for slot, value in zip(slots, vector):
            if not isinstance(value, int) or isinstance(value, bool):
                raise SpecError(f"槽位 {slot.label} 的重数不是整数: {value!r}")
            if not 0 <= value <= slot.cap:
                raise SpecError(
                    f"槽位 {slot.label} 的重数 {value} 超出上限 {slot.cap}"
                )

        instance: Instance = {
            table.name: Relation(table.columns, Bag()) for table in self.tables
        }
        for slot, count in zip(slots, vector):
            if count == 0:
                continue
            relation = instance[slot.table]
            instance[slot.table] = Relation(
                relation.columns, relation.bag.add(slot.row, count)
            )
        return instance

    def constraint_problems_for_vector(
        self, vector: tuple[int, ...]
    ) -> tuple[str, ...]:
        """检查向量展开后是否违反唯一约束，返回人类可读的问题列表。

        规则：唯一键所有列均非 NULL 时，相同键的实际行份数（含同一候选
        重复展开与不同候选撞键）之和不得超过 1；键中任一列为 NULL 则不
        参与冲突判定（SQL 风格“允许多行含空键”）。
        """
        if len(vector) != len(self.slots):
            raise SpecError("重数向量长度与槽位数不一致")

        problems: list[str] = []
        offset = 0
        for table in self.tables:
            size = len(table.candidates)
            table_vector = vector[offset : offset + size]
            offset += size

            for key in table.unique_keys:
                indexes = [table.columns.index(column) for column in key]
                key_totals: dict[Row, int] = {}
                for row, multiplicity in zip(table.candidates, table_vector):
                    if multiplicity == 0:
                        continue
                    key_value = tuple(row[i] for i in indexes)
                    if any(value is None for value in key_value):
                        # 含空键：唯一约束不限制，允许多份相同空键行。
                        continue
                    key_totals[key_value] = (
                        key_totals.get(key_value, 0) + multiplicity
                    )
                for key_value, total in sorted(key_totals.items(), key=lambda kv: row_sort_key(kv[0])):
                    if total > 1:
                        problems.append(
                            f"表 {table.name} 的唯一键 {key!r} 上键值 "
                            f"{list(key_value)} 出现 {total} 行，违反唯一约束"
                        )
        return tuple(problems)

    def is_valid_vector(self, vector: tuple[int, ...]) -> bool:
        return not self.constraint_problems_for_vector(vector)
