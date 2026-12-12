"""五位量化标签线格式 —— 流式重装配实现（题目 P11 的正确实现）。

线格式由随题公开参考材料 ``P11.py`` 的 ``packed_bits`` 定义，本模块严格与之对齐：

* 整条线由若干“组”顺序组成。每组先是 2 个线字节：
    - ``endian``：``0`` 表示组内每个 5 位标签按标准 MSB→LSB 二进制拼接；
      ``1`` 表示每个 5 位槽位内部位序反转（LSB 在前）。
    - ``size``：本组标签个数。
* 随后是 ``ceil(5*size/8)`` 个载荷字节。组内把全部 ``size`` 个 5 位槽位依次拼成
  数字串，再每 8 位切成一个线字节；最后一个不足 8 位的块在**右侧补 0**。
  因此每组载荷末尾有 ``(8 - 5*size % 8) % 8`` 个纯 0 填充位，它们属于字节对齐
  填充，**必须在组边界丢弃**，既不能迁移进下一组的位缓冲，也不能被结算成标签。
* 完成时刻与 ``P11.py`` 的 ``events`` 一致：标签 ``k`` 在“包含其第 5 个槽位字符
  （即 ``5*(k+1)`` 位边界）的那个载荷字节”到达时即可读出；事件偏移等于该字节写入
  之后的绝对线偏移（从 0 开始计字节）。

关键工程性质（对应题面约束）：

* :class:`StreamDecoder` 是增量的，``feed`` 接受任意字节切点（组头、组头两字节
  之间、或一个标签跨两个载荷字节的中间），已收齐的标签在当次 ``feed`` 内立即产出，
  不依赖后续连接是否空闲，也不需要 flush/close。
* :meth:`StreamDecoder.checkpoint` / :meth:`StreamDecoder.from_checkpoint` 提供
  单会话迁移快照，序列化后远小于题面上限 :data:`MIGRATION_LIMIT`（96 字节）；
  快照只携带解析游标与当前标签的少量前缀位，不携带已交付标签或已确认旧块。
* :class:`BlockChannel` 模拟分块投递 + ACK：块一旦确认即从通道清除，
  :meth:`BlockChannel.fetch` / 再次投递都会抛出 :class:`StaleBlockError`，
  解码器全程只前向消费字节，不重读旧块。

仅使用 Python 标准库。
"""

from __future__ import annotations

import dataclasses
from typing import Iterable, Iterator, List, Optional, Sequence, Tuple

LABEL_BITS = 5
MAX_LABEL_VALUE = (1 << LABEL_BITS) - 1  # 31
MIGRATION_LIMIT = 96  # 题面：单会话迁移数据最多 96 字节

_CHECKPOINT_MAGIC = b"LSM1"
_CHECKPOINT_VERSION = 1
_PHASE_HEADER = 0
_PHASE_PAYLOAD = 1


class LabelStreamError(ValueError):
    """标签流解析或会话迁移相关错误的基类。"""


class WireFormatError(LabelStreamError):
    """线字节不符合 P11 格式（截断、位序非法、载荷长度不一致等）。"""


class StaleBlockError(LabelStreamError):
    """尝试重读或再次投递已确认（ACK）的旧块。"""


class DuplicateBlockError(LabelStreamError):
    """同一个块编号在未确认前被重复投递。"""


@dataclasses.dataclass(frozen=True)
class Label:
    """一枚已收齐的五位量化标签。

    属性
    ----
    seq:
        整批回放中的全局编号（从 0 开始，跨组、跨会话保持连续）。
    group:
        所属组的 0-based 序号（即线格式中第几个 ``(endian, size)`` 头）。
    index:
        组内 0-based 标签序号。
    value:
        解码后的标签值，范围 0..31。
    endian:
        本组的位序（0 标准序 / 1 槽位反序）。
    offset:
        该标签完成字节写入后的绝对线偏移，与 ``P11.py`` events 的偏移逐项一致。
    """

    seq: int
    group: int
    index: int
    value: int
    endian: int
    offset: int

    def as_tuple(self) -> Tuple[int, int, int, int, int]:
        return (self.seq, self.group, self.index, self.value, self.offset)


def _vint_encode(x: int) -> bytes:
    """与 P11.vint 相同的 7 位分组小端变长编码。"""
    if x < 0:
        raise ValueError("vint cannot encode negative numbers")
    out = bytearray()
    while x >= 128:
        out.append((x & 127) | 128)
        x >>= 7
    out.append(x)
    return bytes(out)


class _VintReader:
    def __init__(self, blob: bytes, pos: int = 0):
        self.blob = blob
        self.pos = pos

    def vint(self) -> int:
        shift = 0
        value = 0
        while True:
            if self.pos >= len(self.blob):
                raise WireFormatError("checkpoint truncated while reading vint")
            b = self.blob[self.pos]
            self.pos += 1
            value |= (b & 0x7F) << shift
            if not (b & 0x80):
                return value
            shift += 7
            if shift > 63:
                raise WireFormatError("vint too large")

    def byte(self) -> int:
        if self.pos >= len(self.blob):
            raise WireFormatError("checkpoint truncated while reading byte")
        b = self.blob[self.pos]
        self.pos += 1
        return b

    def take(self, n: int) -> bytes:
        if self.pos + n > len(self.blob):
            raise WireFormatError("checkpoint truncated")
        chunk = self.blob[self.pos:self.pos + n]
        self.pos += n
        return chunk


class StreamDecoder:
    """任意切点的增量标签解码器。

    用法::

        dec = StreamDecoder()
        for chunk in chunks:
            labels = dec.feed(chunk)   # 本批新收齐的标签，立即可读
        labels = dec.labels            # 全量历史

    会话迁移::

        blob = dec.checkpoint()        # len(blob) <= 96
        dec2 = StreamDecoder.from_checkpoint(blob)
        rest = dec2.feed(next_chunk)   # seq 编号自动续接
    """

    def __init__(self) -> None:
        self.pos: int = 0          # 已处理的线字节数（下一个字节的绝对下标）
        self.next_seq: int = 0     # 下一枚标签的全局编号
        self.group_index: int = 0  # 当前组的 0-based 序号（组完成后 +1）
        self.phase: int = _PHASE_HEADER
        self.hdr = bytearray()     # 已收到的组头字节（0..2）
        self.endian: int = 0
        self.size: int = 0
        self.nb: int = 0           # 本组载荷字节数 ceil(5*size/8)
        self.payload_seen: int = 0
        self.next_k: int = 0       # 组内下一枚待解码标签
        self.bitq: str = ""        # 当前组尚未消费的 D 顺序数字位（静止时 <5 位）
        self.labels: List[Label] = []
        self._pending: List[Label] = []

    # ------------------------------------------------------------------ feeding
    def feed(self, data: Iterable[int] | bytes | bytearray | memoryview) -> List[Label]:
        """喂入任意长度的一段线字节，返回本次调用中新收齐的标签（按完成顺序）。"""
        if isinstance(data, (bytes, bytearray, memoryview)):
            raw = bytes(data)
        else:
            raw = bytes(data)
        new_labels: List[Label] = []
        for b in raw:
            self._feed_byte(b, new_labels)
        return new_labels

    def read(self) -> List[Label]:
        """取出并清空自上次 :meth:`read` 以来已收齐的标签（立即可读性接口）。"""
        pending = self._pending
        self._pending = []
        return pending

    @property
    def available(self) -> int:
        return len(self._pending)

    @property
    def complete(self) -> bool:
        """线流是否已在某个完整组的边界结束（无残缺组头/载荷）。"""
        return self.phase == _PHASE_HEADER and len(self.hdr) == 0

    def _emit(self, value: int, new_labels: List[Label]) -> Label:
        lab = Label(
            seq=self.next_seq,
            group=self.group_index,
            index=self.next_k,
            value=value,
            endian=self.endian,
            offset=self.pos,  # 本字节写入后的绝对偏移，等价于 P11 事件偏移
        )
        self.next_seq += 1
        self.next_k += 1
        self.labels.append(lab)
        self._pending.append(lab)
        new_labels.append(lab)
        return lab

    def _feed_byte(self, b: int, new_labels: List[Label]) -> None:
        self.pos += 1

        if self.phase == _PHASE_HEADER:
            self.hdr.append(b)
            if len(self.hdr) < 2:
                return  # 切点落在组头两个字节之间：等待 size 字节
            endian = self.hdr[0]
            size = self.hdr[1]
            if endian not in (0, 1):
                raise WireFormatError(
                    f"unsupported endian byte {endian} at wire offset {self.pos - 2}"
                )
            if not 0 <= size <= 255:
                raise WireFormatError(f"bad group size {size}")
            self.endian = endian
            self.size = size
            self.nb = (LABEL_BITS * size + 7) // 8
            self.payload_seen = 0
            self.next_k = 0
            self.bitq = ""
            self.phase = _PHASE_PAYLOAD
            if self.nb == 0:
                # size == 0 的空组：没有载荷，立即回到组头相位。
                self._finish_group()
            return

        # payload phase：每个线字节还原为 8 个 D 顺序位（与 format(v,'08b') 互逆）。
        self.bitq += format(b, "08b")
        self.payload_seen += 1

        # 只要位缓冲里够 5 位且本组还有标签，就立即解码。标签的第 5 位落在当前
        # 字节时才会在这里弹出，因此完成时机与 P11 的按 8 位块挂事件完全一致。
        while self.next_k < self.size and len(self.bitq) >= LABEL_BITS:
            slot = self.bitq[:LABEL_BITS]
            self.bitq = self.bitq[LABEL_BITS:]
            if self.endian == 1:
                slot = slot[::-1]
            self._emit(int(slot, 2), new_labels)

        if self.next_k == self.size:
            # 组尾剩余的 bitq 只可能是末字节右侧补的 0（共 8*nb-5*size 位）。
            # 正确处理：整组位流到此独立结束，填充位丢弃，绝不迁移给下一组。
            self._finish_group()
        elif self.payload_seen >= self.nb:
            raise WireFormatError(
                f"group {self.group_index} payload ended before {self.size} labels "
                f"(seen {self.payload_seen} bytes, next_k={self.next_k})"
            )

    def _finish_group(self) -> None:
        self.phase = _PHASE_HEADER
        self.hdr = bytearray()
        self.bitq = ""
        self.endian = 0
        self.size = 0
        self.nb = 0
        self.payload_seen = 0
        self.next_k = 0
        self.group_index += 1

    # ------------------------------------------------------------ checkpointing
    def checkpoint(self) -> bytes:
        """把续读所需的最小解析状态序列化为迁移快照（确定性、紧凑）。

        快照不包含任何已交付标签或旧块内容；长度对题面 4068 标签回放的所有切点
        实测均远小于 :data:`MIGRATION_LIMIT`。
        """
        w = bytearray(_CHECKPOINT_MAGIC)
        w.append(_CHECKPOINT_VERSION)
        w.extend(_vint_encode(self.pos))
        w.extend(_vint_encode(self.next_seq))
        w.extend(_vint_encode(self.group_index))
        w.append(self.phase)
        if self.phase == _PHASE_HEADER:
            w.append(len(self.hdr))
            w.extend(self.hdr)
            return bytes(w)

        w.append(self.endian)
        w.extend(_vint_encode(self.size))
        w.extend(_vint_encode(self.nb))
        w.extend(_vint_encode(self.payload_seen))
        w.extend(_vint_encode(self.next_k))
        r = len(self.bitq)
        if r > LABEL_BITS - 1:
            raise LabelStreamError("internal error: residual bit queue too long")
        w.append(r)
        if r:
            # r <= 4：残留的是下一枚标签已到达的前缀位；r 已知，前导 0 可还原。
            w.append(int(self.bitq, 2))
        return bytes(w)

    @classmethod
    def from_checkpoint(cls, blob: bytes) -> "StreamDecoder":
        """从 :meth:`checkpoint` 快照恢复一个可继续喂入后续字节的解码器。"""
        if not isinstance(blob, (bytes, bytearray)):
            raise TypeError("checkpoint must be bytes")
        blob = bytes(blob)
        if len(blob) < 5 or blob[:4] != _CHECKPOINT_MAGIC:
            raise WireFormatError("bad migration checkpoint magic")
        if blob[4] != _CHECKPOINT_VERSION:
            raise WireFormatError("unsupported checkpoint version")
        r = _VintReader(blob, 5)
        dec = cls()
        dec.pos = r.vint()
        dec.next_seq = r.vint()
        dec.group_index = r.vint()
        phase = r.byte()
        dec.phase = phase
        if phase == _PHASE_HEADER:
            hlen = r.byte()
            dec.hdr = bytearray(r.take(hlen))
            if r.pos != len(blob):
                raise WireFormatError("trailing bytes in header checkpoint")
            return dec

        if phase != _PHASE_PAYLOAD:
            raise WireFormatError(f"unknown checkpoint phase {phase}")
        dec.endian = r.byte()
        dec.size = r.vint()
        dec.nb = r.vint()
        dec.payload_seen = r.vint()
        dec.next_k = r.vint()
        rlen = r.byte()
        if rlen:
            raw = r.byte()
            dec.bitq = format(raw, f"0{rlen}b")
        else:
            dec.bitq = ""
        if r.pos != len(blob):
            raise WireFormatError("trailing bytes in payload checkpoint")
        if dec.endian not in (0, 1):
            raise WireFormatError("bad endian in checkpoint")
        return dec

    def migration_size(self) -> int:
        return len(self.checkpoint())


# ----------------------------------------------------------------- convenience
def decode_wire(data: bytes, *, strict: bool = True) -> List[Label]:
    """一次性解码整条线，返回与 P11 事件逐项一致的 :class:`Label` 列表。

    ``strict=True``（默认）时要求数据恰好在组边界结束；截断流抛出
    :class:`WireFormatError`。
    """
    dec = StreamDecoder()
    dec.feed(data)
    if strict and not dec.complete:
        raise WireFormatError(
            f"truncated wire: ends in phase={dec.phase} "
            f"hdr_len={len(dec.hdr)} group={dec.group_index}"
        )
    return dec.labels


def decode_values(data: bytes, *, strict: bool = True) -> List[int]:
    """只返回按全局顺序排列的标签值（0..31）。"""
    return [lab.value for lab in decode_wire(data, strict=strict)]


def decode_chunks(chunks: Sequence[bytes]) -> List[Label]:
    """按任意分块顺序喂入并返回全部标签（块边界即任意切点）。"""
    dec = StreamDecoder()
    for chunk in chunks:
        dec.feed(chunk)
    return dec.labels


# --------------------------------------------------------------------- sessions
@dataclasses.dataclass(frozen=True)
class Migration:
    """一次会话迁移的载体：紧凑快照 + 游标观测值。"""

    blob: bytes
    cursor: int
    next_seq: int
    group_index: int
    phase: int

    @property
    def size(self) -> int:
        return len(self.blob)

    def assert_within_limit(self, limit: int = MIGRATION_LIMIT) -> None:
        if len(self.blob) > limit:
            raise LabelStreamError(
                f"migration data {len(self.blob)} bytes exceeds limit {limit}"
            )


class Session:
    """一个接收会话：持有独立 :class:`StreamDecoder`，可迁移快照到新会话。"""

    def __init__(self, decoder: Optional[StreamDecoder] = None) -> None:
        self.decoder = decoder or StreamDecoder()

    def feed(self, data: bytes) -> List[Label]:
        return self.decoder.feed(data)

    def read(self) -> List[Label]:
        return self.decoder.read()

    def migrate(self) -> Migration:
        dec = self.decoder
        return Migration(
            blob=dec.checkpoint(),
            cursor=dec.pos,
            next_seq=dec.next_seq,
            group_index=dec.group_index,
            phase=dec.phase,
        )

    @classmethod
    def resume(cls, migration: Migration) -> "Session":
        migration.assert_within_limit()
        return cls(StreamDecoder.from_checkpoint(migration.blob))

    def close(self) -> None:
        # 关闭后解码器状态不再被本会话使用；迁移快照已足以在新会话续读。
        self.decoder = None  # type: ignore[assignment]


# ------------------------------------------------------------------ block ACK
class BlockChannel:
    """编号分块投递通道，落实“已确认的旧块无法重读”。

    * :meth:`deliver` 按顺序投递一个块并立即驱动解码器；
    * :meth:`ack` 确认后清除块内容，此后 :meth:`fetch` 与重复 :meth:`deliver`
      都抛出 :class:`StaleBlockError`；
    * 解码器是纯前向状态机，确认块的原始字节被丢弃也不影响后续解码
      （必要的续读状态已在 :meth:`checkpoint` 中）。
    """

    def __init__(self, decoder: Optional[StreamDecoder] = None) -> None:
        self.decoder = decoder or StreamDecoder()
        self._blocks: dict = {}
        self._delivered: set = set()
        self._acked: set = set()
        self.labels: List[Label] = []
        self.acked_count = 0

    def deliver(self, block_id: int, data: bytes) -> List[Label]:
        if block_id in self._acked:
            raise StaleBlockError(f"block {block_id} already acknowledged; cannot re-deliver")
        if block_id in self._delivered:
            raise DuplicateBlockError(f"block {block_id} delivered twice without ACK")
        raw = bytes(data)
        self._blocks[block_id] = raw
        got = self.decoder.feed(raw)
        self.labels.extend(got)
        self._delivered.add(block_id)
        return got

    def fetch(self, block_id: int) -> bytes:
        if block_id in self._acked:
            raise StaleBlockError(f"block {block_id} was acknowledged and cannot be re-read")
        if block_id not in self._blocks:
            raise KeyError(f"unknown block {block_id}")
        return self._blocks[block_id]

    def ack(self, block_id: int) -> None:
        if block_id not in self._delivered:
            raise LabelStreamError(f"cannot ACK block {block_id}: not delivered")
        self._acked.add(block_id)
        self._blocks.pop(block_id, None)
        self.acked_count += 1

    def ack_all(self) -> None:
        for bid in sorted(self._delivered - self._acked):
            self.ack(bid)

    def checkpoint(self) -> bytes:
        return self.decoder.checkpoint()


# ------------------------------------------------------------------------- CLI
def _main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse
    import base64
    import json

    parser = argparse.ArgumentParser(
        description="Decode the P11 five-bit quantized-label wire format."
    )
    parser.add_argument(
        "--wire-base64",
        help="base64 wire bytes (the wire_base64 field of P11.py JSON output)",
    )
    parser.add_argument(
        "--json",
        help="path to a P11.py JSON output file (default: read stdin)",
    )
    args = parser.parse_args(argv)

    if args.wire_base64:
        wire = base64.b64decode(args.wire_base64)
    else:
        raw = open(args.json, "rb").read() if args.json else _read_stdin()
        obj = json.loads(raw.decode("utf-8"))
        wire = base64.b64decode(obj["wire_base64"])

    for lab in decode_wire(wire):
        print(f"{lab.seq}\tgroup={lab.group}\tindex={lab.index}\t"
              f"value={lab.value}\toffset={lab.offset}\tendian={lab.endian}")
    return 0


def _read_stdin() -> bytes:
    import sys
    return sys.stdin.buffer.read()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_main())
