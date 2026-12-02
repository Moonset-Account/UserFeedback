"""词典表的可导入前缀索引模块（纯标准库，Python 3.11）。

公开 API 概览
--------------
- :func:`normalize_key`
    检索键规范化：先做 Unicode 全大小写折叠（``str.casefold``），再做 NFC。
- :func:`edit_distance`
    按规范化后的 Unicode 码点计算受限 Damerau-Levenshtein 距离：
    插入 / 删除 / 替换 / 相邻换位，每次代价 1。换位只在两个前缀的末两字
    交叉相等时，按 ``dp[i-2][j-2] + 1`` 从两边各截去末两字计入。
- :class:`Row` / :class:`Match` / :class:`Page` / :class:`ResultCursor`
    数据与分页结果。
- :class:`DictionaryIndex`
    词典表索引：前缀 Trie + 共享前缀剪枝搜索（返回实际展开的前缀数）、
    按 ``(距离, 规范化键, 行号)`` 排序、偏移/限量分页、
    写事务整体提交、分页游标固定旧快照（MVCC 式快照隔离）。

事务与游标语义
--------------
* ``with index.transaction() as txn:`` 内的 ``insert`` / ``delete`` 只修改
  事务草稿；上下文正常退出时一次性原子发布新快照（增删整体提交），
  抛异常则草稿丢弃（整体回滚）。
* ``open_cursor(...)`` 在打开瞬间固定当时的不可变快照；之后即使有事务提交，
  已打开游标继续读取原版本的排序结果。

本模块不依赖任何第三方库，也不访问网络或凭据。
"""

from __future__ import annotations

import threading
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Iterable, Iterator, Sequence

__all__ = [
    "DictionaryIndex",
    "ResultCursor",
    "Page",
    "Match",
    "Row",
    "Snapshot",
    "normalize_key",
    "edit_distance",
    "validate_max_distance",
    "DictionaryIndexError",
    "DuplicateRowError",
    "RowNotFoundError",
    "InvalidDistanceError",
]


# ---------------------------------------------------------------------------
# 规范化与距离
# ---------------------------------------------------------------------------

def normalize_key(word: str) -> str:
    """把原词转换为检索键：先 Unicode 大小写折叠，再 NFC 规范化。

    距离与排序都基于返回字符串的 Unicode 码点序列。
    """
    if not isinstance(word, str):
        raise TypeError(f"word must be str, got {type(word).__name__}")
    return unicodedata.normalize("NFC", word.casefold())


def validate_max_distance(max_distance: int) -> int:
    """距离上限只接受 0..3 的整数（布尔值不算整数）。"""
    if isinstance(max_distance, bool) or not isinstance(max_distance, int):
        raise InvalidDistanceError(
            f"max_distance must be an integer in 0..3, got {type(max_distance).__name__!r}"
        )
    if not 0 <= max_distance <= 3:
        raise InvalidDistanceError(
            f"max_distance must be between 0 and 3, got {max_distance}"
        )
    return max_distance


def edit_distance(a: str, b: str) -> int:
    """计算题面定义的编辑距离（码点级，代价均为 1）。

    递推为标准 Damerau-Levenshtein / 最优字符串对齐形式，但换位候选严格
    遵守题面规则：仅当 ``a[:i]`` 与 ``b[:j]`` 两个前缀的末两字交叉相等，
    即 ``a[i-1] == b[j-2]`` 且 ``a[i-2] == b[j-1]`` 时，才允许从两边各截去
    末两字并加 1 代价：``dp[i-2][j-2] + 1``。

    注意：该受限换位规则下，``distance("ca", "abc") == 3``
    （“ca 换位成 ac 再插入 b”这种换位与插入交错的两步脚本不在递推内），
    这正是题面 cap=2 时行 ``abc`` 仍被排除的原因。
    """
    if not isinstance(a, str) or not isinstance(b, str):
        raise TypeError("edit_distance expects str arguments")
    m, n = len(a), len(b)
    if m == 0:
        return n
    if n == 0:
        return m

    dp = [[0] * (n + 1) for _ in range(m + 1)]
    for j in range(n + 1):
        dp[0][j] = j
    for i in range(m + 1):
        dp[i][0] = i

    for i in range(1, m + 1):
        ai = a[i - 1]
        row = dp[i]
        prev_row = dp[i - 1]
        prev2_row = dp[i - 2] if i >= 2 else None
        for j in range(1, n + 1):
            bj = b[j - 1]
            mismatch = 0 if ai == bj else 1
            best = min(
                prev_row[j] + 1,      # 删除 a 的末码点
                row[j - 1] + 1,       # 插入 b 的末码点
                prev_row[j - 1] + mismatch,  # 匹配 / 替换
            )
            if (
                prev2_row is not None
                and j >= 2
                and ai == b[j - 2]   # a 前缀末字 == b 前缀倒数第二字
                and a[i - 2] == bj   # a 前缀倒数第二字 == b 前缀末字
            ):
                transposed = prev2_row[j - 2] + 1
                if transposed < best:
                    best = transposed
            row[j] = best
    return dp[m][n]


def _advance_column(
    query: str,
    new_char: str,
    previous_last_char: str | None,
    col_jm1: Sequence[int],
    col_jm2: Sequence[int] | None,
    j: int,
) -> list[int]:
    """沿 Trie 下降一个码点，计算 DP 的新一列 ``D[:, j]``。

    ``D[i][j]`` 表示 ``query[:i]`` 与当前前缀（长度 ``j``）的距离。
    - ``col_jm1`` = ``D[:, j-1]``（父前缀列）；
    - ``col_jm2`` = ``D[:, j-2]``（祖父前缀列，换位候选需要）；
    - ``previous_last_char`` 是追加 ``new_char`` 之前父前缀的末码点，
      用于题面的交叉相等判定。
    """
    m = len(query)
    cur = [0] * (m + 1)
    cur[0] = j
    for i in range(1, m + 1):
        qi = query[i - 1]
        mismatch = 0 if qi == new_char else 1
        best = min(
            col_jm1[i] + 1,          # D[i][j-1] + 插入/删除
            cur[i - 1] + 1,          # D[i-1][j] + 1
            col_jm1[i - 1] + mismatch,
        )
        if (
            j >= 2
            and i >= 2
            and col_jm2 is not None
            and previous_last_char is not None
            and qi == previous_last_char
            and query[i - 2] == new_char
        ):
            transposed = col_jm2[i - 2] + 1
            if transposed < best:
                best = transposed
        cur[i] = best
    return cur


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

class DictionaryIndexError(Exception):
    """索引模块所有可预期错误的基类。"""


class DuplicateRowError(DictionaryIndexError):
    """行号已存在（行号在表内唯一）。"""


class RowNotFoundError(DictionaryIndexError):
    """待删除 / 访问的行号不存在。"""


class InvalidDistanceError(DictionaryIndexError, ValueError):
    """距离上限不在 0..3 或类型不合法。"""


@dataclass(frozen=True, slots=True)
class Row:
    """词典表的一行：唯一整数行号 + 原词 + 规范化检索键。"""

    row_id: int
    word: str
    key: str

    @classmethod
    def create(cls, row_id: int, word: str) -> "Row":
        if isinstance(row_id, bool) or not isinstance(row_id, int):
            raise TypeError(f"row_id must be int, got {type(row_id).__name__}")
        if not isinstance(word, str):
            raise TypeError(f"word must be str, got {type(word).__name__}")
        return cls(row_id=row_id, word=word, key=normalize_key(word))


@dataclass(frozen=True, slots=True)
class Match:
    """一条命中：行号、原词、规范化键以及到查询键的距离。"""

    row_id: int
    word: str
    key: str
    distance: int

    def as_row(self) -> Row:
        return Row(row_id=self.row_id, word=self.word, key=self.key)


@dataclass(frozen=True, slots=True)
class Page:
    """一次分页结果。``matches`` 已是全局排序后的当前页切片。"""

    matches: tuple[Match, ...]
    offset: int
    limit: int | None
    total: int
    expanded_prefixes: int
    total_prefixes: int
    normalized_query: str
    max_distance: int
    snapshot_version: int
    has_more: bool

    @property
    def row_ids(self) -> list[int]:
        """本页各行的行号（按结果顺序）。"""
        return [m.row_id for m in self.matches]

    @property
    def rows(self) -> list[Row]:
        """本页对应的 :class:`Row` 列表。"""
        return [m.as_row() for m in self.matches]

    def __len__(self) -> int:
        return len(self.matches)


@dataclass(slots=True)
class _TrieNode:
    """前缀 Trie 节点：路径即规范化键的某个前缀。"""

    depth: int
    char: str | None = None
    children: dict[str, "_TrieNode"] = field(default_factory=dict)
    row_ids: list[int] = field(default_factory=list)
    max_key_len: int = 0  # 子树内完整键的最大码点长度（长度剪枝用）


class _Trie:
    __slots__ = ("root", "prefix_count")

    def __init__(self, root: _TrieNode, prefix_count: int) -> None:
        self.root = root
        self.prefix_count = prefix_count


@dataclass(frozen=True, slots=True)
class Snapshot:
    """不可变的表版本：行数据 + 对应前缀 Trie。游标长期持有它即可读旧版本。"""

    version: int
    rows: dict[int, Row]
    trie: _Trie

    @classmethod
    def build(cls, rows: Iterable[Row], version: int) -> "Snapshot":
        row_map: dict[int, Row] = {}
        for row in rows:
            if row.row_id in row_map:
                raise DuplicateRowError(f"duplicate row_id: {row.row_id}")
            row_map[row.row_id] = row

        root = _TrieNode(depth=0)
        prefix_count = 1  # 根前缀 ""
        for row in sorted(row_map.values(), key=lambda r: r.row_id):
            node = root
            node.max_key_len = max(node.max_key_len, len(row.key))
            for ch in row.key:
                child = node.children.get(ch)
                if child is None:
                    child = _TrieNode(depth=node.depth + 1, char=ch)
                    node.children[ch] = child
                    prefix_count += 1
                node = child
                node.max_key_len = max(node.max_key_len, len(row.key))
            node.row_ids.append(row.row_id)
        return cls(version=version, rows=row_map, trie=_Trie(root, prefix_count))

    def run_search(self, query: str, max_distance: int) -> "_SearchOutcome":
        """在本快照的 Trie 上做共享前缀搜索，返回全部排序命中与展开计数。"""
        q = normalize_key(query)
        cap = validate_max_distance(max_distance)
        m = len(q)

        root = self.trie.root
        # 栈帧：(节点, 当前前缀, D[:,depth] 列, D[:,depth-1] 列, depth)
        col0 = list(range(m + 1))  # D[i][0] = i
        stack: list[tuple[_TrieNode, str, list[int], list[int] | None, int]] = [
            (root, "", col0, None, 0)
        ]

        expanded_prefixes = 0
        matches: list[Match] = []

        while stack:
            node, prefix, col, prev_col, depth = stack.pop()
            # 该前缀被实际展开（DP 列已计算并进入处理）。
            expanded_prefixes += 1

            if node.row_ids:
                distance = col[m]  # 终端前缀即完整规范化键，末格即精确距离
                if distance <= cap:
                    for rid in node.row_ids:
                        row = self.rows[rid]
                        matches.append(
                            Match(
                                row_id=rid,
                                word=row.word,
                                key=row.key,
                                distance=distance,
                            )
                        )

            for ch, child in node.children.items():
                new_depth = depth + 1
                child_col = _advance_column(
                    q,
                    ch,
                    prefix[-1] if prefix else None,
                    col,
                    prev_col,
                    new_depth,
                )

                # 剪枝 1（长度下界）：距离至少为码点长度差。
                if child.depth > m + cap or child.max_key_len < m - cap:
                    continue

                # 剪枝 2（DP 前沿下界，含换位跨列的保守处理）：
                # 若子树内存在 D(q,k)<=cap 的键，取一条最短路；码点列每步
                # 至多前进 2（换位边跨两列），路径必经过 child 列(d) 或其父
                # 列(d-1) 上的某个格，且该格 DP 值 <= cap。故两列最小值都
                # 大于 cap 时，整支不可能命中，可跳过。
                if min(child_col) > cap and min(col) > cap:
                    continue

                stack.append(
                    (child, prefix + ch, child_col, col, new_depth)
                )

        matches.sort(key=lambda mt: (mt.distance, mt.key, mt.row_id))
        return _SearchOutcome(
            matches=tuple(matches),
            expanded_prefixes=expanded_prefixes,
            total_prefixes=self.trie.prefix_count,
            normalized_query=q,
            max_distance=cap,
            snapshot_version=self.version,
        )


@dataclass(frozen=True, slots=True)
class _SearchOutcome:
    matches: tuple[Match, ...]
    expanded_prefixes: int
    total_prefixes: int
    normalized_query: str
    max_distance: int
    snapshot_version: int

    def page(self, *, limit: int | None, offset: int) -> Page:
        if offset < 0:
            raise ValueError("offset must be >= 0")
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
            raise ValueError("limit must be a positive int or None")
        total = len(self.matches)
        end = total if limit is None else min(offset + limit, total)
        batch = self.matches[offset:end]
        return Page(
            matches=batch,
            offset=offset,
            limit=limit,
            total=total,
            expanded_prefixes=self.expanded_prefixes,
            total_prefixes=self.total_prefixes,
            normalized_query=self.normalized_query,
            max_distance=self.max_distance,
            snapshot_version=self.snapshot_version,
            has_more=end < total,
        )


# ---------------------------------------------------------------------------
# 分页游标（固定快照）
# ---------------------------------------------------------------------------

class ResultCursor:
    """已打开的分页游标：打开时固定快照并一次性完成前缀搜索与全局排序。

    之后无论索引是否提交新事务，``next_page`` 都只读取打开时的原版本。
    """

    def __init__(
        self,
        snapshot: Snapshot,
        query: str,
        max_distance: int,
        page_size: int = 20,
    ) -> None:
        if isinstance(page_size, bool) or not isinstance(page_size, int) or page_size < 1:
            raise ValueError("page_size must be a positive int")
        self._snapshot = snapshot
        self._page_size = page_size
        outcome = snapshot.run_search(query, max_distance)
        self._matches: tuple[Match, ...] = outcome.matches
        self.normalized_query = outcome.normalized_query
        self.max_distance = outcome.max_distance
        self.expanded_prefixes = outcome.expanded_prefixes
        self.total_prefixes = outcome.total_prefixes
        self.snapshot_version = outcome.snapshot_version
        self._offset = 0
        self._closed = False

    @property
    def page_size(self) -> int:
        return self._page_size

    @property
    def total(self) -> int:
        """原版本中命中的总行数。"""
        return len(self._matches)

    @property
    def offset(self) -> int:
        """下一页起始偏移。"""
        return self._offset

    @property
    def exhausted(self) -> bool:
        return self._offset >= len(self._matches)

    @property
    def closed(self) -> bool:
        return self._closed

    def next_page(self) -> Page:
        """返回下一页；结果耗尽后返回空页（``has_more=False``）。"""
        if self._closed:
            raise DictionaryIndexError("cursor is closed")
        start = self._offset
        end = min(start + self._page_size, len(self._matches))
        batch = self._matches[start:end]
        self._offset = end
        return Page(
            matches=batch,
            offset=start,
            limit=self._page_size,
            total=len(self._matches),
            expanded_prefixes=self.expanded_prefixes,
            total_prefixes=self.total_prefixes,
            normalized_query=self.normalized_query,
            max_distance=self.max_distance,
            snapshot_version=self.snapshot_version,
            has_more=end < len(self._matches),
        )

    def iter_pages(self) -> Iterator[Page]:
        while not self.exhausted:
            yield self.next_page()

    def fetch_all(self) -> list[Match]:
        """读取游标对应原版本的全部命中（不推进分页偏移也可直接取全量）。"""
        return list(self._matches)

    def close(self) -> None:
        self._closed = True


# ---------------------------------------------------------------------------
# 写事务
# ---------------------------------------------------------------------------

class Transaction:
    """一个写事务的草稿：增删先落在副本上，提交时原子发布新快照。"""

    def __init__(self, index: "DictionaryIndex", base: Snapshot) -> None:
        self._index = index
        self._base_version = base.version
        self._rows: dict[int, Row] = dict(base.rows)
        self._committed = False
        self._rolled_back = False

    @property
    def base_version(self) -> int:
        return self._base_version

    @property
    def committed(self) -> bool:
        return self._committed

    @property
    def rolled_back(self) -> bool:
        return self._rolled_back

    def insert(self, row_id: int, word: str) -> Row:
        """在事务草稿中插入一行；行号与基线/草稿中已有行冲突则报错。"""
        if self._committed or self._rolled_back:
            raise DictionaryIndexError("transaction is already finished")
        row = Row.create(row_id, word)
        if row_id in self._rows:
            raise DuplicateRowError(f"row_id {row_id} already exists")
        self._rows[row_id] = row
        return row

    def delete(self, row_id: int) -> Row:
        """在事务草稿中删除一行；行号不存在则报错。"""
        if self._committed or self._rolled_back:
            raise DictionaryIndexError("transaction is already finished")
        if row_id not in self._rows:
            raise RowNotFoundError(f"row_id {row_id} not found")
        return self._rows.pop(row_id)

    def get(self, row_id: int) -> Row:
        if row_id not in self._rows:
            raise RowNotFoundError(f"row_id {row_id} not found")
        return self._rows[row_id]

    def commit(self) -> Snapshot:
        """把草稿整体发布为新的不可变快照（增删原子可见）。"""
        if self._committed:
            return self._index._snapshot  # 幂等：已提交则返回当前快照
        if self._rolled_back:
            raise DictionaryIndexError("transaction has been rolled back")
        snapshot = Snapshot.build(self._rows.values(), version=self._base_version + 1)
        self._index._publish(snapshot)
        self._committed = True
        return snapshot

    def rollback(self) -> None:
        """丢弃草稿；之后事务不可再用。"""
        if self._committed:
            raise DictionaryIndexError("cannot rollback a committed transaction")
        self._rolled_back = True

    # 上下文管理器支持（也可直接配合 index.transaction() 使用）
    def __enter__(self) -> "Transaction":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc_type is None and not self._committed and not self._rolled_back:
            self.commit()
        elif exc_type is not None and not self._committed and not self._rolled_back:
            self.rollback()
        return False  # 不吞异常


# ---------------------------------------------------------------------------
# 索引主体
# ---------------------------------------------------------------------------

class DictionaryIndex:
    """词典表的前缀索引。

    用法::

        index = DictionaryIndex([(10, "CA"), (20, "ac")])
        page = index.search("ca", 1, limit=2)
        page.row_ids  # [10, 20]
        page.expanded_prefixes  # 实际展开的前缀数

        cursor = index.open_cursor("ca", 1, page_size=2)
        cursor.next_page()
        with index.transaction() as txn:
            txn.delete(30)
            txn.insert(15, "CA")
        cursor.next_page()  # 仍是旧版本
    """

    def __init__(
        self,
        rows: Iterable[Row | tuple[int, str]] | None = None,
        *,
        version: int | None = None,
    ) -> None:
        self._lock = threading.RLock()
        seed: list[Row] = []
        if rows is not None:
            for item in rows:
                if isinstance(item, Row):
                    seed.append(item)
                elif isinstance(item, tuple) and len(item) == 2:
                    seed.append(Row.create(item[0], item[1]))
                else:
                    raise TypeError(
                        "rows must be an iterable of (row_id, word) tuples or Row objects"
                    )
        initial_version = 1 if version is None else version
        self._snapshot = Snapshot.build(seed, version=initial_version)

    # -- 快照与版本 ---------------------------------------------------------

    def _current_snapshot(self) -> Snapshot:
        with self._lock:
            return self._snapshot

    def _publish(self, snapshot: Snapshot) -> None:
        with self._lock:
            self._snapshot = snapshot

    @property
    def version(self) -> int:
        """当前已提交快照版本号（每次提交 +1）。"""
        return self._current_snapshot().version

    @property
    def row_count(self) -> int:
        return len(self._current_snapshot().rows)

    @property
    def prefix_count(self) -> int:
        """当前快照 Trie 的前缀节点总数（含根前缀）。"""
        return self._current_snapshot().trie.prefix_count

    def get_row(self, row_id: int) -> Row:
        snap = self._current_snapshot()
        try:
            return snap.rows[row_id]
        except KeyError:
            raise RowNotFoundError(f"row_id {row_id} not found") from None

    def rows(self) -> list[Row]:
        """当前版本全部行，按行号升序。"""
        snap = self._current_snapshot()
        return [snap.rows[rid] for rid in sorted(snap.rows)]

    # -- 写操作 -------------------------------------------------------------

    @contextmanager
    def transaction(self) -> Iterator[Transaction]:
        """开启一个写事务；退出时无异常则整体提交，有异常则整体回滚。"""
        base = self._current_snapshot()
        txn = Transaction(self, base)
        try:
            yield txn
        except BaseException:
            if not txn.committed and not txn.rolled_back:
                txn.rollback()
            raise
        else:
            if not txn.committed and not txn.rolled_back:
                txn.commit()

    def insert(self, row_id: int, word: str) -> Row:
        """自动提交的单行插入（等价于一个只含插入的事务）。"""
        with self.transaction() as txn:
            return txn.insert(row_id, word)

    def delete(self, row_id: int) -> Row:
        """自动提交的单行删除（等价于一个只含删除的事务）。"""
        with self.transaction() as txn:
            return txn.delete(row_id)

    def replace_all(self, rows: Iterable[Row | tuple[int, str]]) -> Snapshot:
        """用给定行集合整体替换当前表（单事务原子发布），返回新快照。"""
        seed = [
            item if isinstance(item, Row) else Row.create(item[0], item[1])
            for item in rows
        ]
        base = self._current_snapshot()
        snapshot = Snapshot.build(seed, version=base.version + 1)
        self._publish(snapshot)
        return snapshot

    # -- 读操作 -------------------------------------------------------------

    def search(
        self,
        query: str,
        max_distance: int,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> Page:
        """在当前已提交版本上检索，返回排序后的分页结果。

        返回的 :class:`Page` 带有 :attr:`Page.expanded_prefixes`，即本次前缀
        搜索实际展开（计算 DP 列）的 Trie 前缀节点数，可用于核验剪枝效果。
        """
        snap = self._current_snapshot()
        outcome = snap.run_search(query, max_distance)
        return outcome.page(limit=limit, offset=offset)

    def open_cursor(
        self,
        query: str,
        max_distance: int,
        *,
        page_size: int = 20,
    ) -> ResultCursor:
        """打开分页游标；游标固定当前快照，后续提交不影响其读取版本。"""
        snap = self._current_snapshot()
        return ResultCursor(snap, query, max_distance, page_size=page_size)

    def brute_force_search(
        self,
        query: str,
        max_distance: int,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> Page:
        """不经过 Trie 剪枝的全表暴力检索（主要供测试交叉核验）。

        距离直接用 :func:`edit_distance` 逐行计算，排序/分页规则与
        :meth:`search` 完全一致；``expanded_prefixes`` 记为 0。
        """
        q = normalize_key(query)
        cap = validate_max_distance(max_distance)
        snap = self._current_snapshot()
        matches: list[Match] = []
        for rid in sorted(snap.rows):
            row = snap.rows[rid]
            dist = edit_distance(q, row.key)
            if dist <= cap:
                matches.append(Match(rid, row.word, row.key, dist))
        matches.sort(key=lambda mt: (mt.distance, mt.key, mt.row_id))
        outcome = _SearchOutcome(
            matches=tuple(matches),
            expanded_prefixes=0,
            total_prefixes=snap.trie.prefix_count,
            normalized_query=q,
            max_distance=cap,
            snapshot_version=snap.version,
        )
        return outcome.page(limit=limit, offset=offset)
