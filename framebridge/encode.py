"""逻辑值 <-> 物理帧的序列化与编解码。

逻辑值约定：

* 整数/浮点 -> Python ``int`` / ``float``（浮点按位比较，不做容差）；
* 数组 -> 与数组等长的 Python 序列；
* 结构体 -> 以字段名为键的 ``dict``。

填充字节在序列化时确定地写 0，比较时由 :func:`mask_padding` 屏蔽，
因此填充字节不参与值比较，但具名字段（即使紧邻填充）始终完整保留。
"""

from __future__ import annotations

import struct
from typing import Any, List, Optional, Sequence

from framebridge.abi import ABI
from framebridge.allocate import (
    Plan,
    Loc,
    REG,
    allocate_return,
    needs_sret,
)
from framebridge.frame import Frame, Memory
from framebridge.types import (
    Type,
    Int,
    Float,
    Array,
    Struct,
    Void,
    check_value_shape,
    walk_leaf_ranges,
)


# 供未指定 ABI 的标量比较使用的固定小端参考 ABI
_LE_ABI = ABI(
    name="_compare_ref",
    endian="little",
    int_regs=1,
    float_regs=1,
    slot_size=8,
    spill_policy="all_or_nothing",
    hfa_max=1,
    large_return_size=8,
    variadic_promote_int=False,
    variadic_promote_float="as_is",
    variadic_reg_usage="regs_allowed",
    rsa_enabled=False,
    rsa_int_size=0,
    rsa_float_size=0,
)


def _endian_prefix(abi: ABI) -> str:
    return "<" if abi.endian == "little" else ">"


# ---------------------------------------------------------------------------
# 纯字节级序列化（布局内的填充字节写 0）
# ---------------------------------------------------------------------------
def serialize(t: Type, value: Any, abi: ABI) -> bytes:
    """把逻辑值按 ``t`` 的布局序列化为字节串（含零填充）。"""
    check_value_shape(t, value)
    buf = bytearray(t.size)
    _write_into(t, value, abi, buf, 0)
    return bytes(buf)


def _write_into(t: Type, value: Any, abi: ABI, buf: bytearray, base: int) -> None:
    prefix = _endian_prefix(abi)
    if isinstance(t, Int):
        lo, hi = int_range(t)
        if not lo <= value <= hi:
            raise OverflowError(f"值 {value} 超出 {t} 的表示范围 [{lo}, {hi}]")
        struct.pack_into(f"{prefix}{_int_char(t)}", buf, base, int(value))
        return
    if isinstance(t, Float):
        struct.pack_into(f"{prefix}{_float_char(t)}", buf, base, float(value))
        return
    if isinstance(t, Array):
        for i, item in enumerate(value):
            _write_into(t.element, item, abi, buf, base + i * t.element.size)
        return
    if isinstance(t, Struct):
        for fld in t.fields:
            _write_into(fld.type, value[fld.name], abi, buf, base + fld.offset)
        return
    raise TypeError(f"无法序列化类型 {t!r}")


def deserialize(t: Type, data: bytes | bytearray, abi: ABI) -> Any:
    """把字节串按 ``t`` 的布局还原为逻辑值（忽略填充位的取值）。"""
    if len(data) < t.size:
        raise ValueError(f"数据长度 {len(data)} 小于类型大小 {t.size}")
    return _read_from(t, abi, data, 0)


def _read_from(t: Type, abi: ABI, data: bytes | bytearray, base: int) -> Any:
    prefix = _endian_prefix(abi)
    if isinstance(t, Int):
        return struct.unpack_from(f"{prefix}{_int_char(t)}", data, base)[0]
    if isinstance(t, Float):
        return struct.unpack_from(f"{prefix}{_float_char(t)}", data, base)[0]
    if isinstance(t, Array):
        return [
            _read_from(t.element, abi, data, base + i * t.element.size)
            for i in range(t.count)
        ]
    if isinstance(t, Struct):
        return {
            fld.name: _read_from(fld.type, abi, data, base + fld.offset)
            for fld in t.fields
        }
    raise TypeError(f"无法反序列化类型 {t!r}")


def int_range(t: Int) -> tuple:
    if t.signed:
        bound = 1 << (8 * t.width - 1)
        return -bound, bound - 1
    return 0, (1 << (8 * t.width)) - 1


def _int_char(t: Int) -> str:
    return {1: "b", 2: "h", 4: "i", 8: "q"}[t.width] if t.signed else {
        1: "B",
        2: "H",
        4: "I",
        8: "Q",
    }[t.width]


def _float_char(t: Float) -> str:
    return "f" if t.width == 4 else "d"


# ---------------------------------------------------------------------------
# 填充屏蔽与值比较
# ---------------------------------------------------------------------------
def _data_mask(t: Type) -> bytes:
    """生成掩码：具名字段/元素覆盖的字节为 1，填充字节为 0。"""
    mask = bytearray(t.size)
    for off, leaf in walk_leaf_ranges(t):
        for i in range(off, off + leaf.size):
            mask[i] = 1
    return bytes(mask)


def mask_padding(t: Type, raw: bytes | bytearray) -> bytes:
    """把填充字节统一归零，得到可直接比较的规范字节串。"""
    if len(raw) != t.size:
        raise ValueError(f"数据长度 {len(raw)} 与类型大小 {t.size} 不一致")
    mask = _data_mask(t)
    return bytes(b if mask[i] else 0 for i, b in enumerate(raw))


def equal_values(t: Type, a: Any, b: Any, abi: Optional[ABI] = None) -> bool:
    """逻辑值相等比较。

    填充字节不参与比较（结构体按具名字段递归比较）；浮点按序列化后的
    位模式比较，NaN 位模式相同即相等，+0.0/-0.0 视为不同。
    """
    if isinstance(t, Void):
        return a is None and b is None
    if isinstance(t, (Int, Float)):
        # 位模式比较，同时兼容跨 ABI 字节序
        ref = abi if abi is not None else _LE_ABI
        try:
            return serialize(t, a, ref) == serialize(t, b, ref)
        except (TypeError, OverflowError):
            return False
    if isinstance(t, Array):
        if not isinstance(a, Sequence) or not isinstance(b, Sequence):
            return False
        if len(a) != t.count or len(b) != t.count:
            return False
        return all(equal_values(t.element, x, y, abi) for x, y in zip(a, b))
    if isinstance(t, Struct):
        if not isinstance(a, dict) or not isinstance(b, dict):
            return False
        if set(a) != set(b):
            return False
        return all(
            equal_values(fld.type, a[fld.name], b[fld.name], abi)
            for fld in t.fields
        )
    raise TypeError(f"无法比较类型 {t!r}")


# ---------------------------------------------------------------------------
# 帧编解码
# ---------------------------------------------------------------------------
def _write_loc(frame: Frame, loc: Loc, blob: bytes) -> None:
    if loc.kind == REG:
        frame.write_reg(loc.group, loc.index, blob)
    else:
        frame.stack.write(loc.index, blob)


def _read_loc(frame: Frame, loc: Loc) -> bytes:
    if loc.kind == REG:
        return frame.read_reg(loc.group, loc.index, loc.size)
    return frame.stack.read(loc.index, loc.size)


def encode_frame(
    plan: Plan,
    values: Sequence[Any],
    sret_memory: Optional[Memory] = None,
) -> Frame:
    """根据落位计划把逻辑实参编码成物理帧。

    若签名有大返回值，``sret_memory`` 提供隐藏指针指向的缓冲区并在帧中记录地址；
    不传则自动在一个新建内存中分配（解码端通过帧上的地址访问同一缓冲区）。
    """
    abi = plan.abi
    if len(values) != len(plan.entries):
        raise ValueError(
            f"实参数量 {len(values)} 与签名形参 {len(plan.entries)} 不一致"
        )
    frame = Frame.empty(abi)

    # 隐藏返回指针
    if plan.sret_loc is not None:
        rtype = plan.signature.return_type
        mem = sret_memory if sret_memory is not None else frame.stack
        addr = mem.allocate(rtype.size, rtype.alignment)
        frame.sret_addr = addr
        _write_loc(frame, plan.sret_loc, _pack_pointer(addr, abi))

    for entry, value in zip(plan.entries, values):
        t = entry.eff_type
        raw = serialize(t, value, abi)
        for part, loc in zip(entry.parts, entry.locs):
            _write_loc(frame, loc, raw[part.offset : part.offset + part.size])

    if plan.rsa_required:
        frame.init_rsa()
        frame.rsa_copy_from_regs()
    return frame


def decode_frame(plan: Plan, frame: Frame) -> List[Any]:
    """根据落位计划从物理帧还原逻辑实参。

    变参提升后的类型在解码时再按原始形参类型收缩（如 f64 -> f32），
    使调用方拿到的值与源帧逻辑值语义一致。
    """
    abi = plan.abi
    if plan.sret_loc is not None:
        ptr_blob = _read_loc(frame, plan.sret_loc)
        frame.sret_addr = _unpack_pointer(ptr_blob, abi)

    out: List[Any] = []
    for entry in plan.entries:
        raw = bytearray(entry.eff_type.size)
        for part, loc in zip(entry.parts, entry.locs):
            blob = _read_loc(frame, loc)
            raw[part.offset : part.offset + part.size] = blob
        value = deserialize(entry.eff_type, bytes(raw), abi)
        if entry.variadic and entry.orig_type is not entry.eff_type:
            value = _narrow_value(entry.orig_type, entry.eff_type, value, abi)
        out.append(value)
    return out


def _narrow_value(orig: Type, eff: Type, value: Any, abi: ABI) -> Any:
    """把提升后的变参值收缩回原始形参类型（值必须在原始表示范围内）。"""
    if isinstance(orig, Int) and isinstance(eff, Int) and orig.width < eff.width:
        lo, hi = int_range(orig)
        if not lo <= value <= hi:
            raise OverflowError(f"变参值 {value} 无法收缩回 {orig}")
        return int(value)
    if isinstance(orig, Float) and isinstance(eff, Float) and orig.width < eff.width:
        # f64 -> f32：按 f32 重新打包再解包，模拟源端真实的提升损失
        packed = struct.pack(f"{_endian_prefix(abi)}f", float(value))
        return struct.unpack(f"{_endian_prefix(abi)}f", packed)[0]
    return value


def _pack_pointer(addr: int, abi: ABI) -> bytes:
    return struct.pack(f"{_endian_prefix(abi)}Q", addr)


def _unpack_pointer(blob: bytes, abi: ABI) -> int:
    return struct.unpack(f"{_endian_prefix(abi)}Q", blob[:8])[0]


# ---------------------------------------------------------------------------
# 回程返回值
# ---------------------------------------------------------------------------
def encode_return(
    return_type: Type,
    value: Any,
    abi: ABI,
    frame: Frame,
    sret_memory: Optional[Memory] = None,
) -> None:
    """把被调端产生的返回值写回帧（sret 缓冲区或回程寄存器）。"""
    if isinstance(return_type, Void) or return_type.size == 0:
        if value is not None:
            raise ValueError("Void 返回值必须为 None")
        return

    if needs_sret(return_type, abi):
        if frame.sret_addr is None:
            raise ValueError("该帧没有隐藏返回指针，无法写回大返回值")
        mem = sret_memory if sret_memory is not None else frame.stack
        mem.write(frame.sret_addr, serialize(return_type, value, abi))
        return

    placements = allocate_return(return_type, abi)
    raw = serialize(return_type, value, abi)
    for part, loc in placements:
        blob = raw[part.offset : part.offset + part.size]
        frame.return_regs[loc.group][loc.index][: loc.size] = blob
        frame.return_regs[loc.group][loc.index][loc.size :] = b"\x00" * (
            abi.slot_size - loc.size
        )


def decode_return(
    return_type: Type,
    abi: ABI,
    frame: Frame,
    sret_memory: Optional[Memory] = None,
) -> Any:
    """从帧中取回程返回值。"""
    if isinstance(return_type, Void) or return_type.size == 0:
        return None
    if needs_sret(return_type, abi):
        if frame.sret_addr is None:
            raise ValueError("该帧没有隐藏返回指针，无法读取大返回值")
        mem = sret_memory if sret_memory is not None else frame.stack
        return deserialize(return_type, mem.read(frame.sret_addr, return_type.size), abi)

    placements = allocate_return(return_type, abi)
    raw = bytearray(return_type.size)
    for part, loc in placements:
        blob = bytes(frame.return_regs[loc.group][loc.index][: loc.size])
        raw[part.offset : part.offset + part.size] = blob
    return deserialize(return_type, bytes(raw), abi)
