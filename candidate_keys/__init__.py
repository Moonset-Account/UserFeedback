"""增量候选键（最小唯一列组）发现模块。

核心概念
--------
一张表有 n 个列（n <= 16），每个列组用一个 n 位掩码表示。
对任意两个稳定行号 (r1, r2)，计算它们在哪些列上"值相等"，得到一个
agreement 掩码 A；所有 A 的子掩码列组都被该冲突行对污染（即该列组上
这两行取值相同，因此该列组不能唯一标识行）。

每个列组维护一个当前冲突行对集合 conflicts[mask]：
    该列组唯一  <=>  conflicts[mask] 为空
最小唯一列组  <=>  自身唯一，且删去任意一列后的真子集都不唯一
最小键的冲突证人可直接取自其真子集的冲突集。

前向维护（insert/delete/update）按行对增量增减冲突集；事务保存点则
保存当时的行表深快照，rollback 时恢复行表并整体重建全部冲突集——
因此回滚在结构上不可能保留本次已删除行产生的任何键证据。

空值策略（表级）
----------------
nulls_equal=True  : 两个空值视为相等（参与等值归并）。
nulls_equal=False : 某列上只要有一方为空，该列就不算相等；因此含空的
                    行对只会污染不含这些列的列组——等价于"按本列规则
                    忽略含空的行对"。
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from typing import Any, Iterable, Optional

__all__ = [
    "KeyWitness",
    "CommitResult",
    "CandidateKeyEngine",
]

_MAX_COLUMNS = 16


@dataclass(frozen=True)
class KeyWitness:
    """最小唯一列组的一个冲突证人。

    removed_column 是最小键中被删去的列；row_a / row_b 是在
    "去掉该列后的剩余列组"上取值完全相同的两个稳定行号，
    因而证明该列不可再删。
    """

    key: tuple[int, ...]
    removed_column: int
    row_a: int
    row_b: int


@dataclass(frozen=True)
class CommitResult:
    """一次 commit 后相对上次提交的增量结果。"""

    minimal_keys: tuple[tuple[int, ...], ...]
    appeared: tuple[tuple[int, ...], ...]
    disappeared: tuple[tuple[int, ...], ...]
    witnesses: tuple[KeyWitness, ...]


class CandidateKeyEngine:
    """增量维护全部最小唯一列组的数据库导入器引擎。

    参数
    ----
    column_names:
        列名序列，列数 n 必须满足 1 <= n <= 16。列索引即该序列下标。
    merge_tables:
        每列各自的等值归并表。可按列索引或列名给出，值为
        {原值: 归并值}。未登记的值按自身等值。空值不经过归并表。
    nulls_equal:
        True 时空值之间视为相等；False 时含空的行对在该列上被忽略。
    """

    def __init__(
        self,
        column_names: Iterable[str],
        merge_tables: Optional[dict[Any, dict[Any, Any]]] = None,
        nulls_equal: bool = False,
    ) -> None:
        names = list(column_names)
        if not names:
            raise ValueError("column_names 至少需要一列")
        if len(names) > _MAX_COLUMNS:
            raise ValueError(f"列数最多为 {_MAX_COLUMNS}，实际为 {len(names)}")
        self._names: list[str] = names
        self.n: int = len(names)
        self.nulls_equal: bool = bool(nulls_equal)

        index_by_name = {name: i for i, name in enumerate(names)}
        self._merge: list[dict[Any, Any]] = [dict() for _ in names]
        if merge_tables:
            for key, table in merge_tables.items():
                if isinstance(key, str) and key in index_by_name:
                    idx = index_by_name[key]
                elif isinstance(key, int) and 0 <= key < self.n:
                    idx = key
                else:
                    raise ValueError(f"未知列: {key!r}")
                self._merge[idx] = dict(table)

        # 稳定行号 -> 当前行值；None 表示空值。
        self._rows: dict[int, list[Any]] = {}
        # 列组掩码 -> 冲突行对集合，行对为有序元组 (小行号, 大行号)。
        self._conflicts: dict[int, set[tuple[int, int]]] = {
            mask: set() for mask in range(1 << self.n)
        }
        # 保存点栈：(名称, 行表深快照)。None 名称为匿名自动事务。
        self._savepoints: list[tuple[Optional[str], dict[int, list[Any]]]] = []
        # 上次提交时的最小键掩码集合。初始为空集：首次提交时，
        # 当时存在的全部最小键都计为"新增"。
        self._committed: frozenset[int] = frozenset()

    # ------------------------------------------------------------------
    # 等值与掩码
    # ------------------------------------------------------------------
    @staticmethod
    def _pair(row_a: int, row_b: int) -> tuple[int, int]:
        return (row_a, row_b) if row_a < row_b else (row_b, row_a)

    def _agreement_mask(self, left: list[Any], right: list[Any]) -> int:
        """两行在哪些列上相等（按本列归并表与空值规则）。"""
        mask = 0
        for col in range(self.n):
            a = left[col]
            b = right[col]
            if a is None or b is None:
                if self.nulls_equal and a is None and b is None:
                    mask |= 1 << col
                continue
            if self._merge[col].get(a, a) == self._merge[col].get(b, b):
                mask |= 1 << col
        return mask

    @staticmethod
    def _submasks(mask: int) -> Iterable[int]:
        """枚举掩码的全部子掩码（含自身与 0）。"""
        sub = mask
        while True:
            yield sub
            if sub == 0:
                break
            sub = (sub - 1) & mask

    # ------------------------------------------------------------------
    # 冲突集维护
    # ------------------------------------------------------------------
    def _add_row_pairs(self, row_id: int, values: list[Any]) -> None:
        """把新行与表中其它各行的冲突行对加入相应列组。"""
        for other_id, other_values in self._rows.items():
            if other_id == row_id:
                continue
            agree = self._agreement_mask(values, other_values)
            pair = self._pair(row_id, other_id)
            for mask in self._submasks(agree):
                self._conflicts[mask].add(pair)

    def _remove_row_pairs(self, row_id: int, row_values: list[Any]) -> None:
        """从全部列组中撤掉涉及该行的冲突行对。"""
        for other_id, other_values in self._rows.items():
            if other_id == row_id:
                continue
            agree = self._agreement_mask(row_values, other_values)
            pair = self._pair(row_id, other_id)
            for mask in self._submasks(agree):
                self._conflicts[mask].discard(pair)

    def _rebuild_conflicts(self) -> None:
        """基于当前行表整体重建全部冲突集（回滚的权威恢复路径）。"""
        for bucket in self._conflicts.values():
            bucket.clear()
        ids = sorted(self._rows)
        for row_a, row_b in combinations(ids, 2):
            agree = self._agreement_mask(self._rows[row_a], self._rows[row_b])
            pair = (row_a, row_b)
            for mask in self._submasks(agree):
                self._conflicts[mask].add(pair)

    @staticmethod
    def _snapshot(rows: dict[int, list[Any]]) -> dict[int, list[Any]]:
        return {row_id: list(values) for row_id, values in rows.items()}

    # ------------------------------------------------------------------
    # 事务边界
    # ------------------------------------------------------------------
    def _ensure_tx(self) -> None:
        if not self._savepoints:
            self._savepoints.append((None, self._snapshot(self._rows)))

    def begin(self, name: Optional[str] = None) -> str:
        """开启事务或建立（可嵌套的）命名保存点，返回保存点名。"""
        if name is None:
            name = f"savepoint_{len(self._savepoints)}"
        self._savepoints.append((name, self._snapshot(self._rows)))
        return name

    def rollback(self, name: Optional[str] = None) -> None:
        """回滚到指定保存点；不给定则回滚整个当前事务。

        恢复保存点的行表快照并整体重建冲突集，因此本事务（或保存点）
        内删除行所产生、以及插入/更新引入的全部键证据都会被精确撤销，
        不会残留任何过期证据。
        """
        if not self._savepoints:
            raise ValueError("没有活动事务，无法回滚")
        if name is None:
            target_index = 0
        else:
            target_index = None
            for i, (sp_name, _) in enumerate(self._savepoints):
                if sp_name == name:
                    target_index = i
                    break
            if target_index is None:
                raise ValueError(f"未知保存点: {name!r}")
        _, snapshot = self._savepoints[target_index]
        self._rows = self._snapshot(snapshot)
        self._rebuild_conflicts()
        del self._savepoints[target_index:]

    def commit(self) -> CommitResult:
        """提交当前事务，返回相对上次提交新增/消失的最小键。

        没有活动事务时自动开启并提交一个空事务，因此首次提交会把
        当时已有的全部最小键计为新增。
        """
        if not self._savepoints:
            self._ensure_tx()
        current = frozenset(self.minimal_key_masks())
        appeared = current - self._committed
        disappeared = self._committed - current
        result = CommitResult(
            minimal_keys=tuple(sorted(self._mask_to_cols(m) for m in current)),
            appeared=tuple(sorted(self._mask_to_cols(m) for m in appeared)),
            disappeared=tuple(sorted(self._mask_to_cols(m) for m in disappeared)),
            witnesses=tuple(self._build_witnesses(current)),
        )
        self._committed = current
        self._savepoints.clear()
        return result

    # ------------------------------------------------------------------
    # 增删改
    # ------------------------------------------------------------------
    def insert(self, row_id: int, values: Iterable[Any]) -> None:
        self._ensure_tx()
        if row_id in self._rows:
            raise ValueError(f"行号已存在: {row_id}")
        row = list(values)
        if len(row) != self.n:
            raise ValueError(f"行 {row_id} 的列数应为 {self.n}，实际为 {len(row)}")
        # 先基于已有行计算冲突行对，再登记新行，杜绝自配对中间态。
        self._add_row_pairs(row_id, row)
        self._rows[row_id] = row

    def delete(self, row_id: int) -> None:
        self._ensure_tx()
        if row_id not in self._rows:
            raise KeyError(f"未知行号: {row_id}")
        values = self._rows[row_id]
        self._remove_row_pairs(row_id, values)
        del self._rows[row_id]

    def update(self, row_id: int, values: Iterable[Any]) -> None:
        """整行替换式更新（等价于删旧行+插新行，但行号保持稳定）。"""
        self._ensure_tx()
        if row_id not in self._rows:
            raise KeyError(f"未知行号: {row_id}")
        new_values = list(values)
        if len(new_values) != self.n:
            raise ValueError(f"行 {row_id} 的列数应为 {self.n}，实际为 {len(new_values)}")
        old_values = self._rows[row_id]
        # 顺序关键：行仍在表内时先撤掉它的全部旧行对，再摘行；
        # 然后登记新行、加入新行对。两个成对方法都只与"其它行"比较，
        # 因此任何阶段都不会出现行与自身的配对。
        self._remove_row_pairs(row_id, old_values)
        del self._rows[row_id]
        self._rows[row_id] = new_values
        self._add_row_pairs(row_id, new_values)

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def row_count(self) -> int:
        return len(self._rows)

    def get_row(self, row_id: int) -> tuple[Any, ...]:
        if row_id not in self._rows:
            raise KeyError(f"未知行号: {row_id}")
        return tuple(self._rows[row_id])

    def is_unique(self, columns: Iterable[int]) -> bool:
        """给定列组当前是否唯一（无冲突行对）。"""
        mask = self._columns_to_mask(columns)
        return not self._conflicts[mask]

    def conflict_pairs(self, columns: Iterable[int]) -> set[tuple[int, int]]:
        """给定列组上全部取值相同的冲突行对（副本）。"""
        mask = self._columns_to_mask(columns)
        return set(self._conflicts[mask])

    def minimal_key_masks(self) -> list[int]:
        """当前全部最小唯一列组的位掩码（升序）。"""
        conflicts = self._conflicts
        result: list[int] = []
        for mask in range(1 << self.n):
            if conflicts[mask]:
                continue
            minimal = True
            for col in range(self.n):
                bit = 1 << col
                if mask & bit and not conflicts[mask ^ bit]:
                    minimal = False
                    break
            if minimal:
                result.append(mask)
        return result

    def minimal_keys(self) -> list[tuple[int, ...]]:
        """当前全部最小唯一列组，按列索引元组升序返回。"""
        return [self._mask_to_cols(mask) for mask in self.minimal_key_masks()]

    def witnesses_for(self, columns: Iterable[int]) -> list[KeyWitness]:
        """对最小键删去其中每一列，各给出一个冲突行号对。

        输入必须是当前的最小唯一列组，否则抛 ValueError。
        """
        mask = self._columns_to_mask(columns)
        if mask not in self.minimal_key_masks():
            raise ValueError(f"{self._mask_to_cols(mask)} 不是当前最小唯一列组")
        return list(self._build_witnesses([mask]))

    def all_witnesses(self) -> list[KeyWitness]:
        return list(self._build_witnesses(self.minimal_key_masks()))

    # ------------------------------------------------------------------
    # 内部转换
    # ------------------------------------------------------------------
    def _columns_to_mask(self, columns: Iterable[int]) -> int:
        mask = 0
        for col in columns:
            if not isinstance(col, int) or not (0 <= col < self.n):
                raise ValueError(f"列索引越界: {col!r}")
            mask |= 1 << col
        return mask

    def _mask_to_cols(self, mask: int) -> tuple[int, ...]:
        return tuple(col for col in range(self.n) if mask & (1 << col))

    def _build_witnesses(self, masks: Iterable[int]) -> list[KeyWitness]:
        witnesses: list[KeyWitness] = []
        for mask in masks:
            key = self._mask_to_cols(mask)
            for col in key:
                submask = mask ^ (1 << col)
                bucket = self._conflicts[submask]
                if not bucket:
                    # 表中不足两行时空列组本身唯一且为最小键，
                    # 此时不存在也不需要冲突证人。
                    continue
                row_a, row_b = sorted(bucket)[0]
                witnesses.append(KeyWitness(key, col, row_a, row_b))
        return witnesses
