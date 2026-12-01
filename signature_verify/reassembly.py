"""采样分包还原与抬笔切笔。

约定：

* 每个 :class:`Packet` 携带 ``session_id``（会话）、``seq``（序号）、若干
  采样点和一个 ``pen_up`` 标记。
* 同一序号的包可重送：载荷完全一致视为重传，静默去重；载荷不一致即
  "重号异文"，只给出采样不完整。
* 序号按整数排列，去重后覆盖 ``min(seq) .. max(seq)``；中间缺号即
  "缺包"，同样只给出采样不完整（不猜测缺失内容）。
* 不属于同一个会话的包不能混拼。
* 按到达顺序累积点，遇到 ``pen_up`` 包即把当前缓冲切成一笔（空笔忽略）。
  还原结束后若仍有未闭合缓冲（最后一个包没有抬笔标记），采样不完整。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .geometry import Point


@dataclass(frozen=True)
class Packet:
    """一个采样分包。

    ``points`` 中的元素可以是 :class:`~signature_verify.geometry.Point` 或
    普通 ``(x, y)`` 元组，构造时统一转换。
    """

    session_id: str
    seq: int
    points: tuple[Point, ...] = ()
    pen_up: bool = False

    def __post_init__(self) -> None:
        # frozen dataclass 中用 object.__setattr__ 做一次性归一化。
        coerced = tuple(Point.coerce(p) for p in self.points)
        object.__setattr__(self, "points", coerced)

    def payload(self) -> tuple[tuple[Point, bool], ...]:
        """用于重传比对的完整载荷（点序列 + 抬笔标记）。"""
        return tuple((p, self.pen_up) for p in self.points)


@dataclass(frozen=True)
class Reassembly:
    """分包还原结果。

    * ``complete`` 为 ``True`` 时 ``strokes`` 是按抬笔标记切好的点列；
    * 为 ``False`` 时 ``reason`` 给出采样不完整的原因，``strokes`` 仅含
      在发现问题之前已经闭合的笔划（可能为空）。
    """

    complete: bool
    reason: str = ""
    session_id: str | None = None
    strokes: tuple[tuple[Point, ...], ...] = field(default_factory=tuple)


def _fail(reason: str, session_id: str | None,
          strokes: list[tuple[Point, ...]]) -> Reassembly:
    return Reassembly(
        complete=False,
        reason=reason,
        session_id=session_id,
        strokes=tuple(strokes),
    )


def reassemble(packets) -> Reassembly:
    """按会话及序号还原分包，并按抬笔标记切笔。

    参数:
        packets: :class:`Packet` 的可迭代对象，允许乱序与重送。

    返回:
        :class:`Reassembly`。任何完整性问题都表现为
        ``complete=False`` 加一句原因，绝不抛异常、绝不猜测数据。
    """
    packets = list(packets)
    if not packets:
        return Reassembly(complete=False, reason="没有收到任何采样包")

    sessions = {p.session_id for p in packets}
    if len(sessions) != 1:
        return _fail(
            "采样包属于多个会话，无法还原为一次签认: "
            + ", ".join(sorted(str(s) for s in sessions)),
            None,
            [],
        )
    session_id = packets[0].session_id

    # 同序号去重 / 重号异文检测。
    by_seq: dict[int, Packet] = {}
    for pkt in packets:
        prev = by_seq.get(pkt.seq)
        if prev is None:
            by_seq[pkt.seq] = pkt
            continue
        if prev.payload() != pkt.payload():
            return _fail(
                f"序号 {pkt.seq} 出现重号异文，采样不完整",
                session_id,
                [],
            )
        # 完全一致的重传：保留先到的即可。

    seqs = sorted(by_seq)
    lo, hi = seqs[0], seqs[-1]
    expected = set(range(lo, hi + 1))
    missing = sorted(expected.difference(by_seq))
    if missing:
        return _fail(
            "序号 " + ", ".join(str(s) for s in missing) + " 缺包，采样不完整",
            session_id,
            [],
        )

    # 序号连续后按序回放，累积点并在抬笔处切笔。
    strokes: list[tuple[Point, ...]] = []
    buffer: list[Point] = []
    for seq in seqs:
        pkt = by_seq[seq]
        buffer.extend(pkt.points)
        if pkt.pen_up:
            if buffer:
                strokes.append(tuple(buffer))
                buffer = []

    if buffer:
        return _fail(
            "最后一笔缺少抬笔标记，采样不完整",
            session_id,
            strokes,
        )
    if not strokes:
        return _fail("没有还原出任何非空笔划，采样不完整", session_id, [])

    return Reassembly(
        complete=True,
        session_id=session_id,
        strokes=tuple(strokes),
    )
