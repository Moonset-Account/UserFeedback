"""组批器：把混装的窗口装入物理批次并管理尾部填充。

关键约束（题面）：
- 一个物理批次有 ``capacity`` 个填充位，按 FIFO 装入窗口；
- 非尾部批次的填充量不得超过 ``max_padding``，否则在收尾时抛出
  :class:`BatchPaddingError`；尾部批次允许填充，但填充位永远不会产生分数；
- 取消时可把尚未封口的窗口从开放批次中移除。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from .specs import Window


class BatchPaddingError(RuntimeError):
    """非尾部批次的填充量超过批内最大填充量。"""


@dataclass
class PhysicalBatch:
    """一个物理批次及其占位账本。"""

    batch_id: str
    capacity: int
    windows: List[Window] = field(default_factory=list)
    is_tail: bool = False
    sealed_time: Optional[float] = None

    @property
    def used_slots(self) -> int:
        return sum(w.slots for w in self.windows)

    @property
    def padding_slots(self) -> int:
        """填充位：被占用但不会产生任何分数的位置。"""
        return self.capacity - self.used_slots

    @property
    def window_ids(self) -> List[str]:
        seen: List[str] = []
        for w in self.windows:
            if w.window_id not in seen:
                seen.append(w.window_id)
        return seen


class Batcher:
    """按容量与最大填充约束组装物理批次。"""

    def __init__(self, capacity: int, max_padding: int):
        if capacity <= 0:
            raise ValueError("capacity 必须为正整数")
        if not (0 <= max_padding < capacity):
            raise ValueError("max_padding 必须满足 0 <= max_padding < capacity")
        self.capacity = capacity
        self.max_padding = max_padding
        self._open: Optional[PhysicalBatch] = None
        self._seq = 0

    def _new_batch(self) -> PhysicalBatch:
        batch = PhysicalBatch(batch_id=f"b{self._seq}", capacity=self.capacity)
        self._seq += 1
        return batch

    def can_fit(self, window: Window) -> bool:
        """窗口能否放入当前开放批次（不触发封口）。"""
        if window.slots > self.capacity:
            raise ValueError(
                f"窗口 {window.window_id} 需要 {window.slots} 位，"
                f"超过批次容量 {self.capacity}"
            )
        if self._open is None:
            return True
        return self._open.used_slots + window.slots <= self.capacity

    def add(self, window: Window) -> Optional[PhysicalBatch]:
        """加入一个窗口；若该窗口恰好装满则封口并返回该批次，否则返回 None。"""
        if window.slots > self.capacity:
            raise ValueError(
                f"窗口 {window.window_id} 需要 {window.slots} 位，"
                f"超过批次容量 {self.capacity}"
            )
        if self._open is None:
            self._open = self._new_batch()
        if self._open.used_slots + window.slots > self.capacity:
            raise BatchPaddingError("窗口无法放入当前开放批次，请先 flush")
        self._open.windows.append(window)
        if self._open.used_slots == self.capacity:
            sealed = self._open
            self._open = None
            return sealed
        return None

    def flush(self, is_tail: bool, now: float) -> Optional[PhysicalBatch]:
        """封口当前开放批次。

        ``is_tail=True`` 表示队列已无后续窗口的尾部批次，允许超过
        ``max_padding`` 的填充；否则填充越界抛出 :class:`BatchPaddingError`。
        """
        if self._open is None:
            return None
        batch = self._open
        self._open = None
        batch.is_tail = is_tail
        batch.sealed_time = now
        if not is_tail and batch.padding_slots > self.max_padding:
            raise BatchPaddingError(
                f"批次 {batch.batch_id} 填充 {batch.padding_slots} 位，"
                f"超过最大填充量 {self.max_padding}（非尾部批次）"
            )
        return batch

    def remove(self, window_id: str) -> Optional[Window]:
        """从尚未封口的开放批次中移除一个窗口（取消路径使用）。"""
        if self._open is None:
            return None
        for i, w in enumerate(self._open.windows):
            if w.window_id == window_id:
                return self._open.windows.pop(i)
        return None

    @property
    def open_batch(self) -> Optional[PhysicalBatch]:
        return self._open
