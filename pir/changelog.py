"""变更日志：每步含父子快照标识、改动槽位和前后字节。

日志对所有读者公开。快照构成以根快照为起点的有向树（允许分叉），
每个快照的版本号 = 父版本号 + 1。不同分支可能产生相同版本号、
不同快照标识的节点，客户端据此识别"同版本不同支"的冲突。
"""

from __future__ import annotations

from dataclasses import dataclass


class UnknownSnapshotError(KeyError):
    """引用了日志中不存在的快照标识。"""


class DuplicateSnapshotError(ValueError):
    """子快照标识已存在。"""


def _check_byte(value: int, name: str) -> int:
    if not isinstance(value, int) or not 0 <= value <= 0xFF:
        raise ValueError(f"{name} 必须是 0..255 的整数，得到 {value!r}")
    return value


@dataclass(frozen=True)
class ChangeEntry:
    """一步变更：parent_id --(slot: old_byte -> new_byte)--> child_id。

    slot 从 1 起。
    """

    parent_id: str
    child_id: str
    slot: int
    old_byte: int
    new_byte: int

    def __post_init__(self) -> None:
        if self.slot < 1:
            raise ValueError(f"槽位从 1 起，得到 {self.slot}")
        _check_byte(self.old_byte, "old_byte")
        _check_byte(self.new_byte, "new_byte")


class ChangeLog:
    """从根快照出发的变更日志。"""

    def __init__(self, root_id: str):
        self.root_id = root_id
        self._version: dict[str, int] = {root_id: 0}
        self._children: dict[str, list[ChangeEntry]] = {}

    def add_entry(self, entry: ChangeEntry) -> None:
        """追加一步变更。父快照必须已存在，子快照标识必须全新。"""
        if entry.parent_id not in self._version:
            raise UnknownSnapshotError(entry.parent_id)
        if entry.child_id in self._version:
            raise DuplicateSnapshotError(entry.child_id)
        self._version[entry.child_id] = self._version[entry.parent_id] + 1
        self._children.setdefault(entry.parent_id, []).append(entry)

    def version(self, snapshot_id: str) -> int:
        """快照版本号；未知标识抛 UnknownSnapshotError。"""
        try:
            return self._version[snapshot_id]
        except KeyError:
            raise UnknownSnapshotError(snapshot_id) from None

    def known(self, snapshot_id: str) -> bool:
        return snapshot_id in self._version

    def path(self, ancestor_id: str, descendant_id: str) -> list[ChangeEntry] | None:
        """沿父->子链从 ancestor 到 descendant 的有序变更序列。

        两者相同返回空列表；不存在完整父链返回 None；
        任一标识未知抛 UnknownSnapshotError。
        """
        if ancestor_id not in self._version:
            raise UnknownSnapshotError(ancestor_id)
        if descendant_id not in self._version:
            raise UnknownSnapshotError(descendant_id)
        # 深度优先搜索完整父链
        stack: list[tuple[str, list[ChangeEntry]]] = [(ancestor_id, [])]
        visited: set[str] = set()
        while stack:
            node, trail = stack.pop()
            if node == descendant_id:
                return trail
            if node in visited:
                continue
            visited.add(node)
            for entry in self._children.get(node, []):
                stack.append((entry.child_id, trail + [entry]))
        return None
