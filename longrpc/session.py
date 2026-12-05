"""双端会话状态机。

三条记账边界（均为全局累计字节数，跨代延续）：
    发送端:
        sent    —— 已经发送：DATA 帧已离开发送端的字节边界
        acked   —— 确认已消费：接收端 ACK 回告、对端应用已消费的边界
    接收端:
        recv    —— 已经收到：连续、无缺口到达接收端的字节边界
        consumed —— 应用已经取走的字节边界（ACK 回告的就是它）

代（generation）与封口线：
    每次暂停握手把某一条旧代在途数据封在 seal 偏移处，恢复后新代从 seal
    继续编号（偏移不回零）。控制帧带 nonce 标识同一轮握手。

额度（累计字节额度）：
    代内 GRANT.granted 单调不减，发送端须满足 sent <= granted。
    RESUME 允许把新代 granted 基线重置为 consumed + window，该值可以小于
    发送端尚未被消费的积压上界。此时发送端进入 drain_first 模式：积压
    （sent - acked）清空之前不允许新增发送，只等 ACK 消化积压。

所有 on_* / on_frame 处理对重复帧幂等，乱序控制帧按 nonce/代判定后
缓存或忽略，可直接用同一份持久帧日志重放。
"""

from __future__ import annotations

import base64
import hashlib
from collections import deque
from enum import Enum

from .frames import (
    ACK,
    DATA,
    GRANT,
    PAUSE,
    RESUME,
    SEAL,
    AckFrame,
    DataFrame,
    Frame,
    GrantFrame,
    PauseFrame,
    ResumeFrame,
    SealFrame,
    frame_from_dict,
    frame_to_dict,
)

SNAPSHOT_VERSION = 1


class ProtocolError(Exception):
    """违反协议的帧（代不匹配、偏移回退、封口冲突等）。"""


class State(Enum):
    OPEN = "OPEN"
    PAUSING = "PAUSING"  # 已发起/收到暂停，等待旧代封口数据排空
    PAUSED = "PAUSED"  # 封口完成、解码器暂停


def _b64e(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _b64d(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"), validate=True)


class _BaseSession:
    kind = "base"

    def __init__(self, frame_size: int = 1024) -> None:
        if frame_size <= 0:
            raise ValueError("frame_size must be positive")
        self.frame_size = frame_size
        self.gen = 0
        self.state = State.OPEN
        # 待发出的帧（握手/ACK/GRANT/RESUME/DATA 都经 outbox 出去）
        self.outbox: deque[Frame] = deque()
        # 应用可见的暂停次数（两端对同一 nonce 各记一次）
        self.pause_count = 0

    # ---- 快照 / 恢复 -------------------------------------------------
    def snapshot(self) -> dict:
        raise NotImplementedError

    def _common_snapshot(self) -> dict:
        return {
            "version": SNAPSHOT_VERSION,
            "kind": self.kind,
            "frame_size": self.frame_size,
            "gen": self.gen,
            "state": self.state.name,
            "outbox": [frame_to_dict(f) for f in self.outbox],
            "pause_count": self.pause_count,
        }

    def _restore_common(self, snap: dict) -> None:
        if snap.get("version") != SNAPSHOT_VERSION:
            raise ProtocolError("unsupported snapshot version")
        if snap.get("kind") != self.kind:
            raise ProtocolError("snapshot kind mismatch")
        self.frame_size = int(snap["frame_size"])
        self.gen = int(snap["gen"])
        self.state = State[snap["state"]]
        self.outbox = deque(frame_from_dict(f) for f in snap["outbox"])
        self.pause_count = int(snap["pause_count"])

    @classmethod
    def restore(cls, snap: dict) -> "_BaseSession":
        kind = snap.get("kind")
        target = SenderSession if kind == "sender" else ReceiverSession
        if cls is not _BaseSession and cls is not target:
            raise ProtocolError("snapshot kind mismatch")
        session = target.__new__(target)
        target._init_empty(session, frame_size=int(snap["frame_size"]))
        session._load(snap)
        return session

    def on_frame(self, frame: Frame) -> None:
        """统一入口：按帧种类分派，重复/乱序帧安全。"""
        raise NotImplementedError

    def drain_outbox(self) -> list[Frame]:
        """取出全部待发帧（测试链路据此持久化并投递）。"""
        frames = list(self.outbox)
        self.outbox.clear()
        return frames


class SenderSession(_BaseSession):
    """长连 RPC 发送端。"""

    kind = "sender"

    def __init__(self, frame_size: int = 1024, initial_grant: int = 0) -> None:
        super().__init__(frame_size=frame_size)
        self._init_empty(self, frame_size, initial_grant)

    @staticmethod
    def _init_empty(session: "SenderSession", frame_size: int, initial_grant: int = 0) -> None:
        _BaseSession.__init__(session, frame_size=frame_size)
        # 三条边界里发送端负责的两条
        session.sent = 0  # 已经发送
        session.acked = 0  # 确认已消费（对端应用已消费）
        # 应用已 offer、尚未发出的字节流
        session.pending = bytearray()
        # 累计字节额度（代内单调；RESUME 可重置基线）
        session.granted = int(initial_grant)
        # 暂停握手
        session.pause_nonce = 0  # 当前/最近一轮握手 nonce
        session.proposed_seal = None  # 对端提议的封口上界
        session.seal = None  # 已确认的旧代封口线（可在上界内随 pending 延伸）
        session._seal_emitted = -1  # 已发 SEAL 的封口值；-1 表示本轮尚未发
        # 恢复后“先消化积压再新增发送”
        session.drain_first = False
        # 已处理过的 RESUME nonce（重放去重）
        session._resumed_nonces: set[int] = set()

    # ---- 应用接口 ----------------------------------------------------
    def offer(self, data: bytes | bytearray | memoryview) -> int:
        """应用提交待发字节，返回接收的字节数（暂停期间也可缓存）。"""
        data = bytes(data)
        self.pending.extend(data)
        self.pump()
        return len(data)

    @property
    def backlog(self) -> int:
        """尚未被对端消费的在途/积压字节（含未发出部分）。"""
        return self.sent - self.acked + len(self.pending)

    def pump(self) -> None:
        """按当前状态、封口线与额度尽量切帧发送（幂等，无额度即不发）。

        OPEN 正常发送；PAUSING 把封口线以内的旧代数据先全部切帧，再在
        最后发一条 SEAL（新 pending 可在对端提议上界内延伸封口）；PAUSED
        不发。SEAL 永远排在对应 DATA 之后，且仅当封口线大于上一条已发
        SEAL（_seal_emitted）时才重发，避免小封口先于延伸 DATA 到达。
        """
        if self.state == State.PAUSED:
            return
        # PAUSING 态：把新到 pending 纳入封口，但不越过提议上界与额度
        if self.state == State.PAUSING and self.pending:
            target = min(
                self.proposed_seal,
                self.granted,
                self.sent + len(self.pending),
            )
            if target > (self.seal or 0):
                self.seal = target
        # PAUSING 态：若封口线已超过最近一条 SEAL 反映的值，撤掉 outbox
        # 里待发的旧 SEAL，等本轮 DATA 切完后补发；否则原样保留
        if self.state == State.PAUSING and self.seal > self._seal_emitted:
            self.outbox = deque(
                f
                for f in self.outbox
                if not (isinstance(f, SealFrame) and f.nonce == self.pause_nonce)
            )
        offset = self.sent
        while self.pending:
            if self.drain_first:
                # 恢复额度小于历史积压：先消化积压，积压清空后才允许新发送
                if self.sent - self.acked > 0:
                    break
                self.drain_first = False
            limit = self.granted
            if self.seal is not None:
                # PAUSING：硬封口；OPEN 下 seal 为 None 不受限
                limit = min(limit, self.seal)
            if offset >= limit:
                break
            size = min(self.frame_size, limit - offset, len(self.pending))
            if size <= 0:
                break
            payload = bytes(self.pending[:size])
            del self.pending[:size]
            self.outbox.append(DataFrame(gen=self.gen, offset=offset, data=payload))
            offset += size
            self.sent = offset
        # 封口线有新增量（超过最近一条 SEAL 反映的值）时才需要补发；
        # 若 outbox 里已有一条对应当前 seal 的待发 SEAL，则保持不动
        has_pending_seal = any(
            isinstance(f, SealFrame)
            and f.nonce == self.pause_nonce
            and f.seal == self.seal
            for f in self.outbox
        )
        if (
            self.state == State.PAUSING
            and self.seal is not None
            and self.seal > self._seal_emitted
            and not has_pending_seal
        ):
            self._emit_seal_if_pausing()
            self._seal_emitted = self.seal

    def _emit_seal_if_pausing(self) -> None:
        if self.state != State.PAUSING or self.seal is None:
            return
        # SEAL 排在本轮 DATA 之后；封口线即对端需要收齐的旧代上界
        self.outbox.append(
            SealFrame(gen=self.gen, nonce=self.pause_nonce, seal=self.seal)
        )

    # ---- 帧处理 ------------------------------------------------------
    def on_frame(self, frame: Frame) -> None:
        if isinstance(frame, AckFrame):
            self._on_ack(frame)
        elif isinstance(frame, GrantFrame):
            self._on_grant(frame)
        elif isinstance(frame, PauseFrame):
            self._on_pause(frame)
        elif isinstance(frame, ResumeFrame):
            self._on_resume(frame)
        else:
            raise ProtocolError(f"sender cannot accept frame kind {frame.kind}")

    def _on_ack(self, frame: AckFrame) -> None:
        if frame.ack > self.sent:
            raise ProtocolError("ack beyond sent boundary")
        if frame.ack < self.acked:
            # 重放/乱序的旧 ACK：累计确认取最大值，过期帧安全忽略
            return
        # 重复 ACK：边界相同，幂等忽略；相同则赋值无副作用
        self.acked = frame.ack
        # 旧代封口线内数据已全部发出并被对端消费 -> 封口完成。
        # pending 里可能还剩受额度限制、发不出去的字节，它们留给恢复后的
        # 新代发送，不阻塞当前封口完成。
        if (
            self.state == State.PAUSING
            and self.seal is not None
            and self.acked >= self.seal
            and self.sent >= self.seal
        ):
            self.state = State.PAUSED
        elif self.state == State.OPEN:
            # ACK 可能把 drain_first 的积压消化掉
            self.pump()

    def _on_grant(self, frame: GrantFrame) -> None:
        if frame.gen != self.gen:
            # 旧代迟到 GRANT：新代额度以 RESUME 为准，安全忽略（乱序控制帧）
            return
        if frame.granted < self.granted:
            # 重放/乱序的旧 GRANT：累计额度按 max 收敛，过期帧安全忽略
            return
        self.granted = frame.granted
        if self.state == State.OPEN:
            self.pump()

    def _on_pause(self, frame: PauseFrame) -> None:
        # 过期握手的乱序/重放帧最先判定，避免用旧封口线检查新的 sent 边界
        if frame.nonce < self.pause_nonce:
            return
        if frame.seal < self.sent:
            raise ProtocolError("pause seal cannot be below sent boundary")
        if self.state == State.PAUSING:
            if frame.nonce != self.pause_nonce:
                raise ProtocolError("overlapping pause with different nonce")
            # 重复 PAUSE：幂等忽略（SEAL 已发或待发，重放即可）
            return
        if self.state == State.PAUSED:
            if frame.nonce != self.pause_nonce:
                raise ProtocolError("new pause while still paused")
            return  # 重放
        # OPEN
        if frame.nonce == self.pause_nonce and frame.nonce in self._resumed_nonces:
            return  # 已恢复握手的旧 PAUSE 重放，忽略
        # OPEN -> PAUSING：记录对端提议上界；封口线在 pump 阶段按实际
        # 待发数据一次性确认，避免先报小封口、再延伸导致对端越界判定
        self.pause_nonce = frame.nonce
        self.state = State.PAUSING
        self.proposed_seal = frame.seal
        self.seal = min(frame.seal, self.sent + len(self.pending))
        self._seal_emitted = -1
        self.pause_count += 1
        self.pump()  # 计算封口线并把封口线内旧代数据发完，SEAL 由 pump 发出
        # 进入 PAUSING 后仍可能有旧代数据在封口上界内纳入封口，因此不立即
        # PAUSED；统一由 _on_ack 在 ACK 到封口线、封口内数据发完且无排队时
        # 推进到 PAUSED。

    def _on_resume(self, frame: ResumeFrame) -> None:
        if frame.nonce == self.pause_nonce and frame.nonce in self._resumed_nonces:
            return  # 重放：同一轮恢复已处理
        if self.state == State.OPEN and frame.nonce in self._resumed_nonces:
            return  # 重启后重放旧 RESUME
        if frame.nonce < self.pause_nonce:
            return  # 过期握手的迟到帧，忽略
        if frame.nonce != self.pause_nonce:
            raise ProtocolError("resume nonce does not match pause handshake")
        if self.state not in (State.PAUSING, State.PAUSED):
            raise ProtocolError("resume without an active pause")
        if frame.granted < self.acked:
            raise ProtocolError("resume grant below consumed boundary")
        if frame.window < 0:
            raise ProtocolError("negative resume window")
        # 新代接着封口线编号：偏移不回零，代 +1
        self._resumed_nonces.add(frame.nonce)
        self.gen += 1
        self.state = State.OPEN
        self.granted = frame.granted  # 允许小于 sent（积压尚未消费）
        # 额度小于尚未消费的历史积压：先消化积压再新增发送
        self.drain_first = self.granted < self.sent
        self.seal = None
        self.proposed_seal = None
        self._seal_emitted = -1
        self.pump()

    # ---- 快照 --------------------------------------------------------
    def snapshot(self) -> dict:
        snap = self._common_snapshot()
        snap.update(
            {
                "sent": self.sent,
                "acked": self.acked,
                "pending": _b64e(bytes(self.pending)),
                "granted": self.granted,
                "pause_nonce": self.pause_nonce,
                "proposed_seal": self.proposed_seal,
                "seal": self.seal,
                "seal_emitted": self._seal_emitted,
                "drain_first": self.drain_first,
                "resumed_nonces": sorted(self._resumed_nonces),
            }
        )
        return snap

    def _load(self, snap: dict) -> None:
        self._restore_common(snap)
        self.sent = int(snap["sent"])
        self.acked = int(snap["acked"])
        self.pending = bytearray(_b64d(snap["pending"]))
        self.granted = int(snap["granted"])
        self.pause_nonce = int(snap["pause_nonce"])
        self.proposed_seal = (
            None
            if snap.get("proposed_seal") is None
            else int(snap["proposed_seal"])
        )
        self.seal = None if snap["seal"] is None else int(snap["seal"])
        self._seal_emitted = int(snap.get("seal_emitted", -1))
        self.drain_first = bool(snap["drain_first"])
        self._resumed_nonces = set(int(n) for n in snap["resumed_nonces"])


class ReceiverSession(_BaseSession):
    """长连 RPC 接收端（解码器可暂停）。"""

    kind = "receiver"

    def __init__(self, frame_size: int = 1024, initial_window: int = 4096) -> None:
        super().__init__(frame_size=frame_size)
        self._init_empty(self, frame_size, initial_window)

    @staticmethod
    def _init_empty(
        session: "ReceiverSession", frame_size: int, initial_window: int = 4096
    ) -> None:
        _BaseSession.__init__(session, frame_size=frame_size)
        # 已经收到（连续无缺口）/ 确认已消费（应用取走）
        session.recv = 0
        session.consumed = 0
        # 已按 offset 落位但尚未被应用消费的乱序/待交付数据
        session.buffer: dict[int, bytes] = {}
        # 应用尚未取走的连续正文
        session.ready = bytearray()
        # 代内累计授予上界与流控窗口
        session.granted = 0
        session.window = int(initial_window)
        # 暂停握手
        session.pause_nonce = 0
        session.proposed_seal = None  # 本端提议上界
        session.seal = None  # 发送端确认的精确封口线
        # 重放去重：收到过的 DATA 偏移、已处理的 SEAL nonce
        session._seen_offsets: set[int] = set()
        # 已消费 DATA 的负载摘要（消费后原负载不再保留，摘要用于重放校验）
        session._payload_digest: dict[int, bytes] = {}
        session._sealed_nonces: set[int] = set()
        # 初始额度
        if initial_window > 0:
            session.granted = initial_window
            session.outbox.append(GrantFrame(gen=0, granted=session.granted))

    # ---- 应用接口 ----------------------------------------------------
    def pause_request(self) -> PauseFrame:
        """应用/解码器请求暂停：发起封口握手（重复调用幂等）。"""
        if self.state in (State.PAUSING, State.PAUSED):
            # 重放语义：返回本轮握手帧（调用方负责重投）
            return PauseFrame(
                gen=self.gen, nonce=self.pause_nonce, seal=self.proposed_seal
            )
        self.pause_nonce += 1
        self.state = State.PAUSING
        # 封口上界：对端最多可能发到哪里，就封到哪里
        self.proposed_seal = max(self.granted, self.recv)
        self.pause_count += 1
        frame = PauseFrame(
            gen=self.gen, nonce=self.pause_nonce, seal=self.proposed_seal
        )
        self.outbox.append(frame)
        return frame

    def resume(self, window: int) -> ResumeFrame:
        """应用请求恢复：新代从封口线编号，window 可小于历史积压。"""
        if window < 0:
            raise ProtocolError("negative resume window")
        if self.state != State.PAUSED:
            raise ProtocolError("can only resume from PAUSED")
        if self.seal is None or self.consumed != self.seal:
            raise ProtocolError("old generation not fully sealed before resume")
        new_grant = self.consumed + window
        frame = ResumeFrame(
            gen=self.gen + 1,
            nonce=self.pause_nonce,
            granted=new_grant,
            window=window,
        )
        self.gen += 1
        self.state = State.OPEN
        self.granted = new_grant
        self.window = window
        self.seal = None
        self.proposed_seal = None
        self.outbox.append(frame)
        return frame

    def read(self, max_bytes: int | None = None) -> bytes:
        """应用取走已连续到达的正文，并回 ACK / 追加 GRANT。"""
        if max_bytes is None:
            chunk = bytes(self.ready)
            self.ready.clear()
        else:
            if max_bytes < 0:
                raise ValueError("max_bytes must be non-negative")
            chunk = bytes(self.ready[:max_bytes])
            del self.ready[:max_bytes]
        if chunk:
            self.consumed += len(chunk)
            self.outbox.append(AckFrame(gen=self.gen, ack=self.consumed))
            self._grant_more()
            self._maybe_sealed()
        return chunk

    def _grant_more(self) -> None:
        """应用消费腾出窗口：代内累计额度只增不减。"""
        target = self.consumed + self.window
        if target > self.granted:
            self.granted = target
            self.outbox.append(GrantFrame(gen=self.gen, granted=self.granted))

    # ---- 帧处理 ------------------------------------------------------
    def on_frame(self, frame: Frame) -> None:
        if isinstance(frame, DataFrame):
            self._on_data(frame)
        elif isinstance(frame, SealFrame):
            self._on_seal(frame)
        else:
            raise ProtocolError(f"receiver cannot accept frame kind {frame.kind}")

    def _on_data(self, frame: DataFrame) -> None:
        if frame.gen < self.gen:
            # 旧代 DATA 的重放：数据已并入 recv/consumed，安全忽略
            return
        if frame.gen > self.gen:
            raise ProtocolError(
                f"data generation {frame.gen} ahead of current {self.gen}"
            )
        end = frame.offset + len(frame.data)
        # 先判重放：重启后旧代/当前代已处理帧会带着旧封口线重新到达
        if frame.offset < self.recv or frame.offset in self._seen_offsets:
            if frame.offset not in self._seen_offsets:
                raise ProtocolError("data overlaps already received boundary")
            if self._payload_digest.get(frame.offset) != hashlib.sha256(
                frame.data
            ).digest():
                raise ProtocolError("duplicate frame payload mismatch")
            return  # 幂等重放（无论是否越过已完成的旧封口线）
        # PAUSING 期间封口线允许随旧代数据向后延伸：数据上界以本端提议的
        # 封口上界 proposed_seal 与额度为准，当前 seal 只用于完成判定。
        if self.state == State.PAUSING:
            if self.proposed_seal is not None and end > self.proposed_seal:
                raise ProtocolError("data exceeds proposed seal upper bound")
        elif self.state == State.PAUSED:
            if self.seal is not None and end > self.seal:
                # 封口延伸：同代、未超提议上界的 DATA 合法（乱序下允许带
                # 空洞，先缓存等连续），退回 PAUSING 继续接收；越过提议
                # 上界才是真正的协议错误
                if (
                    self.proposed_seal is None
                    or end <= self.proposed_seal
                ):
                    self.state = State.PAUSING
                else:
                    raise ProtocolError("data crosses the sealed boundary")
        if end > self.granted:
            raise ProtocolError("data beyond granted window")
        self._seen_offsets.add(frame.offset)
        self._payload_digest[frame.offset] = hashlib.sha256(frame.data).digest()
        self.buffer[frame.offset] = frame.data
        self._advance()
        self._maybe_sealed()

    def _advance(self) -> None:
        """把连续落位的数据搬进 ready，推进“已经收到”边界。"""
        while self.recv in self.buffer:
            payload = self.buffer.pop(self.recv)
            self.ready.extend(payload)
            self.recv += len(payload)

    def _on_seal(self, frame: SealFrame) -> None:
        # 同一轮握手（PAUSING 或已短暂进入 PAUSED 但封口又被延伸）：
        # SEAL 可能因封口延伸而多次到达，统一按“只增不减、不越上界、
        # 不低于 recv”收敛；封口变大时从 PAUSED 退回 PAUSING
        if frame.nonce == self.pause_nonce and frame.nonce in self._sealed_nonces:
            if (
                self.proposed_seal is not None
                and frame.seal > self.proposed_seal
            ):
                raise ProtocolError("seal exceeds proposed upper bound")
            if self.seal is None:
                # 已进入后续代：旧封口已被 recv 覆盖，重放只能安全忽略
                if frame.seal > self.recv:
                    raise ProtocolError("replayed seal beyond received boundary")
                return
            # 乱序/重放的旧封口线（数据已收到更远处或更大 SEAL 已处理）：
            # 不高于当前 seal 就幂等忽略
            if frame.seal <= self.seal:
                return
            if frame.seal < self.recv:
                return
            self.seal = frame.seal
            self.state = State.PAUSING
            self._maybe_sealed()
            return
        if frame.nonce != self.pause_nonce:
            # 不属于任何在途握手的乱序/过期控制帧：忽略，等重放
            return
        if self.state != State.PAUSING:
            raise ProtocolError("seal while not pausing")
        if frame.seal > self.proposed_seal:
            raise ProtocolError("seal exceeds proposed upper bound")
        # 乱序下旧封口线可能在数据已收到更远处后才到：安全忽略即可
        if frame.seal < self.recv:
            return
        self._sealed_nonces.add(frame.nonce)
        self.seal = frame.seal
        self._maybe_sealed()

    def _maybe_sealed(self) -> None:
        """旧代在途数据全部收齐并消费到封口线 -> 进入 PAUSED。

        要求三项同时满足：处于 PAUSING、封口线内数据已全部连续收到
        （recv >= seal）、应用已消费到封口线（consumed >= seal）。
        只消费到一条较小封口线、但发送端仍可能延伸封口时保持 PAUSING。
        """
        if (
            self.state == State.PAUSING
            and self.seal is not None
            and self.recv >= self.seal
            and self.consumed >= self.seal
        ):
            self.state = State.PAUSED

    # ---- 快照 --------------------------------------------------------
    def snapshot(self) -> dict:
        snap = self._common_snapshot()
        snap.update(
            {
                "recv": self.recv,
                "consumed": self.consumed,
                "buffer": {str(off): _b64e(data) for off, data in self.buffer.items()},
                "ready": _b64e(bytes(self.ready)),
                "granted": self.granted,
                "window": self.window,
                "pause_nonce": self.pause_nonce,
                "proposed_seal": self.proposed_seal,
                "seal": self.seal,
                "seen_offsets": sorted(self._seen_offsets),
                "sealed_nonces": sorted(self._sealed_nonces),
                "payload_digest": {
                    str(off): _b64e(digest)
                    for off, digest in self._payload_digest.items()
                },
            }
        )
        return snap

    def _load(self, snap: dict) -> None:
        self._restore_common(snap)
        self.recv = int(snap["recv"])
        self.consumed = int(snap["consumed"])
        self.buffer = {
            int(off): _b64d(text) for off, text in snap["buffer"].items()
        }
        self.ready = bytearray(_b64d(snap["ready"]))
        self.granted = int(snap["granted"])
        self.window = int(snap["window"])
        self.pause_nonce = int(snap["pause_nonce"])
        self.proposed_seal = (
            None if snap["proposed_seal"] is None else int(snap["proposed_seal"])
        )
        self.seal = None if snap["seal"] is None else int(snap["seal"])
        self._seen_offsets = set(int(x) for x in snap["seen_offsets"])
        self._sealed_nonces = set(int(x) for x in snap["sealed_nonces"])
        self._payload_digest = {
            int(off): _b64d(text) for off, text in snap["payload_digest"].items()
        }
