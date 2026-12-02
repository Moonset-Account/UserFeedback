"""静态目录构建：尝试多个种子，选择旁表最小的可行方案。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .graph import UNASSIGNED, assign_g_values, peel_with_pivots
from .hashing import TripartiteRule
from .persist import Directory, DirectorySlot


class NoFeasibleSeedError(Exception):
    """所有候选种子的环核都超过旁表容量，没有可行构建方案。"""


@dataclass(frozen=True)
class DirectoryEntry:
    """待归档对象：唯一键与其在归档库中的偏移。"""

    key: bytes
    offset: int


@dataclass(frozen=True)
class BuildResult:
    """一次成功构建的结果。"""

    directory: Directory
    seed: int
    vertex_count: int
    core_size: int
    side_capacity: int

    @property
    def side_table_size(self) -> int:
        """实际使用的旁表条目数，即环核边数。"""
        return self.core_size


def _validate_entries(entries: Sequence[DirectoryEntry]) -> list[DirectoryEntry]:
    seen: set[bytes] = set()
    normalized: list[DirectoryEntry] = []
    for entry in entries:
        if not isinstance(entry, DirectoryEntry):
            raise TypeError(f"条目必须是 DirectoryEntry，得到: {type(entry)!r}")
        if not isinstance(entry.key, bytes) or len(entry.key) == 0:
            raise ValueError("对象键必须是非空 bytes")
        if len(entry.key) > 0xFFFF:
            raise ValueError("对象键长度不能超过 65535 字节")
        if entry.key in seen:
            raise ValueError(f"对象键必须唯一，重复键: {entry.key!r}")
        if not isinstance(entry.offset, int) or isinstance(entry.offset, bool):
            raise TypeError("偏移必须是整数")
        if not 0 <= entry.offset <= 0xFFFFFFFFFFFFFFFF:
            raise ValueError("偏移必须落在无符号 64 位整数范围内")
        seen.add(entry.key)
        normalized.append(entry)
    return normalized


def build_directory(
    entries: Sequence[DirectoryEntry],
    vertex_count: int,
    seeds: Sequence[int],
    rule: TripartiteRule,
    side_capacity: int,
) -> BuildResult:
    """为给定对象集合构建静态目录。

    参数
    ----
    entries:
        唯一对象键与偏移的集合。
    vertex_count:
        超图顶点总数（规则输出的顶点编号必须落在 ``[0, vertex_count)``）。
    seeds:
        有限的候选种子序列，按顺序逐个尝试。
    rule:
        ``(键, 种子) -> (v0, v1, v2)`` 的三顶点映射规则。
    side_capacity:
        旁表容量上限，环核边数超过该值的种子直接淘汰。

    选择规则：取环核（旁表）最小的可行种子；并列时保留先出现的种子。
    没有任何种子可行时抛出 :class:`NoFeasibleSeedError`，调用方磁盘上的
    旧目录不会被本函数触碰（写入由持久化层另行负责）。
    """
    normalized = _validate_entries(entries)
    if not isinstance(vertex_count, int) or vertex_count < 3:
        raise ValueError("vertex_count 必须是不小于 3 的整数")
    seeds = list(seeds)
    if not seeds:
        raise ValueError("至少需要一个候选种子")
    if any(not isinstance(s, int) or isinstance(s, bool) for s in seeds):
        raise TypeError("种子必须是整数")
    if not isinstance(side_capacity, int) or side_capacity < 0:
        raise ValueError("side_capacity 必须是非负整数")

    n = len(normalized)
    if n >= UNASSIGNED:
        raise ValueError(f"对象数量不能超过 {UNASSIGNED - 1}")

    # 空目录：没有边也没有槽，g 表仍按顶点数初始化（全部未赋值）。
    if n == 0:
        directory = Directory(
            n=0,
            vertex_count=vertex_count,
            seed=seeds[0],
            g_values=tuple([UNASSIGNED] * vertex_count),
            slots=(),
            side_entries=(),
            rule=rule,
        )
        return BuildResult(directory, seeds[0], vertex_count, 0, side_capacity)

    best: tuple[
        int,
        int,
        list[tuple[int, int, int]],
        list[int],
        list[int],
        list[int],
        list[int],
    ] | None = None

    for seed in seeds:
        triples = [rule(entry.key, seed) for entry in normalized]
        removal_order, pivots, zero_fixed, core = peel_with_pivots(
            triples, vertex_count
        )
        core_size = len(core)
        if core_size > side_capacity:
            continue
        # 严格小于才替换：并列时保留先出现（种子顺序更靠前）的方案。
        if best is None or core_size < best[0]:
            best = (
                core_size,
                seed,
                triples,
                removal_order,
                pivots,
                zero_fixed,
                core,
            )
            if core_size == 0:
                break  # 旁表已为 0，理论最小值，无需再试。

    if best is None:
        raise NoFeasibleSeedError(
            f"尝试了 {len(seeds)} 个种子，环核均超过旁表容量 {side_capacity}"
        )

    (
        core_size,
        chosen_seed,
        triples,
        removal_order,
        pivots,
        zero_fixed,
        core,
    ) = best

    # 槽位划分：可剥离边按剥离顺序占用 0..n-core_size-1；
    # 环核边占用剩余的 core_size 个槽，并登记进旁表。
    target_slots: list[int] = [0] * n
    slots: list[DirectorySlot | None] = [None] * n
    side_entries: list[tuple[bytes, int]] = []

    for slot, edge_idx in enumerate(removal_order):
        target_slots[edge_idx] = slot
    for edge_idx, slot in zip(core, range(n - core_size, n)):
        target_slots[edge_idx] = slot
        side_entries.append((normalized[edge_idx].key, slot))

    g_values = assign_g_values(
        triples,
        vertex_count,
        target_slots,
        removal_order,
        n,
        pivots=pivots,
        zero_fixed=zero_fixed,
    )

    for edge_idx, entry in enumerate(normalized):
        slot = target_slots[edge_idx]
        if slots[slot] is not None:
            raise RuntimeError("内部错误：槽位被重复占用")
        slots[slot] = DirectorySlot(entry.key, entry.offset)

    if any(slot is None for slot in slots):
        raise RuntimeError("内部错误：存在未占用的结果槽")

    directory = Directory(
        n=n,
        vertex_count=vertex_count,
        seed=chosen_seed,
        g_values=tuple(g_values),
        slots=tuple(slots),  # type: ignore[arg-type]
        side_entries=tuple(sorted(side_entries, key=lambda item: item[0])),
        rule=rule,
    )
    directory.verify()
    return BuildResult(directory, chosen_seed, vertex_count, core_size, side_capacity)
