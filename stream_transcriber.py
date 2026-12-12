"""流式 JSON 字符串转写器（P01 题实现）。

线流（wire）由若干个首尾相接的 JSON 字符串字面量组成，例如::

    "普通" "a\\"b" "\\uD83D\\uDE03"

转写端需要在任意字节片段到达时增量工作，并发出与随题参考材料 ``P01.py``
中 ``Pack.events`` 同构的事件流：

* ``["char", scalar]``：一个 Unicode 标量。普通 ASCII、原始 UTF-8 多字节
  字符、``\\t`` / ``\\"`` / ``\\\\`` 等转义都在词法单元完成时发出；
  跨两个 ``\\uXXXX`` 转义的补充字符（高位代理 + 低位代理）只在成对低位
  代理到齐后发出**一次**，值为合并后的标量（如 ``"😃"``），高位代理
  先到时不产生任何占位字符（不发 U+FFFD，也不发孤立代理项）。
* ``["end"]``：每个字符串的结束引号被消费时发出。

事件携带的 ``offset`` 与 ``P01.Pack`` 的记账约定一致：该事件对应词法单元
最后一个字节在**完整线流**中的 1 基结束偏移。因此无论调用方把线流切成
多大、多碎的片段（甚至逐字节、把代理对或 UTF-8 序列切到两个片段），
同一事件序列（含偏移）都完全相同。

典型用法::

    from stream_transcriber import StreamingTranscriber

    t = StreamingTranscriber()
    for chunk in fragments:
        events = t.feed(chunk)      # 本次片段中新发出的 Event 列表
    t.finish()                      # 校验流恰好完整结束
    print(t.events)

也可以使用便捷函数 :func:`transcribe_chunks` / :func:`transcribe_bytes`。
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Any, Iterable, Iterator, List, Optional, Sequence, Union

__all__ = [
    "Event",
    "StreamParseError",
    "IncompleteStreamError",
    "StreamingTranscriber",
    "StreamParser",
    "Transcriber",
    "TranscriptionResult",
    "transcribe_bytes",
    "transcribe_chunks",
    "transcribe",
    "parse_stream",
    "transcribe_bundle",
    "iter_events",
    "main",
]

# --- 常量 -------------------------------------------------------------------

_QUOTE = ord('"')          # 0x22
_BACKSLASH = ord('\\')     # 0x5C
_HEX_DIGITS = frozenset(b"0123456789abcdefABCDEF")

# JSON 单字符转义 -> Unicode 标量
_SIMPLE_ESCAPES = {
    ord('"'): '"',
    ord('\\'): '\\',
    ord('/'): '/',
    ord('b'): '\b',
    ord('f'): '\f',
    ord('n'): '\n',
    ord('r'): '\r',
    ord('t'): '\t',
}

_HIGH_SURROGATE_MIN = 0xD800
_HIGH_SURROGATE_MAX = 0xDBFF
_LOW_SURROGATE_MIN = 0xDC00
_LOW_SURROGATE_MAX = 0xDFFF
_SUPPLEMENTARY_BASE = 0x10000


class StreamParseError(ValueError):
    """线流不符合 JSON 字符串词法语法。"""


class IncompleteStreamError(StreamParseError):
    """流结束时仍有未完成的词法单元（半截转义 / 半截 UTF-8 / 未闭合字符串等）。"""


@dataclass(frozen=True)
class Event:
    """一个转写事件。

    ``offset`` 是触发该事件的词法单元最后一个字节在完整线流中的 1 基
    结束偏移；``kind`` 为 ``"char"`` 或 ``"end"``；``value`` 仅在
    ``kind == "char"`` 时为对应的 Unicode 标量字符串。
    """

    offset: int
    kind: str
    value: Optional[str] = None

    def pair(self) -> List[Any]:
        """返回与 ``P01.Pack.events`` 元素完全同构的 ``[offset, event]``。"""
        if self.kind == "char":
            if self.value is None:
                raise StreamParseError("char 事件缺少 value")
            return [self.offset, ["char", self.value]]
        if self.kind == "end":
            return [self.offset, ["end"]]
        raise StreamParseError(f"未知事件类型: {self.kind!r}")

    def reference_event(self) -> List[Any]:
        """返回内层事件列表 ``["char", value]`` / ``["end"]``。"""
        return self.pair()[1]

    def __iter__(self) -> Iterator[Any]:
        # 允许 ``offset, kind, value = event`` 式解包。
        yield self.offset
        yield self.kind
        yield self.value


@dataclass
class TranscriptionResult:
    """一次完整转写的结果。"""

    events: List[Event]
    wire_bytes: int
    string_count: int

    def pairs(self) -> List[List[Any]]:
        """返回 P01 参考格式的完整事件对列表。"""
        return [e.pair() for e in self.events]

    def char_values(self) -> List[str]:
        return [e.value for e in self.events if e.kind == "char"]

    def end_offsets(self) -> List[int]:
        return [e.offset for e in self.events if e.kind == "end"]


def _as_bytes(data: Union[bytes, bytearray, memoryview, str]) -> bytes:
    if isinstance(data, str):
        # 文本片段按 UTF-8 编码进入字节状态机；调用方若按码点切分文本，
        # 每个片段内部的 UTF-8 序列必然完整。
        return data.encode("utf-8")
    if isinstance(data, (bytes, bytearray, memoryview)):
        return bytes(data)
    raise TypeError(
        "feed() 只接受 bytes / bytearray / memoryview / str，"
        f"收到 {type(data).__name__}"
    )


class StreamingTranscriber:
    """增量式 JSON 字符串流转写器。

    一个实例对应一条连续线流；:meth:`feed` 可被任意次数调用，每次传入
    任意长度的字节片段。解析状态全部保存在实例上，因此片段边界可以落在
    任何字节位置。
    """

    def __init__(self) -> None:
        # 已处理的线流字节总数；处理第 n 个字节后 pos == n，
        # 正好是该字节的 1 基结束偏移。
        self.pos: int = 0
        self.events: List[Event] = []

        # 顶层（字符串之间）还是字符串内部。
        self._in_string: bool = False
        # 字符串内部子状态：
        #   "text"  —— 普通内容
        #   "escape" —— 刚读到反斜杠，等待转义引导字符
        #   "u"     —— 正在收集 \uXXXX 的 4 个十六进制数字
        self._mode: str = "text"
        self._u_left: int = 0
        self._u_value: int = 0

        # 原始（非转义）UTF-8 多字节字符的半截序列。
        self._utf_need: int = 0
        self._utf_buf: bytearray = bytearray()

        # 已收到、等待低位代理配对的高位代理码元（0xD800..0xDBFF）。
        self._high: Optional[int] = None

        self.string_count: int = 0
        self.closed: bool = False

    # -- 公共 API -----------------------------------------------------------

    def feed(
        self, data: Union[bytes, bytearray, memoryview, str]
    ) -> List[Event]:
        """喂入一个到达片段，返回本次调用中新产生的事件列表。

        新事件同时追加到 :attr:`events`。片段可以是任意长度，包括空片段。
        """
        if self.closed:
            raise StreamParseError("转写器已经 finish()，不能再 feed")
        chunk = _as_bytes(data)
        before = len(self.events)
        for byte in chunk:
            self.pos += 1
            self._process_byte(byte)
        return self.events[before:]

    def feed_chunks(
        self, chunks: Iterable[Union[bytes, bytearray, memoryview, str]]
    ) -> List[Event]:
        """依次喂入多个片段，返回全部新事件。"""
        before = len(self.events)
        for chunk in chunks:
            self.feed(chunk)
        return self.events[before:]

    def finish(self) -> List[Event]:
        """声明线流已全部到达，校验没有半截状态并返回全部事件。

        若流在字符串 / 转义 / ``\\u`` 数字 / UTF-8 序列 / 代理对中途结束，
        抛出 :class:`IncompleteStreamError`。
        """
        if self.closed:
            return list(self.events)
        problems: List[str] = []
        if self._in_string:
            problems.append("字符串缺少结束引号")
        if self._mode == "escape":
            problems.append("反斜杠转义不完整")
        elif self._mode == "u":
            problems.append(
                f"\\u 转义缺少 {self._u_left} 个十六进制数字"
            )
        if self._utf_need:
            problems.append("UTF-8 多字节序列不完整")
        if self._high is not None:
            problems.append(
                f"高位代理 U+{self._high:04X} 未与低位代理配对"
            )
        if problems:
            raise IncompleteStreamError(
                "流未完整结束（偏移 %d）：%s"
                % (self.pos, "；".join(problems))
            )
        self.closed = True
        return list(self.events)

    def reset(self) -> None:
        """清空全部状态，使实例可复用。"""
        self.__init__()  # type: ignore[misc]

    @property
    def pending_high_surrogate(self) -> Optional[int]:
        """当前等待配对的高位代理码元；无则为 ``None``。"""
        return self._high

    @property
    def is_inside_string(self) -> bool:
        return self._in_string

    # -- 内部实现 -----------------------------------------------------------

    def _emit_char(self, scalar: str, offset: int) -> None:
        self.events.append(Event(offset, "char", scalar))

    def _emit_end(self, offset: int) -> None:
        self.events.append(Event(offset, "end"))
        self.string_count += 1

    def _process_byte(self, b: int) -> None:
        # 1) 正在累积原始 UTF-8 多字节序列的后续字节。
        if self._utf_need:
            self._process_utf8_continuation(b)
            return

        # 2) 正在收集 \uXXXX 的十六进制数字。
        if self._mode == "u":
            self._process_u_hex(b)
            return

        # 3) 刚读完反斜杠，等待转义引导字符。
        if self._mode == "escape":
            self._process_escape_introducer(b)
            return

        # 4) 常规内容 / 顶层状态。
        if not self._in_string:
            self._process_top_level(b)
            return
        self._process_string_text(b)

    def _process_top_level(self, b: int) -> None:
        if b == _QUOTE:
            # 字符串开始引号：本身不产生事件。
            self._in_string = True
            self._mode = "text"
            return
        # 容忍字符串之间的 JSON 空白（参考线流中不存在，纯为稳健）。
        if b in (0x20, 0x09, 0x0A, 0x0D):
            return
        raise StreamParseError(
            f"偏移 {self.pos}：字符串之间应为起始引号 '\"'，"
            f"却收到字节 0x{b:02X}"
        )

    def _process_string_text(self, b: int) -> None:
        if b == _QUOTE:
            # 未被转义的引号 => 当前字符串结束。
            self._emit_end(self.pos)
            self._in_string = False
            self._mode = "text"
            self._u_left = 0
            self._u_value = 0
            return

        if b == _BACKSLASH:
            self._mode = "escape"
            return

        if b < 0x80:
            # 普通 ASCII 标量（含原始控制字符的宽松容忍）。
            self._emit_char(chr(b), self.pos)
            return

        # 非 ASCII 原始字节：开启一个 UTF-8 序列。
        if 0xC2 <= b <= 0xDF:
            need = 2
        elif 0xE0 <= b <= 0xEF:
            need = 3
        elif 0xF0 <= b <= 0xF4:
            need = 4
        else:
            raise StreamParseError(
                f"偏移 {self.pos}：非法 UTF-8 引导字节 0x{b:02X}"
            )
        self._utf_need = need
        self._utf_buf = bytearray((b,))

    def _process_utf8_continuation(self, b: int) -> None:
        if not (0x80 <= b <= 0xBF):
            raise StreamParseError(
                f"偏移 {self.pos}：UTF-8 序列缺少合法后续字节，"
                f"收到 0x{b:02X}"
            )
        self._utf_buf.append(b)
        if len(self._utf_buf) < self._utf_need:
            return  # 序列尚未到齐，等待后续片段

        seq = bytes(self._utf_buf)
        try:
            scalar = seq.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise StreamParseError(
                f"偏移 {self.pos}：非法 UTF-8 序列 {seq.hex(' ')}: {exc}"
            ) from exc
        # 严格的 JSON/Unicode 约束：拒绝 UTF-8 编码的代理码元。
        if len(scalar) == 1 and 0xD800 <= ord(scalar) <= 0xDFFF:
            raise StreamParseError(
                f"偏移 {self.pos}：UTF-8 中出现代理码元 U+{ord(scalar):04X}"
            )
        self._utf_need = 0
        self._utf_buf = bytearray()
        self._emit_char(scalar, self.pos)

    def _process_escape_introducer(self, b: int) -> None:
        simple = _SIMPLE_ESCAPES.get(b)
        if simple is not None:
            self._mode = "text"
            self._emit_char(simple, self.pos)
            return
        if b == ord('u'):
            self._mode = "u"
            self._u_left = 4
            self._u_value = 0
            return
        raise StreamParseError(
            f"偏移 {self.pos}：未知 JSON 转义 \\{chr(b) if 32 <= b < 127 else '?'} "
            f"(字节 0x{b:02X})"
        )

    def _process_u_hex(self, b: int) -> None:
        if 0x30 <= b <= 0x39:
            digit = b - 0x30
        elif 0x41 <= b <= 0x46:
            digit = b - 0x41 + 10
        elif 0x61 <= b <= 0x66:
            digit = b - 0x61 + 10
        else:
            raise StreamParseError(
                f"偏移 {self.pos}：\\u 转义需要十六进制数字，"
                f"收到字节 0x{b:02X}（{chr(b) if 32 <= b < 127 else '?'}）"
            )
        self._u_value = (self._u_value << 4) | digit
        self._u_left -= 1
        if self._u_left > 0:
            return

        # 4 位十六进制到齐，得到一个 UTF-16 码元。
        unit = self._u_value
        self._mode = "text"
        self._u_value = 0

        if _HIGH_SURROGATE_MIN <= unit <= _HIGH_SURROGATE_MAX:
            if self._high is not None:
                raise StreamParseError(
                    f"偏移 {self.pos}：连续出现两个高位代理 "
                    f"U+{self._high:04X} 与 U+{unit:04X}"
                )
            # 关键行为：高位代理先到，暂存且不发出任何占位事件。
            self._high = unit
            return

        if _LOW_SURROGATE_MIN <= unit <= _LOW_SURROGATE_MAX:
            if self._high is None:
                raise StreamParseError(
                    f"偏移 {self.pos}：出现孤立低位代理 U+{unit:04X}"
                )
            high = self._high
            self._high = None
            scalar_code = (
                _SUPPLEMENTARY_BASE
                + ((high - _HIGH_SURROGATE_MIN) << 10)
                + (unit - _LOW_SURROGATE_MIN)
            )
            # 成对低位到齐：该补充字符作为一个标量整块发出，
            # 偏移正好是第二个 \uXXXX 最后一个十六进制字节的位置。
            self._emit_char(chr(scalar_code), self.pos)
            return

        if self._high is not None:
            raise StreamParseError(
                f"偏移 {self.pos}：高位代理 U+{self._high:04X} "
                f"后未跟随低位代理（遇到 U+{unit:04X}）"
            )
        # 普通 BMP 标量（如 A -> 'A'）。
        self._emit_char(chr(unit), self.pos)


# 语义化别名，便于不同调用习惯使用。
StreamParser = StreamingTranscriber
Transcriber = StreamingTranscriber


# --- 便捷函数 ---------------------------------------------------------------

def transcribe_bytes(wire: Union[bytes, bytearray, memoryview, str]) -> List[Event]:
    """一次性转写完整线流，返回事件列表（已 finish 校验）。"""
    parser = StreamingTranscriber()
    parser.feed(wire)
    parser.finish()
    return parser.events


def transcribe_chunks(
    chunks: Iterable[Union[bytes, bytearray, memoryview, str]],
) -> List[Event]:
    """按给定片段序列增量转写，返回全部事件（已 finish 校验）。"""
    parser = StreamingTranscriber()
    parser.feed_chunks(chunks)
    parser.finish()
    return parser.events


def transcribe(
    wire_or_chunks: Union[
        Union[bytes, bytearray, memoryview, str],
        Iterable[Union[bytes, bytearray, memoryview, str]],
    ]
) -> List[Event]:
    """自动识别入参：bytes/str 视为完整线流；其余可迭代对象视为片段序列。

    注意 ``bytes`` 本身也是可迭代对象（逐 int），所以这里先判断类型，
    避免把字节串拆成整数序列。
    """
    if isinstance(wire_or_chunks, (bytes, bytearray, memoryview, str)):
        return transcribe_bytes(wire_or_chunks)
    return transcribe_chunks(wire_or_chunks)


def iter_events(
    chunks: Iterable[Union[bytes, bytearray, memoryview, str]],
) -> Iterator[Event]:
    """以生成器方式逐片段驱动转写器并 yield 新事件（不做 finish 校验）。"""
    parser = StreamingTranscriber()
    for chunk in chunks:
        yield from parser.feed(chunk)


# 语义别名：把“流式解析片段序列”称作 parse_stream。
parse_stream = transcribe_chunks


def transcribe_bundle(bundle: dict) -> List[List[Any]]:
    """转写 P01 CLI 产出的 bundle（含 ``wire_base64``），返回参考格式事件对。

    也接受已解码的 ``wire``（bytes 或 str）字段。
    """
    import base64

    if "wire_base64" in bundle:
        wire = base64.b64decode(bundle["wire_base64"])
    elif "wire" in bundle:
        w = bundle["wire"]
        wire = w.encode("utf-8") if isinstance(w, str) else bytes(w)
    else:
        raise StreamParseError("bundle 需包含 wire_base64 或 wire 字段")
    return [event.pair() for event in transcribe_bytes(wire)]


# --- 命令行 -----------------------------------------------------------------

def _load_bundle(path: Optional[str]) -> dict:
    import base64
    import json

    if path is None or path == "-":
        raw = sys.stdin.buffer.read()
    else:
        with open(path, "rb") as fh:
            raw = fh.read()
    bundle = json.loads(raw.decode("utf-8"))
    if "wire_base64" in bundle:
        wire = base64.b64decode(bundle["wire_base64"])
        bundle["_wire"] = wire
    elif "wire" in bundle:
        w = bundle["wire"]
        bundle["_wire"] = w.encode("utf-8") if isinstance(w, str) else bytes(w)
    else:
        raise SystemExit(
            "输入 JSON 需包含 P01 生成的 wire_base64 字段（或 wire 字段）"
        )
    return bundle


def main(argv: Optional[Sequence[str]] = None) -> int:
    """命令行入口。

    用法::

        python3 stream_transcriber.py bundle.json        # 转写 P01 风格 bundle
        python3 stream_transcriber.py -                 # 从 stdin 读 bundle
        python3 stream_transcriber.py --demo [records] [seed]
                                                        # 用 P01 参考生成器演示
        python3 stream_transcriber.py --demo --records 4 --seed 17

    输出 JSON：``{"events": [[offset, [kind, value?]], ...], "count": n}``。
    """
    import argparse
    import json

    cli = argparse.ArgumentParser(description="流式 JSON 字符串转写器")
    cli.add_argument(
        "positionals", nargs="*",
        help="bundle JSON 路径（省略则读 stdin）；--demo 时依次为 records、seed",
    )
    cli.add_argument("--demo", action="store_true",
                    help="使用 P01.json_chars 生成示例并转写")
    cli.add_argument("--records", type=int, default=None, help="--demo 记录数（默认 4）")
    cli.add_argument("--seed", type=int, default=None, help="--demo 随机种子（默认 17）")
    args = cli.parse_args(argv)

    try:
        if args.demo:
            import random
            import P01  # 随题参考材料，仅演示时使用

            records = args.records
            seed = args.seed
            if records is None:
                records = int(args.positionals[0]) if args.positionals else 4
            if seed is None:
                seed = int(args.positionals[1]) if len(args.positionals) > 1 else 17

            pack = P01.json_chars(random.Random(seed), records)
            events = transcribe_bytes(pack.data)
            observed = [e.pair() for e in events]
            expected = [[pair[0], list(pair[1])] for pair in pack.events]
            ok_match = observed == expected
            payload = {
                "seed": seed,
                "records": records,
                "wire_bytes": len(pack.data),
                "count": len(events),
                "match_reference": ok_match,
                "events": observed,
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0 if ok_match else 2

        bundle_path = args.positionals[0] if args.positionals else None
        bundle = _load_bundle(bundle_path)
        events = transcribe_bytes(bundle["_wire"])
        payload = {
            "wire_bytes": len(bundle["_wire"]),
            "count": len(events),
            "events": [e.pair() for e in events],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    except (StreamParseError, IncompleteStreamError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
