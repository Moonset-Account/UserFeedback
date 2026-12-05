"""会话帧定义与 JSON 编解码。

所有帧都是不可变 dataclass，字节偏移按全局累计字节编号，跨代延续：
新代从封口线（seal offset）继续编号，而不是从 0 重新开始。

帧种类与方向：
    发送端 -> 接收端: DATA, SEAL
    接收端 -> 发送端: ACK, GRANT, PAUSE, RESUME
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field

DATA = "DATA"
ACK = "ACK"
GRANT = "GRANT"
PAUSE = "PAUSE"
SEAL = "SEAL"
RESUME = "RESUME"

KINDS = frozenset({DATA, ACK, GRANT, PAUSE, SEAL, RESUME})


class FrameError(ValueError):
    """帧格式/编解码错误。"""


@dataclass(frozen=True, kw_only=True)
class Frame:
    kind: str = field(default="")
    gen: int = 0  # 代编号（generation），每次暂停/恢复 +1

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise FrameError(f"unknown frame kind: {self.kind!r}")

    def to_dict(self) -> dict:
        raise NotImplementedError


@dataclass(frozen=True, kw_only=True)
class DataFrame(Frame):
    offset: int = 0
    data: bytes = b""

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", DATA)

    def to_dict(self) -> dict:
        return {
            "kind": DATA,
            "gen": self.gen,
            "offset": self.offset,
            "data": base64.b64encode(self.data).decode("ascii"),
        }


@dataclass(frozen=True, kw_only=True)
class AckFrame(Frame):
    ack: int = 0  # 接收端已消费到的累计字节边界（确认已消费）

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", ACK)

    def to_dict(self) -> dict:
        return {"kind": ACK, "gen": self.gen, "ack": self.ack}


@dataclass(frozen=True, kw_only=True)
class GrantFrame(Frame):
    granted: int = 0  # 本代内累计授予的字节上界

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", GRANT)

    def to_dict(self) -> dict:
        return {"kind": GRANT, "gen": self.gen, "granted": self.granted}


@dataclass(frozen=True, kw_only=True)
class PauseFrame(Frame):
    nonce: int = 0  # 本次暂停握手的标识，SEAL/RESUME 必须携带同一个 nonce
    seal: int = 0  # 接收端提议的封口线上界

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", PAUSE)

    def to_dict(self) -> dict:
        return {
            "kind": PAUSE,
            "gen": self.gen,
            "nonce": self.nonce,
            "seal": self.seal,
        }


@dataclass(frozen=True, kw_only=True)
class SealFrame(Frame):
    nonce: int = 0
    seal: int = 0  # 发送端确认的精确封口线（<= PauseFrame.seal）

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", SEAL)

    def to_dict(self) -> dict:
        return {
            "kind": SEAL,
            "gen": self.gen,
            "nonce": self.nonce,
            "seal": self.seal,
        }


@dataclass(frozen=True, kw_only=True)
class ResumeFrame(Frame):
    nonce: int = 0
    granted: int = 0  # 新代累计额度基线 = 接收端 consumed + window
    window: int = 0  # 本次恢复新授予的窗口

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", RESUME)

    def to_dict(self) -> dict:
        return {
            "kind": RESUME,
            "gen": self.gen,
            "nonce": self.nonce,
            "granted": self.granted,
            "window": self.window,
        }


_FRAME_CLASSES = {
    DATA: DataFrame,
    ACK: AckFrame,
    GRANT: GrantFrame,
    PAUSE: PauseFrame,
    SEAL: SealFrame,
    RESUME: ResumeFrame,
}


def frame_to_dict(frame: Frame) -> dict:
    if not isinstance(frame, Frame):
        raise FrameError(f"not a frame: {frame!r}")
    return frame.to_dict()


def frame_from_dict(obj: dict) -> Frame:
    if not isinstance(obj, dict):
        raise FrameError("frame payload must be a JSON object")
    kind = obj.get("kind")
    cls = _FRAME_CLASSES.get(kind)
    if cls is None:
        raise FrameError(f"unknown frame kind: {kind!r}")
    try:
        if kind == DATA:
            return DataFrame(
                gen=int(obj["gen"]),
                offset=int(obj["offset"]),
                data=base64.b64decode(obj["data"], validate=True),
            )
        if kind == ACK:
            return AckFrame(gen=int(obj["gen"]), ack=int(obj["ack"]))
        if kind == GRANT:
            return GrantFrame(gen=int(obj["gen"]), granted=int(obj["granted"]))
        if kind in (PAUSE, SEAL):
            return cls(
                gen=int(obj["gen"]),
                nonce=int(obj["nonce"]),
                seal=int(obj["seal"]),
            )
        # RESUME
        return ResumeFrame(
            gen=int(obj["gen"]),
            nonce=int(obj["nonce"]),
            granted=int(obj["granted"]),
            window=int(obj["window"]),
        )
    except FrameError:
        raise
    except (KeyError, TypeError, ValueError) as exc:
        raise FrameError(f"malformed {kind} frame: {exc}") from exc
