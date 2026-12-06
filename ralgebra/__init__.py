"""小型正关系代数执行器（袋语义 + 来源溯源）。

支持算子：
    * 投影 Project
    * 袋并 BagUnion
    * 等值连接 EquiJoin（自然连接风格，多键）

输入基表的每一行拥有永久、唯一、单调分配且不复用的整数编号（Row.id）。
值完全相同的两行编号不同，因此是不同的来源。

对每条输出元组，执行器同时给出：
    1. 当前多重度（袋语义下该元组的派生方式总数）；
    2. 全部包含极小来源集合（minimal witnesses，即支撑该元组存在的
       极小基表行编号集合）；
    3. 最小删除集合（minimal hitting sets：任一其中集合被整体删除后，
       该元组会彻底消失，且集合本身关于包含关系极小）。

本模块只包含离线、确定性的本地计算，不访问任何外部系统。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, FrozenSet, Iterable, List, Optional, Sequence, Tuple

__all__ = [
    "Row",
    "Database",
    "Base",
    "Project",
    "BagUnion",
    "EquiJoin",
    "Result",
    "inclusion_minimal",
    "minimal_hitting_sets",
    "TupleT",
]

# 元组统一用值的元组表示（按列顺序）。
TupleT = Tuple[object, ...]


# ---------------------------------------------------------------------------
# 基表行与数据库
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Row:
    """基表中的一行：永久编号 + 按列顺序排列的值。

    `id` 由 Database 在插入时单调分配，删除后该编号不会被复用。
    即使两个 Row 的 values 完全相等，它们的 id 也不同，因而来源不同。
    """

    id: int
    values: TupleT

    def __post_init__(self) -> None:
        # dataclass(frozen=True) 下仍可在构造时规整类型。
        object.__setattr__(self, "values", tuple(self.values))


class Database:
    """命名基表的袋集合，支持单行追加与撤回。

    行编号在整个 Database 范围内单调分配、全局唯一、永不复用。
    """

    def __init__(self, schemas: Optional[Dict[str, Sequence[str]]] = None) -> None:
        # 表名 -> 列名（有序，决定元组的列顺序）
        self._schemas: Dict[str, List[str]] = {}
        # 表名 -> {行编号: Row}
        self._tables: Dict[str, Dict[int, Row]] = {}
        self._next_id: int = 1
        if schemas:
            for name, cols in schemas.items():
                self.add_relation(name, cols)

    # -- 结构 ---------------------------------------------------------------

    def add_relation(self, name: str, columns: Sequence[str]) -> None:
        if name in self._schemas:
            raise ValueError(f"relation {name!r} already exists")
        cols = list(columns)
        if len(cols) != len(set(cols)):
            raise ValueError(f"duplicate columns in schema for {name!r}: {cols}")
        if not cols:
            raise ValueError(f"relation {name!r} must have at least one column")
        self._schemas[name] = cols
        self._tables[name] = {}

    def schema(self, name: str) -> List[str]:
        return list(self._schemas[name])

    def relation_names(self) -> List[str]:
        return list(self._schemas)

    # -- 变更 ---------------------------------------------------------------

    def insert(self, relation: str, values: Sequence[object]) -> int:
        """追加一行，返回它的永久编号。"""
        if relation not in self._tables:
            raise KeyError(f"unknown relation {relation!r}")
        if len(values) != len(self._schemas[relation]):
            raise ValueError(
                f"row width {len(values)} does not match schema width "
                f"{len(self._schemas[relation])} of {relation!r}"
            )
        rid = self._next_id
        self._next_id += 1
        self._tables[relation][rid] = Row(rid, tuple(values))
        return rid

    def delete(self, relation: str, row_id: int) -> None:
        """按编号撤回一行；重复撤回或编号不存在都会抛出 KeyError。"""
        if relation not in self._tables:
            raise KeyError(f"unknown relation {relation!r}")
        if row_id not in self._tables[relation]:
            raise KeyError(f"row {row_id} not present in relation {relation!r}")
        del self._tables[relation][row_id]

    # -- 查询 ---------------------------------------------------------------

    def rows(self, relation: str) -> List[Row]:
        """返回当前存在的行，按编号升序（顺序只影响展示，不影响语义）。"""
        if relation not in self._tables:
            raise KeyError(f"unknown relation {relation!r}")
        return [self._tables[relation][rid] for rid in sorted(self._tables[relation])]

    def row_ids(self, relation: Optional[str] = None) -> List[int]:
        if relation is not None:
            return [r.id for r in self.rows(relation)]
        ids: List[int] = []
        for name in self._tables:
            ids.extend(self.row_ids(name))
        return sorted(ids)

    def restrict(self, keep: Iterable[int]) -> "Database":
        """构造一个只保留给定编号行的拷贝；编号保持不变。

        主要用于测试中构造「删除若干行之后」的数据库，而不改变原库。
        被删除编号永不复用这一性质在拷贝中同样保留。
        """
        keep_set = set(keep)
        clone = Database()
        clone._schemas = {name: list(cols) for name, cols in self._schemas.items()}
        clone._tables = {name: dict(rows) for name, rows in self._tables.items()}
        for name, rows in clone._tables.items():
            for rid in list(rows):
                if rid not in keep_set:
                    del rows[rid]
        clone._next_id = self._next_id
        return clone


# ---------------------------------------------------------------------------
# 查询计划节点（正关系代数：基表 / 投影 / 袋并 / 等值连接）
# ---------------------------------------------------------------------------


class Node:
    """查询计划节点基类。

    每个节点都能：
      * schema(db)  -> 输出列名；
      * evaluate(db) -> {输出元组: [来源集合, ...]}，列表长度即袋多重度，
        同一来源集合可出现多次（不同派生路径）。
    来源集合统一为 frozenset[int]（基表行编号）。
    """

    def schema(self, db: Database) -> List[str]:  # pragma: no cover - 抽象方法
        raise NotImplementedError

    def evaluate(
        self, db: Database
    ) -> Dict[TupleT, List[FrozenSet[int]]]:  # pragma: no cover
        raise NotImplementedError

    # 便捷入口
    def run(self, db: "Database") -> Dict[TupleT, "Result"]:
        return evaluate(self, db)

    def explain(self, db: "Database", target: Sequence[object]) -> "Result":
        return explain(self, db, target)


class Base(Node):
    """基表扫描。"""

    def __init__(self, relation: str) -> None:
        self.relation = relation

    def schema(self, db: Database) -> List[str]:
        return db.schema(self.relation)

    def evaluate(self, db: Database) -> Dict[TupleT, List[FrozenSet[int]]]:
        out: Dict[TupleT, List[FrozenSet[int]]] = {}
        for row in db.rows(self.relation):
            # 每行各自是一条派生；同值不同编号的行得到不同的来源集合。
            out.setdefault(row.values, []).append(frozenset({row.id}))
        return out


class Project(Node):
    """投影：保留给定列（可重排、可重复指定列），袋语义保留全部派生。"""

    def __init__(self, child: Node, columns: Sequence[str]) -> None:
        if not columns:
            raise ValueError("projection requires at least one column")
        self.child = child
        self.columns = list(columns)

    def schema(self, db: Database) -> List[str]:
        child_schema = self.child.schema(db)
        for col in self.columns:
            if col not in child_schema:
                raise KeyError(f"column {col!r} not found in {child_schema}")
        return list(self.columns)

    def evaluate(self, db: Database) -> Dict[TupleT, List[FrozenSet[int]]]:
        child_schema = self.child.schema(db)
        indexes = [child_schema.index(col) for col in self.columns]
        out: Dict[TupleT, List[FrozenSet[int]]] = {}
        for tup, witnesses in self.child.evaluate(db).items():
            projected = tuple(tup[i] for i in indexes)
            # 投影不改变来源集合，只改变键；重复派生全部保留。
            out.setdefault(projected, []).extend(witnesses)
        return out


class BagUnion(Node):
    """袋并：两侧模式必须相同；多重度相加，来源证据合并。"""

    def __init__(self, left: Node, right: Node) -> None:
        self.left = left
        self.right = right

    def schema(self, db: Database) -> List[str]:
        left_schema = self.left.schema(db)
        right_schema = self.right.schema(db)
        if left_schema != right_schema:
            raise ValueError(
                f"bag union requires equal schemas, got {left_schema} vs "
                f"{right_schema}"
            )
        return list(left_schema)

    def evaluate(self, db: Database) -> Dict[TupleT, List[FrozenSet[int]]]:
        self.schema(db)  # 触发模式校验
        out: Dict[TupleT, List[FrozenSet[int]]] = {}
        for side in (self.left.evaluate(db), self.right.evaluate(db)):
            for tup, witnesses in side.items():
                out.setdefault(tup, []).extend(witnesses)
        return out


class EquiJoin(Node):
    """等值连接：left_keys 与 right_keys 按位置两两相等。

    输出列为左表全部列 + 右表中非连接键的列（右表连接键不重复输出，
    与自然连接一致；需要保留两侧键列时可在计划中自行投影/改名）。
    自连接完全支持：同一基表行可以同时出现在左右两侧；来源集合是
    编号的集合，因此同一行左右各用一次仍只记一个编号——删除该行时
    左右两侧的用途同时失效，这正是集合语义的预期效果。
    """

    def __init__(
        self,
        left: Node,
        right: Node,
        left_keys: Sequence[str],
        right_keys: Optional[Sequence[str]] = None,
    ) -> None:
        if not left_keys:
            raise ValueError("equi-join requires at least one join key")
        self.left = left
        self.right = right
        self.left_keys = list(left_keys)
        self.right_keys = list(right_keys) if right_keys is not None else list(
            left_keys
        )
        if len(self.left_keys) != len(self.right_keys):
            raise ValueError("join key lists must have the same length")

    def schema(self, db: Database) -> List[str]:
        ls = self.left.schema(db)
        rs = self.right.schema(db)
        for key in self.left_keys:
            if key not in ls:
                raise KeyError(f"left join key {key!r} not in {ls}")
        for key in self.right_keys:
            if key not in rs:
                raise KeyError(f"right join key {key!r} not in {rs}")
        # 自然连接风格：左表全部列在前，右表仅保留非右连接键列；
        # 右连接键的值由左连接键代表，不重复输出。单列键自连接时
        # 输出即该键列，不会退化为零列。
        right_keep = [c for c in rs if c not in self.right_keys]
        out = list(ls) + right_keep
        if len(out) != len(set(out)):
            raise ValueError(
                f"join output schema has duplicate columns: {out}; "
                "rename columns in the input plan to disambiguate"
            )
        return out

    def evaluate(self, db: Database) -> Dict[TupleT, List[FrozenSet[int]]]:
        ls = self.left.schema(db)
        rs = self.right.schema(db)
        out_schema = self.schema(db)
        l_idx = [ls.index(k) for k in self.left_keys]
        r_idx = [rs.index(k) for k in self.right_keys]
        right_keep_idx = [i for i, c in enumerate(rs) if c not in self.right_keys]

        left_ev = self.left.evaluate(db)
        right_ev = self.right.evaluate(db)

        # 按连接键分桶（袋：同一键下的全部派生都保留）。
        right_buckets: Dict[TupleT, List[Tuple[TupleT, FrozenSet[int]]]] = {}
        for rtup, rwits in right_ev.items():
            key = tuple(rtup[i] for i in r_idx)
            right_buckets.setdefault(key, []).extend(
                (rtup, w) for w in rwits
            )

        out: Dict[TupleT, List[FrozenSet[int]]] = {}
        for ltup, lwits in left_ev.items():
            key = tuple(ltup[i] for i in l_idx)
            bucket = right_buckets.get(key)
            if not bucket:
                continue
            for lw in lwits:
                for rtup, rw in bucket:
                    # 左元组全部列 + 右元组的非键列；键值取左侧，
                    # 因此同名列不会重复（单键自连接输出仍是该键本身）。
                    merged = tuple(ltup) + tuple(rtup[i] for i in right_keep_idx)
                    assert len(merged) == len(out_schema)
                    # 集合并：自连接中同一行两侧复用只保留一个编号。
                    out.setdefault(merged, []).append(lw | rw)
        return out


# ---------------------------------------------------------------------------
# 结果装配：多重度 / 极小来源集合 / 最小删除集合
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Result:
    """一条输出元组的完整溯源结果。"""

    tuple_value: TupleT
    multiplicity: int
    # 全部包含极小来源集合（witness），按规范化顺序排列。
    minimal_witnesses: Tuple[FrozenSet[int], ...]
    # 全部最小删除集合（极小击中集），按规范化顺序排列。
    minimal_deletions: Tuple[FrozenSet[int], ...]
    # 每个不同来源集合各自的出现次数（派生次数）；多重度等于其值之和。
    # 较大的支持集合即使被更小集合包含，仍会在此处贡献多重度。
    witness_counts: Dict[FrozenSet[int], int]

    def exists(self) -> bool:
        return self.multiplicity > 0


def inclusion_minimal(sets: Iterable[FrozenSet[int]]) -> Tuple[FrozenSet[int], ...]:
    """返回集合族中关于包含关系极小的成员（保持确定性顺序）。"""
    members = sorted(set(sets), key=lambda s: (len(s), sorted(s)))
    minimal: List[FrozenSet[int]] = []
    for candidate in members:
        # members 已按大小升序；只需与已接受的更小/等大集合比较。
        if not any(other < candidate for other in minimal):
            minimal.append(candidate)
    return tuple(minimal)


def minimal_hitting_sets(
    family: Iterable[FrozenSet[int]],
) -> Tuple[FrozenSet[int], ...]:
    """计算集合族的全部极小击中集（超图横贯）。

    击中集 H 与族中每个集合都相交；极小击中集是其中关于包含关系
    极小者。对溯源而言：删除 H 中的全部基表行后，每条派生路径都至少
    损失一个来源，输出元组即彻底消失。

    若族中含空集，则不存在击中集（空 witness 无法被删除破坏），
    返回空元组；若族本身为空，约定返回 (frozenset(),)，即空删除即可。
    """
    members = [s for s in set(family)]
    if not members:
        return (frozenset(),)
    if any(len(s) == 0 for s in members):
        return ()
    # 去掉被包含的大集合不影响击中集的极小性，还能显著剪枝。
    pruned = list(inclusion_minimal(members))

    solutions: List[FrozenSet[int]] = []

    def search(remaining: List[FrozenSet[int]], chosen: FrozenSet[int]) -> None:
        # 已选元素击中的集合先剔除；每次递归都重新计算，保证强制选择
        # 之后被击中的集合不会残留在待处理列表里。
        pending = [s for s in remaining if not (s & chosen)]
        if not pending:
            solutions.append(chosen)
            return
        # 单元素集合是强制选择：任何击中集都必须含它的唯一元素，
        # 先选它可以避免枚举出必然非极小的分支。
        forced = next((s for s in pending if len(s) == 1), None)
        if forced is not None:
            search(remaining, chosen | forced)
            return
        # 任选一个集合，击中它的方式是选取其任一元素；
        # 每个极小击中集必含其中之一，因此分支完备。
        target = min(pending, key=len)
        for element in sorted(target):
            search(remaining, chosen | frozenset({element}))

    search(pruned, frozenset())
    return inclusion_minimal(solutions)


def _build_result(tuple_value: TupleT, raw: List[FrozenSet[int]]) -> Result:
    counts: Dict[FrozenSet[int], int] = {}
    for witness in raw:
        counts[witness] = counts.get(witness, 0) + 1
    ordered_counts = {w: counts[w] for w in sorted(counts, key=lambda s: sorted(s))}
    minimal_witnesses = inclusion_minimal(counts)
    # 只需对极小 witness 族求横贯：任何派生都包含某个极小 witness，
    # 击中全部极小 witness 即击中全部派生路径，反之亦然。
    minimal_deletions = minimal_hitting_sets(minimal_witnesses)
    return Result(
        tuple_value=tuple_value,
        multiplicity=len(raw),
        minimal_witnesses=minimal_witnesses,
        minimal_deletions=minimal_deletions,
        witness_counts=ordered_counts,
    )


def evaluate(node: Node, db: Database) -> Dict[TupleT, Result]:
    """执行计划，返回 {输出元组: Result}（仅含当前存在的元组）。"""
    node.schema(db)  # 先做完整的模式校验
    raw = node.evaluate(db)
    return {
        tup: _build_result(tup, witnesses)
        for tup, witnesses in sorted(raw.items(), key=lambda kv: kv[0])
    }


def explain(node: Node, db: Database, target: Sequence[object]) -> Result:
    """对任一已给结果（或任意元组）复算其来源证据。

    target 不存在时返回 multiplicity=0、证据与删除集合均为空的 Result。
    """
    node.schema(db)
    target_tuple = tuple(target)
    raw = node.evaluate(db)
    if target_tuple not in raw:
        return Result(
            tuple_value=target_tuple,
            multiplicity=0,
            minimal_witnesses=(),
            minimal_deletions=(),
            witness_counts={},
        )
    return _build_result(target_tuple, raw[target_tuple])
