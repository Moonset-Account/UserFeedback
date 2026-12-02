"""客户端：发起私有查询并把两份答复校正到指定快照。

协议（每次查询）：
1. 重新均匀抽取一串随机位 r 发给甲；
2. 把 r 仅在目标槽位翻转后发给乙；
3. 各自返回选中记录的异或值及实际使用的快照标识；
4. 仅当两份答复都能沿完整父链校正到指定快照时才返回明文：
   对校正路径上的每步变更，若本方位串选中了改动槽位，
   则异或 (旧值 ^ 新值) 把答复推进一个版本；
5. 若两家实际使用的快照版本号相同但标识不同（分属两支），报错。
"""

from __future__ import annotations

import secrets

from .changelog import ChangeLog, UnknownSnapshotError


class UncorrectableSnapshotError(Exception):
    """某一答复无法沿完整父链校正到指定快照。"""


class InconsistentBranchError(Exception):
    """两家答复的版本号相同但快照标识不同（分属两支）。"""


def _system_bits(n: int) -> list[int]:
    return [secrets.randbelow(2) for _ in range(n)]


class PirClient:
    """PIR 客户端。

    n_slots: 记录槽位数（槽位从 1 起）。
    rng: 可注入随机源。可以是：
         - 可调用对象 rng(n) -> 长度为 n 的 0/1 序列；
         - 或带 getrandbits(k) 的对象（如 random.Random）。
         缺省使用 secrets 模块的均匀随机位。
    """

    def __init__(self, changelog: ChangeLog, n_slots: int, rng=None):
        if n_slots < 1:
            raise ValueError("槽位数必须 >= 1")
        self._changelog = changelog
        self._n_slots = n_slots
        self._rng = rng if rng is not None else _system_bits

    @property
    def n_slots(self) -> int:
        return self._n_slots

    def _draw_bits(self) -> list[int]:
        rng = self._rng
        if callable(rng):
            bits = list(rng(self._n_slots))
        elif hasattr(rng, "getrandbits"):
            bits = [rng.getrandbits(1) for _ in range(self._n_slots)]
        else:
            raise TypeError("rng 必须是可调用对象或带 getrandbits 的对象")
        if len(bits) != self._n_slots:
            raise ValueError(f"随机源返回了 {len(bits)} 位，期望 {self._n_slots} 位")
        for b in bits:
            if b not in (0, 1):
                raise ValueError(f"随机源必须返回 0/1 位，得到 {b!r}")
        return bits

    def query(self, slot: int, target_snapshot_id: str, server_a, server_b) -> int:
        """查询指定槽位在指定快照下的明文字节。

        slot 从 1 起。只有在两份答复都能沿完整父链校正到
        target_snapshot_id 时才返回明文，否则抛异常。
        """
        if not 1 <= slot <= self._n_slots:
            raise ValueError(f"槽位从 1 起到 {self._n_slots}，得到 {slot}")

        bits_a = self._draw_bits()
        bits_b = list(bits_a)
        bits_b[slot - 1] ^= 1  # 仅在目标槽位翻转

        ans_a, used_a = server_a.handle_request(bits_a, target_snapshot_id)
        ans_b, used_b = server_b.handle_request(bits_b, target_snapshot_id)

        # 同版本号但不同快照标识 => 分属两支，必须报错。
        if used_a != used_b:
            try:
                same_version = (
                    self._changelog.version(used_a) == self._changelog.version(used_b)
                )
            except UnknownSnapshotError as exc:
                raise UncorrectableSnapshotError(
                    f"快照标识不在变更日志中: {exc}"
                ) from exc
            if same_version:
                raise InconsistentBranchError(
                    f"两家答复版本号相同但分属两支: {used_a!r} vs {used_b!r}"
                )

        ans_a = self._correct(ans_a, bits_a, used_a, target_snapshot_id, "甲")
        ans_b = self._correct(ans_b, bits_b, used_b, target_snapshot_id, "乙")
        return ans_a ^ ans_b

    def _correct(self, answer: int, bits: list[int], used_id: str,
                 target_id: str, who: str) -> int:
        """把一份答复沿完整父链从 used_id 校正到 target_id。"""
        try:
            entries = self._changelog.path(used_id, target_id)
        except UnknownSnapshotError as exc:
            raise UncorrectableSnapshotError(
                f"{who}使用的快照标识不在变更日志中: {exc}"
            ) from exc
        if entries is None:
            raise UncorrectableSnapshotError(
                f"{who}实际使用的快照 {used_id!r} 不在通向 {target_id!r} 的父链上"
            )
        for entry in entries:
            if bits[entry.slot - 1]:
                answer ^= entry.old_byte ^ entry.new_byte
        return answer
