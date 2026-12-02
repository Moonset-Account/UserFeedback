"""目录的内存表示、原键核对查询与可重新装载的磁盘格式。

磁盘格式（所有整数均为小端序）::

    文件头 32 字节
        magic       4 字节  b'SDIR'
        version     uint16  当前为 1
        rule_id     uint16  0 = 内置三分区 SplitMix64 规则
        n           uint32  对象数（也是结果槽总数）
        m           uint32  顶点数
        seed        int64   选中的种子
        core_size   uint32  旁表条目数
        reserved    uint32  保留字段，当前写 0
    g 表            m × uint32（0xFFFFFFFF 表示未赋值）
    槽区            n 条记录：uint16 键长 + 键 + uint64 偏移
    旁表区          core_size 条记录：uint16 键长 + 键 + uint32 槽号

主表与旁表共享同一个长度为 n 的槽数组，二者合计恰好占用 n 个槽。
"""

from __future__ import annotations

import bisect
import os
import struct
import tempfile
from dataclasses import dataclass
from typing import Sequence

from .graph import UNASSIGNED
from .hashing import TripartiteRule, make_tripartite_rule

MAGIC = b"SDIR"
VERSION = 1
RULE_BUILTIN_TRIPARTITE = 0
_HEADER = struct.Struct("<4sHHIIIiI")


class MissingKeyError(KeyError):
    """键未被目录收录（包括哈希恰好算中已有槽但原键不符的情况）。"""


@dataclass(frozen=True)
class DirectorySlot:
    """一个结果槽：存储原键与对象偏移，供查找时核对。"""

    key: bytes
    offset: int


class Directory:
    """可查询的静态目录内存表示。"""

    def __init__(
        self,
        n: int,
        vertex_count: int,
        seed: int,
        g_values: Sequence[int],
        slots: Sequence[DirectorySlot],
        side_entries: Sequence[tuple[bytes, int]],
        rule: TripartiteRule,
    ) -> None:
        if len(slots) != n:
            raise ValueError("槽数组长度必须等于对象数 n")
        if len(g_values) != vertex_count:
            raise ValueError("g 表长度必须等于顶点数")
        side_sorted = tuple(sorted(side_entries, key=lambda item: item[0]))
        side_keys = [key for key, _ in side_sorted]
        if len(set(side_keys)) != len(side_keys):
            raise ValueError("旁表键必须唯一")
        for _, slot_idx in side_sorted:
            if not 0 <= slot_idx < n:
                raise ValueError("旁表槽号越界")

        self._n = n
        self._vertex_count = vertex_count
        self._seed = seed
        self._g = tuple(g_values)
        self._slots = tuple(slots)
        self._side = side_sorted
        self._side_keys = tuple(side_keys)
        self._rule = rule

    # ---- 只读属性 -------------------------------------------------
    @property
    def n(self) -> int:
        return self._n

    @property
    def vertex_count(self) -> int:
        return self._vertex_count

    @property
    def seed(self) -> int:
        return self._seed

    @property
    def g_values(self) -> tuple[int, ...]:
        return self._g

    @property
    def slots(self) -> tuple[DirectorySlot, ...]:
        return self._slots

    @property
    def side_entries(self) -> tuple[tuple[bytes, int], ...]:
        return self._side

    @property
    def rule(self) -> TripartiteRule:
        return self._rule

    def __len__(self) -> int:
        return self._n

    def __contains__(self, key: object) -> bool:
        if not isinstance(key, bytes):
            return False
        try:
            self.lookup(key)
        except MissingKeyError:
            return False
        return True

    # ---- 查询 -----------------------------------------------------
    def slot_of(self, key: bytes) -> int:
        """返回键所在槽号；未收录（含算中槽但原键不符）时抛 MissingKeyError。"""
        if not isinstance(key, bytes):
            raise TypeError("键必须是 bytes")
        if self._n == 0:
            raise MissingKeyError(key)

        # 环核边登记在旁表中，先按原键二分定位。
        pos = bisect.bisect_left(self._side_keys, key)
        if pos < len(self._side_keys) and self._side_keys[pos] == key:
            slot_idx = self._side[pos][1]
            if self._slots[slot_idx].key != key:
                raise MissingKeyError(key)
            return slot_idx

        v0, v1, v2 = self._rule(key, self._seed)
        g0, g1, g2 = self._g[v0], self._g[v1], self._g[v2]
        if UNASSIGNED in (g0, g1, g2):
            # 该键触到了未赋值顶点，不可能命中本目录的任何键。
            raise MissingKeyError(key)
        slot_idx = (g0 + g1 + g2) % self._n
        # 关键防线：核对槽中存储的原键。
        if self._slots[slot_idx].key != key:
            raise MissingKeyError(key)
        return slot_idx

    def lookup(self, key: bytes) -> DirectorySlot:
        """返回键对应的槽记录（原键 + 偏移）。"""
        return self._slots[self.slot_of(key)]

    def offset_of(self, key: bytes) -> int:
        """返回键对应的对象偏移。"""
        return self.lookup(key).offset

    # ---- 自检 -----------------------------------------------------
    def verify(self) -> None:
        """校验目录不变量：槽全占用、键唯一、g 和指向正确、旁表自洽。"""
        if len(self._slots) != self._n:
            raise AssertionError("槽数组未恰好占用 n 个槽")
        all_keys = [slot.key for slot in self._slots]
        if len(set(all_keys)) != self._n:
            raise AssertionError("槽中存在重复键")

        side_map = dict(self._side)
        if set(side_map) != {
            self._slots[slot_idx].key for slot_idx in side_map.values()
        }:
            raise AssertionError("旁表槽号与槽区原键不一致")

        for slot_idx, slot in enumerate(self._slots):
            if slot_idx in side_map.values():
                continue  # 环核边由旁表显式登记，不参与 g 和校验。
            edge = self._rule(slot.key, self._seed)
            g0, g1, g2 = (self._g[v] for v in edge)
            if UNASSIGNED in (g0, g1, g2):
                raise AssertionError(f"键 {slot.key!r} 触到未赋值顶点")
            if (g0 + g1 + g2) % self._n != slot_idx:
                raise AssertionError(f"键 {slot.key!r} 的 g 和未指向其槽位")

# ---- 磁盘读写 -------------------------------------------------------


def save_directory(path: str | os.PathLike[str], directory: Directory) -> None:
    """原子写入目录文件：先写临时文件再替换，失败不影响同路径的旧目录。"""
    header = _HEADER.pack(
        MAGIC,
        VERSION,
        RULE_BUILTIN_TRIPARTITE,
        directory.n,
        directory.vertex_count,
        directory.seed,
        len(directory.side_entries),
        0,  # 保留字段，对齐 _HEADER 的 8 个分量
    )
    parts: list[bytes] = [header]
    parts.append(b"".join(struct.pack("<I", g) for g in directory.g_values))
    for slot in directory.slots:
        parts.append(
            struct.pack("<H", len(slot.key)) + slot.key + struct.pack("<Q", slot.offset)
        )
    for key, slot_idx in directory.side_entries:
        parts.append(struct.pack("<H", len(key)) + key + struct.pack("<I", slot_idx))

    directory_name = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp_path = tempfile.mkstemp(prefix=".staticdir-", dir=directory_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(b"".join(parts))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        os.unlink(tmp_path)
        raise


def _read_exact(fh, size: int) -> bytes:
    data = fh.read(size)
    if len(data) != size:
        raise ValueError("目录文件被截断：读取不足")
    return data


def load_directory(path: str | os.PathLike[str]) -> Directory:
    """从磁盘重新装载目录，并按内置规则重建哈希函数。"""
    with open(path, "rb") as fh:
        header = _read_exact(fh, _HEADER.size)
        magic, version, rule_id, n, m, seed, core_size, _reserved = _HEADER.unpack(
            header
        )
        if magic != MAGIC:
            raise ValueError("不是 staticdir 目录文件（magic 不匹配）")
        if version != VERSION:
            raise ValueError(f"不支持的目录版本: {version}")
        if rule_id != RULE_BUILTIN_TRIPARTITE:
            raise ValueError(f"不支持的规则编号: {rule_id}")

        g_values = tuple(
            struct.unpack("<I", _read_exact(fh, 4))[0] for _ in range(m)
        )
        slots: list[DirectorySlot] = []
        for _ in range(n):
            (key_len,) = struct.unpack("<H", _read_exact(fh, 2))
            key = _read_exact(fh, key_len)
            (offset,) = struct.unpack("<Q", _read_exact(fh, 8))
            slots.append(DirectorySlot(key, offset))
        side_entries: list[tuple[bytes, int]] = []
        for _ in range(core_size):
            (key_len,) = struct.unpack("<H", _read_exact(fh, 2))
            key = _read_exact(fh, key_len)
            (slot_idx,) = struct.unpack("<I", _read_exact(fh, 4))
            side_entries.append((key, slot_idx))
        trailing = fh.read(1)
        if trailing:
            raise ValueError("目录文件尾部存在多余字节")

    rule = make_tripartite_rule(m)
    directory = Directory(
        n=n,
        vertex_count=m,
        seed=seed,
        g_values=g_values,
        slots=slots,
        side_entries=side_entries,
        rule=rule,
    )
    directory.verify()
    return directory
