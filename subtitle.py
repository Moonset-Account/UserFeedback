"""流式字幕字符引用解码器。

字幕样本使用 UTF-8 编码，竖线 ``|`` 分隔片段。正文支持：

* 十进制字符引用，如 ``&#65;`` -> ``A``
* 十六进制字符引用，如 ``&#x9FA5;`` -> ``龥``
* 三个命名引用：``&amp;`` -> ``&``、``&lt;`` -> ``<``、``&gt;`` -> ``>``
* 未知名字原样显示，例如 ``&none;``

解码只做一次：解码产物即使在后续片段中拼出另一个引用形状，也不会被
二次解析。完整引用在分号抵达的块立即可读；引用可以跨片段拼接，后续
片段的延迟不影响已完整片段的显示。

事件与参考材料 P09.py 同构，为 ``[偏移, ["text", 字符]]`` 或
``[偏移, ["end"]]``。偏移是输入的累计 UTF-8 字节位置（竖线本身也占
1 字节）。事件按“选项（option）”分组：

* 每个独立普通字面字符各自成组，偏移为该字符自身的落定位置；
* 每个引用（合法或非法）与其紧随的连续字面字符构成一个组，组内所有
  文本事件共享该组在输入中的结束偏移；当后续字面字符继续到来时，
  该组的结束偏移随之推进。
"""

from __future__ import annotations

import base64
import json
import sys
from typing import List, Sequence, Tuple

__all__ = ["SubtitleDecoder", "decode_wire", "decode_text", "WireEvent"]

WireEvent = List[object]

_NAMED_ENTITIES = {"amp": "&", "lt": "<", "gt": ">"}


class SubtitleDecoder:
    """按片段（竖线分隔）增量消费字幕字节。

    典型用法::

        dec = SubtitleDecoder()
        for block in wire.split(b"|"):
            dec.feed(block)
            dec.end_block()
        dec.finish()
        events = dec.events
    """

    def __init__(self) -> None:
        self.events: List[WireEvent] = []
        # 已消费输入的累计 UTF-8 字节长度（竖线分隔符也计入）。
        self._byte_len = 0
        # 引用识别状态机。
        self._state = "text"
        self._candidate: List[str] = []
        # 活跃引用组的字符（引用解码/降级结果 + 紧随的连续字面字符）。
        # 该组尚未固化：每追加一个字面字符，其事件偏移都会推进。
        self._active: List[str] = []
        # 活跃组对应的事件在 self.events 中的起始下标。
        self._active_start = -1
        # 活跃组是否为命名引用（amp/lt/gt）解码产生、可继续吸收字面的组。
        # 仅命名引用解码出的 &/< /> 会与紧随的引用形状字面（如 lt;、
        # amp;）合并为同一 option（&amp;lt; -> 整组 &lt;）；数值引用和
        # 未知名字组都不吸收，其后字面各自独立成组。
        self._active_absorbing = False

    # ------------------------------------------------------------------
    # 公共 API
    # ------------------------------------------------------------------
    def feed(self, block: "str | bytes | bytearray") -> List[WireEvent]:
        """喂入一个竖线片段（不含竖线本身），返回本次产生的事件。"""
        if isinstance(block, (bytes, bytearray)):
            text = bytes(block).decode("utf-8")
        else:
            text = str(block)

        start = len(self.events)
        for ch in text:
            self._byte_len += len(ch.encode("utf-8"))
            if self._state == "text":
                if ch == "&":
                    # 新引用开始：固化此前的活跃引用组。
                    self._finalize_active()
                    self._state = "amp"
                    self._candidate = ["&"]
                elif (
                    self._active
                    and self._active_absorbing
                    and self._absorbs(ch)
                ):
                    # 命名引用解码出的 &/< /> 之后，紧随的字面若能延续出
                    # 另一个引用形状（如 &amp; 后接 lt; 拼出 &lt;），则并入
                    # 同一 option 组，组结束偏移推进到当前字符。
                    self._active.append(ch)
                    self._append_active(ch)
                    self._refresh_active()
                else:
                    # 独立普通字面字符：先固化活跃组，再单字符成组。
                    self._finalize_active()
                    self.events.append([self._byte_len, ["text", ch]])
            elif self._state == "amp":
                self._candidate.append(ch)
                if ch == "#":
                    self._state = "numeric"
                elif ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
                    self._state = "named"
                else:
                    # 形如 &&、&; 、&a 后遇空格等，不是引用：
                    # 候选整体降级为一个活跃引用组。
                    self._downgrade_candidate()
            elif self._state == "numeric":
                self._candidate.append(ch)
                if ch == ";":
                    self._resolve_numeric()
                elif self._is_numeric_char(ch):
                    pass
                else:
                    # 数值引用中出现非法字符，候选降级为普通字面组。
                    self._downgrade_candidate()
            else:  # named
                self._candidate.append(ch)
                if ch == ";":
                    name = "".join(self._candidate[1:-1])
                    if name in _NAMED_ENTITIES:
                        # 合法命名引用：解码结果成为可持续吸收字面的活跃组。
                        self._begin_active(_NAMED_ENTITIES[name], absorbing=True)
                    else:
                        # 未知名字原样显示，整体成为活跃引用组。
                        self._downgrade_candidate()
                    self._reset_candidate()
                elif ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
                    pass
                else:
                    # 名字中出现非法字符：候选降级为普通字面组。
                    self._downgrade_candidate()

        return [list(ev) for ev in self.events[start:]]

    def end_block(self) -> List[WireEvent]:
        """标记一个片段结束（对应线上的一个 ``|``）。"""
        self._finalize_active()
        # 竖线分隔符本身占 1 个字节，参考材料中 add('|') 后记录长度。
        self._byte_len += 1
        event: WireEvent = [self._byte_len, ["end"]]
        self.events.append(event)
        return [event]

    def finish(self) -> List[WireEvent]:
        """流结束：仍不完整的引用按原字面量输出。"""
        if self._state != "text":
            self._downgrade_candidate()
        self._finalize_active()
        return []

    # ------------------------------------------------------------------
    # 内部实现
    # ------------------------------------------------------------------
    def _reset_candidate(self) -> None:
        self._state = "text"
        self._candidate = []

    def _begin_active(self, first_or_chars, absorbing: bool = False) -> None:
        """以引用解码/降级结果开启一个活跃引用组。

        absorbing=True 仅用于合法命名引用（amp/lt/gt），其解码出的
        ``&``/``<``/``>`` 可继续吸收拼出引用形状的字面（如 ``lt;``）；
        False 用于数值引用与未知名字/非法引用，其后字面各自独立成组。
        """
        chars = [first_or_chars] if isinstance(first_or_chars, str) else list(first_or_chars)
        self._active = chars
        self._active_start = len(self.events)
        self._active_absorbing = absorbing
        for ch in chars:
            self.events.append([self._byte_len, ["text", ch]])

    def _append_active(self, ch: str) -> None:
        """为活跃组追加一个字面字符事件。"""
        self.events.append([self._byte_len, ["text", ch]])

    def _refresh_active(self) -> None:
        """活跃组追加字面字符后，把组内所有事件偏移推进到当前位置。"""
        if self._active_start < 0:
            return
        end = self._active_start + len(self._active)
        for idx in range(self._active_start, end):
            self.events[idx][0] = self._byte_len

    def _absorbs(self, ch: str) -> bool:
        """判定活跃命名引用组是否应继续吸收字面字符 ch。

        仅当组首字符是 ``&`` 且后续字面正在拼出一个合法名字引用形状
        （字母序列后接分号，如 ``lt;``、``amp;``、``gt;``）时才吸收；
        一旦该形状闭合（分号）或被破坏，即停止吸收。
        """
        if not self._active or self._active[0] != "&":
            return False
        tail = "".join(self._active[1:])
        if tail == "":
            # & 之后期待名字首字母。
            return ("a" <= ch <= "z") or ("A" <= ch <= "Z")
        if tail.isalpha():
            # 名字字母序列中：字母继续累积，分号闭合引用形状。
            if ch.isalpha():
                return True
            if ch == ";":
                return True
            return False
        # 已含非字母（形状已闭合或被破坏），不再吸收。
        return False

    def _finalize_active(self) -> None:
        """固化活跃引用组：此后它的偏移不再变化。"""
        self._active = []
        self._active_start = -1
        self._active_absorbing = False

    def _downgrade_candidate(self) -> None:
        """把未构成合法引用的候选字符整体作为一个活跃引用组。"""
        # 未知名字/非法引用不吸收后续字面，其后字符各自独立成组。
        self._begin_active(list(self._candidate), absorbing=False)
        self._reset_candidate()

    def _resolve_numeric(self) -> None:
        body = "".join(self._candidate[2:-1])  # 去掉 &# 前缀和分号
        value = None
        if body:
            try:
                if body[0] in ("x", "X"):
                    digits = body[1:]
                    if digits:
                        value = int(digits, 16)
                else:
                    value = int(body, 10)
            except ValueError:
                value = None

        if value is not None and self._encodable(value):
            # 合法数值引用：解码结果成为活跃引用组。
            self._begin_active(chr(value))
        else:
            # 非法或无法编码的数值引用原样显示，成为活跃引用组。
            self._downgrade_candidate()
        self._reset_candidate()

    @staticmethod
    def _is_numeric_char(ch: str) -> bool:
        if "0" <= ch <= "9":
            return True
        if "a" <= ch <= "f" or "A" <= ch <= "F":
            return True
        if ch in ("x", "X"):
            return True
        return False

    @staticmethod
    def _encodable(value: int) -> bool:
        if value < 0 or value > 0x10FFFF:
            return False
        if 0xD800 <= value <= 0xDFFF:
            return False
        try:
            chr(value).encode("utf-8")
        except (ValueError, OverflowError):
            return False
        return True


def _split_wire(wire: "str | bytes | bytearray") -> Tuple[List[bytes], bool]:
    """按竖线切分，保留空片段；返回 (片段列表, 是否以竖线结尾)。"""
    raw = wire.encode("utf-8") if isinstance(wire, str) else bytes(wire)
    terminated = raw.endswith(b"|")
    parts = raw.split(b"|")
    if terminated:
        parts.pop()  # 结尾竖线只产生 end，不产生额外空片段
    return parts, terminated


def decode_wire(wire: "str | bytes | bytearray") -> List[WireEvent]:
    """解码整条字幕线，返回与参考材料同构的事件列表。"""
    raw = wire.encode("utf-8") if isinstance(wire, str) else bytes(wire)
    if not raw:
        return []  # 空线没有任何片段，也没有竖线。
    decoder = SubtitleDecoder()
    blocks, terminated = _split_wire(raw)
    for index, block in enumerate(blocks):
        decoder.feed(block)
        if not terminated and index == len(blocks) - 1:
            # 无结尾竖线：先把悬空引用按字面刷新，再补 end。
            decoder.finish()
        decoder.end_block()
    if terminated:
        decoder.finish()
    return decoder.events


def decode_text(wire: "str | bytes | bytearray") -> str:
    """便捷函数：返回按竖线切分、逐片段解码后的纯文本（以 ``|`` 连接）。"""
    raw = wire.encode("utf-8") if isinstance(wire, str) else bytes(wire)
    if not raw:
        return ""
    decoder = SubtitleDecoder()
    blocks, _terminated = _split_wire(raw)
    decoded_blocks: List[str] = []
    for block in blocks:
        produced = decoder.feed(block)
        decoded_blocks.append("".join(
            event[1][1] for event in produced if event[1][0] == "text"  # type: ignore[index]
        ))
        decoder.end_block()
    decoder.finish()
    return "|".join(decoded_blocks)


def _main(argv: Sequence[str]) -> int:
    if len(argv) > 1:
        raw = base64.b64decode(argv[1])
    else:
        payload = json.load(sys.stdin)
        raw = base64.b64decode(payload["wire_base64"])
    print(json.dumps({"events": decode_wire(raw)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
