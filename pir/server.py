"""档案保管方（应答接口）。

每家只看到自己收到的位串和请求的快照标识，返回：
- 被选中记录（对应位为 1 的槽位）的逐字节异或值；
- 实际使用的快照标识（允许落后于请求标识）。

保管方不持有变更日志，也不知道客户端的目标槽位。
"""

from __future__ import annotations


class ArchiveServer:
    """一个独立的档案保管方。"""

    def __init__(self, name: str):
        self.name = name
        self._snapshots: dict[str, tuple[int, ...]] = {}
        self.current_id: str | None = None
        # 仅用于本地可观测性/测试：记录收到的请求，不影响协议。
        self.request_log: list[dict] = []

    def load_snapshot(self, snapshot_id: str, records: list[int] | tuple[int, ...]) -> None:
        """装载某快照下的定长记录（每槽位一个单字节）。"""
        data = tuple(records)
        if not data:
            raise ValueError("记录不能为空")
        for i, b in enumerate(data, start=1):
            if not isinstance(b, int) or not 0 <= b <= 0xFF:
                raise ValueError(f"槽位 {i} 的值必须是 0..255 的整数，得到 {b!r}")
        self._snapshots[snapshot_id] = data

    def advance(self, snapshot_id: str) -> None:
        """把当前服务快照推进到已装载的某个快照。"""
        if snapshot_id not in self._snapshots:
            raise KeyError(f"快照未装载: {snapshot_id!r}")
        self.current_id = snapshot_id

    def handle_request(self, bits, requested_snapshot_id: str) -> tuple[int, str]:
        """处理一次查询。

        bits: 与本方记录等长的 0/1 序列（位为 1 表示选中该槽位）。
        requested_snapshot_id: 客户端请求的快照标识；本方若落后，
        以自己当前快照作答，并在返回值中如实报告实际使用的标识。

        返回 (选中记录的逐字节异或值, 实际使用的快照标识)。
        """
        if self.current_id is None:
            raise RuntimeError(f"{self.name}: 尚未装载任何快照")
        records = self._snapshots[self.current_id]
        bits = list(bits)
        if len(bits) != len(records):
            raise ValueError(
                f"{self.name}: 位串长度 {len(bits)} 与记录长度 {len(records)} 不一致"
            )
        for b in bits:
            if b not in (0, 1):
                raise ValueError(f"{self.name}: 位串元素必须是 0/1，得到 {b!r}")
        acc = 0
        for bit, rec in zip(bits, records):
            if bit:
                acc ^= rec
        used_id = self.current_id
        self.request_log.append(
            {
                "bits": tuple(bits),
                "requested": requested_snapshot_id,
                "used": used_id,
                "answer": acc,
            }
        )
        return acc, used_id
