"""本地内存测试链路：不打开任何真实套接字，只在进程内搬帧。

每条方向链路维护：
- 一个待投递队列（可制造乱序）
- 一份只增不减的持久帧日志（list），帧按种类/代/偏移去重后落盘
- 一个投递水位 delivered_cursor：日志中此前已经对端处理过的条数

重启语义：
    快照保存两端状态的同时记录各自方向的投递水位。恢复后只把水位之后
    （即崩溃时真正在途、对端尚未处理）的帧重新入队；水位之前的帧效果
    已经体现在快照记账里，不再重投。状态机本身仍对重复帧全面幂等，
    因此额外的重传（replay_all）也能安全消化。
"""

from __future__ import annotations

import random
from collections import deque
from typing import Optional

from .frames import Frame, frame_from_dict, frame_to_dict
from .session import ReceiverSession, SenderSession


class _Direction:
    def __init__(self) -> None:
        self.queue: deque[Frame] = deque()
        self.log: list[dict] = []  # 持久日志：帧的 JSON dict
        self._logged_keys: set[tuple] = set()  # 去重：同一种类/代/偏移只记一次
        # 已对端处理过的日志条数（投递水位）。
        # 有序投递时水位就是“日志前缀长度”，随每次投递 +1；乱序投递时
        # 水位只推进到“连续已投递前缀”的末尾，缺口帧仍保留在重放集合里。
        self.delivered_cursor = 0
        self._delivered_keys: set[tuple] = set()

    def enqueue(self, frame: Frame) -> None:
        self.queue.append(frame)
        item = frame_to_dict(frame)
        key = self._dedup_key(item)
        if key not in self._logged_keys:
            self._logged_keys.add(key)
            self.log.append(item)

    @staticmethod
    def _dedup_key(item: dict) -> tuple:
        kind = item["kind"]
        if kind == "DATA":
            return (kind, item["gen"], item["offset"], len(item["data"]))
        if kind == "SEAL":
            # 同一 nonce 的封口线可能延伸，seal 值不同视为不同帧
            return (kind, item["gen"], item["nonce"], item["seal"])
        if kind in ("PAUSE", "RESUME"):
            return (kind, item["gen"], item["nonce"])
        if kind == "ACK":
            return (kind, item["gen"], item["ack"])
        # GRANT：同一代内可能有多档，按额度去重
        return (kind, item["gen"], item["granted"])

    def deliver_one(self, ordered: bool = True) -> Optional[Frame]:
        if not self.queue:
            return None
        if ordered:
            frame = self.queue.popleft()
            # 有序：投递的就是日志的下一条，水位单调 +1
            self.delivered_cursor = min(
                len(self.log), self.delivered_cursor + 1
            )
            self._delivered_keys.add(self._dedup_key(frame_to_dict(frame)))
            return frame
        idx = random.randrange(len(self.queue))
        frame = self.queue[idx]
        del self.queue[idx]
        # 乱序：记录已投递键，水位推进到连续已投递前缀末尾
        self._delivered_keys.add(self._dedup_key(frame_to_dict(frame)))
        cursor = self.delivered_cursor
        while cursor < len(self.log) and self._dedup_key(
            self.log[cursor]
        ) in self._delivered_keys:
            cursor += 1
        self.delivered_cursor = cursor
        return frame

    def replay(self, cursor: Optional[int] = None) -> None:
        """重启后把水位之后的在途帧重新放回待投递队列。

        cursor=None 表示沿用当前 delivered_cursor；给 0 重放整条日志
        （用于纯粹的幂等性压测）。同时按水位重建已投递键集合，使重启后
        新产生的帧不会被崩溃前的旧键误判为“已投递”。
        """
        start = self.delivered_cursor if cursor is None else cursor
        self._delivered_keys = {
            self._dedup_key(item) for item in self.log[:start]
        }
        self.queue = deque(
            frame_from_dict(item) for item in self.log[start:]
        )

    def watermark(self) -> int:
        return self.delivered_cursor


class Network:
    """连接发送端与接收端的本地双工链路。"""

    def __init__(
        self,
        sender: SenderSession,
        receiver: ReceiverSession,
        ordered: bool = True,
        seed: int | None = None,
    ) -> None:
        self.sender = sender
        self.receiver = receiver
        self.s2r = _Direction()  # 发送端 -> 接收端（DATA / SEAL）
        self.r2s = _Direction()  # 接收端 -> 发送端（ACK/GRANT/PAUSE/RESUME）
        self.ordered = ordered
        if seed is not None:
            random.seed(seed)

    # ---- 出站落日志 --------------------------------------------------
    def _drain_sender(self) -> None:
        for frame in self.sender.drain_outbox():
            self.s2r.enqueue(frame)

    def _drain_receiver(self) -> None:
        for frame in self.receiver.drain_outbox():
            self.r2s.enqueue(frame)

    def drain(self) -> None:
        """把两端 outbox 的帧全部持久化到方向日志。"""
        self._drain_sender()
        self._drain_receiver()

    # ---- 入站投递 ----------------------------------------------------
    def tick(self) -> int:
        """每个方向最多投递一帧；返回本轮实际投递帧数。"""
        self.drain()
        delivered = 0
        frame = self.s2r.deliver_one(self.ordered)
        if frame is not None:
            self.receiver.on_frame(frame)
            delivered += 1
        frame = self.r2s.deliver_one(self.ordered)
        if frame is not None:
            self.sender.on_frame(frame)
            delivered += 1
        # 控制帧（GRANT/RESUME/ACK）可能解锁发送端，重放后也要重新切帧
        self.sender.pump()
        self.receiver._advance()
        self.receiver._maybe_sealed()
        self.drain()  # 处理过程中新产生的帧也落日志
        return delivered

    def run_until_idle(self, max_ticks: int = 100_000) -> int:
        """跑到两个方向都没有待投递帧为止，返回 tick 数。"""
        ticks = 0
        while ticks < max_ticks:
            self.drain()
            if not self.s2r.queue and not self.r2s.queue:
                break
            self.tick()
            ticks += 1
        else:
            raise RuntimeError("network did not become idle (possible livelock)")
        return ticks

    # ---- 重启重放 ----------------------------------------------------
    def watermarks(self) -> dict:
        """两个方向当前的投递水位（随端点快照一起持久化）。"""
        return {
            "s2r_cursor": self.s2r.watermark(),
            "r2s_cursor": self.r2s.watermark(),
        }

    def restart(
        self,
        new_sender: Optional[SenderSession] = None,
        new_receiver: Optional[ReceiverSession] = None,
        watermarks: Optional[dict] = None,
        replay_all: bool = False,
    ) -> None:
        """用快照恢复出的新实例替换端点，并按水位重放在途帧。

        参数为 None 的一端保持当前实例不动（模拟单侧重启）。
        watermarks 为崩溃时保存的投递水位；缺省用当前链路水位。
        replay_all=True 时无视水位重放整条日志（幂等性压测）。
        """
        if new_sender is not None:
            self.sender = new_sender
        if new_receiver is not None:
            self.receiver = new_receiver
        if replay_all:
            self.s2r.replay(cursor=0)
            self.r2s.replay(cursor=0)
            return
        if watermarks is None:
            self.s2r.replay()
            self.r2s.replay()
        else:
            self.s2r.delivered_cursor = watermarks["s2r_cursor"]
            self.r2s.delivered_cursor = watermarks["r2s_cursor"]
            self.s2r.replay()
            self.r2s.replay()

    def pending(self) -> int:
        """两个方向尚未投递的帧数。"""
        return len(self.s2r.queue) + len(self.r2s.queue)

    def logged_frames(self) -> list[dict]:
        """两份持久日志的顺序合集（仅测试断言用）。"""
        return list(self.s2r.log) + list(self.r2s.log)
