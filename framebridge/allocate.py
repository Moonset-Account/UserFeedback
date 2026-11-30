"""类型分块（classification）与参数落位（allocation）。

分块规则（合成 ABI 统一前置规则，再由各 ABI 的策略决定去向）：

* 整数标量 -> 一个整数块；浮点标量 -> 一个浮点块（视作单元素 HFA）；
* 齐次浮点聚合（HFA）：所有叶子为同宽浮点且数量不超过 ``hfa_max`` 时，
  每个叶子占一个连续浮点槽；
* 含混合类型的结构体/数组按 ``slot_size`` 字节切块，纯浮点块走浮点分组，
  纯整数块或混合块走整数分组，填充字节跟随所在块，不单独成块。

落位规则：

* ``all_or_nothing``：任一寄存器块没有空槽时，整个实参整组落栈；
* ``split``：逐块分配，寄存器用完的块落栈，HFA 仍要求连续空槽否则整体落栈；
* 变参在 ``stack_only`` ABI 上整组走栈；
* 大返回值先消耗一个隐藏整数指针槽（无整数槽时落栈）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from framebridge.abi import (
    ABI,
    INT,
    FLT,
    SPILL_ALL,
    SPILL_SPLIT,
    VAR_STACK_ONLY,
)
from framebridge.signature import Signature
from framebridge.types import (
    Type,
    Int,
    Float,
    Void,
    float_leaves,
    walk_leaf_ranges,
)

REG = "reg"
STACK = "stack"


@dataclass(frozen=True)
class Part:
    """类型内部的一个可分配块。

    ``offset`` 是块在类型字节区间内的起始偏移，``size`` 是有效字节数，
    ``hfa`` 标记该块是否属于齐次浮点聚合。
    """

    group: str
    offset: int
    size: int
    hfa: bool


@dataclass(frozen=True)
class Loc:
    """块的物理落位：寄存器槽或栈偏移。"""

    kind: str
    group: Optional[str]      # 寄存器分组；栈落位时为 None
    index: int                # 寄存器下标或栈字节偏移
    size: int                 # 占用的有效字节数

    @staticmethod
    def reg(group: str, index: int, size: int) -> "Loc":
        return Loc(REG, group, index, size)

    @staticmethod
    def stack(offset: int, size: int) -> "Loc":
        return Loc(STACK, None, offset, size)


@dataclass
class ArgEntry:
    """一个实参的完整落位描述。"""

    position: int
    orig_type: Type
    eff_type: Type            # 经过变参提升后的类型
    variadic: bool
    parts: List[Part]
    locs: List[Loc]

    @property
    def on_stack_only(self) -> bool:
        return all(loc.kind == STACK for loc in self.locs)

    @property
    def register_groups(self) -> Tuple[str, ...]:
        return tuple(sorted({loc.group for loc in self.locs if loc.kind == REG}))


@dataclass
class Plan:
    """一次完整调用的落位计划，编解码两端共用同一份计划。"""

    abi: ABI
    signature: Signature
    entries: List[ArgEntry] = field(default_factory=list)
    sret_loc: Optional[Loc] = None
    stack_size: int = 0
    rsa_required: bool = False

    def entry(self, position: int) -> ArgEntry:
        return self.entries[position]


# ---------------------------------------------------------------------------
# 变参提升
# ---------------------------------------------------------------------------
def promote_type(t: Type, abi: ABI, variadic: bool) -> Type:
    """变参标量提升：窄整数提升到 32 位，float 按 ABI 规则提升到 double。

    聚合类型不做提升（合成 ABI 不支持聚合的默认实参提升）。
    """
    if not variadic:
        return t
    if isinstance(t, Int) and abi.variadic_promote_int and t.width < 4:
        return Int(4, t.signed)
    if isinstance(t, Float) and t.width < 8 and abi.variadic_promote_float == "promote_f64":
        return Float(8)
    return t


# ---------------------------------------------------------------------------
# 分块
# ---------------------------------------------------------------------------
def classify_parts(t: Type, abi: ABI) -> List[Part]:
    """把任意参数类型切成寄存器/栈块。"""
    if isinstance(t, Void):
        raise TypeError("Void 不能参与分块")
    if isinstance(t, Int):
        return [Part(INT, 0, t.size, False)]
    if isinstance(t, Float):
        return [Part(FLT, 0, t.size, True)]

    leaves = float_leaves(t)
    if leaves is not None and len(leaves) <= abi.hfa_max:
        # 齐次浮点聚合：每个浮点叶子一个浮点槽
        return [
            Part(FLT, offset, leaf.size, True)
            for offset, leaf in walk_leaf_ranges(t)
        ]

    # 混合聚合：按固定槽宽切块，逐块判定类别
    slot = abi.slot_size
    leaf_ranges = walk_leaf_ranges(t)
    parts: List[Part] = []
    for start in range(0, t.size, slot):
        end = min(start + slot, t.size)
        categories = set()
        for off, leaf in leaf_ranges:
            if off < end and off + leaf.size > start:
                categories.add(FLT if leaf.kind == "float" else INT)
        # 纯填充块（理论上只可能出现在尾部）按整数块处理；
        # 同时含整数与浮点叶子的混合块按整数块处理。
        group = FLT if categories == {FLT} else INT
        parts.append(Part(group, start, end - start, False))
    return parts


def _required_slots(parts: List[Part]) -> dict:
    need = {INT: 0, FLT: 0}
    for p in parts:
        need[p.group] += 1
    return need


def fits_in_regs(return_type: Type, abi: ABI) -> bool:
    """返回类型能否整体放进寄存器（用于大返回值判定）。"""
    if isinstance(return_type, Void) or return_type.size == 0:
        return True
    parts = classify_parts(return_type, abi)
    need = _required_slots(parts)
    return need[INT] <= abi.int_regs and need[FLT] <= abi.float_regs


def needs_sret(return_type: Type, abi: ABI) -> bool:
    """大返回值判定：超尺寸阈值或寄存器装不下时走隐藏指针。"""
    if isinstance(return_type, Void) or return_type.size == 0:
        return False
    if return_type.size > abi.large_return_size:
        return True
    return not fits_in_regs(return_type, abi)


# ---------------------------------------------------------------------------
# 落位
# ---------------------------------------------------------------------------
class _StackCursor:
    """顺序栈块分配器：每个块按槽宽对齐，记录总栈区大小。"""

    def __init__(self, slot_size: int) -> None:
        self._cursor = 0
        self._slot = slot_size

    def alloc(self, size: int) -> int:
        offset = self._cursor
        slots = (size + self._slot - 1) // self._slot
        self._cursor = offset + slots * self._slot
        return offset

    @property
    def size(self) -> int:
        return self._cursor


def _all_hfa(parts: List[Part]) -> bool:
    return bool(parts) and all(p.hfa for p in parts)


def allocate(signature: Signature, abi: ABI) -> Plan:
    """按 ``abi`` 的传参规则解出整份调用的落位计划。"""
    plan = Plan(abi=abi, signature=signature)
    ni = nf = 0
    stack = _StackCursor(abi.stack_slot_size)

    # 1) 大返回值先消耗隐藏指针槽（整数分组，装不下则落栈）
    if needs_sret(signature.return_type, abi):
        if ni < abi.int_regs:
            plan.sret_loc = Loc.reg(INT, ni, abi.slot_size)
            ni += 1
        else:
            plan.sret_loc = Loc.stack(stack.alloc(abi.slot_size), abi.slot_size)

    # 2) 逐实参落位
    for position, param in enumerate(signature.params):
        eff = promote_type(param.type, abi, param.variadic)
        parts = classify_parts(eff, abi)
        locs: List[Loc] = []
        force_stack = param.variadic and abi.variadic_reg_usage == VAR_STACK_ONLY

        if not force_stack and abi.spill_policy == SPILL_ALL:
            need = _required_slots(parts)
            whole_fits = ni + need[INT] <= abi.int_regs and nf + need[FLT] <= abi.float_regs
            if whole_fits:
                for p in parts:
                    if p.group == INT:
                        locs.append(Loc.reg(INT, ni, p.size))
                        ni += 1
                    else:
                        locs.append(Loc.reg(FLT, nf, p.size))
                        nf += 1
            else:
                for p in parts:
                    locs.append(Loc.stack(stack.alloc(p.size), p.size))

        elif not force_stack and abi.spill_policy == SPILL_SPLIT:
            if _all_hfa(parts):
                # HFA 要求连续浮点槽，不足则整个 HFA 落栈
                need = len(parts)
                if nf + need <= abi.float_regs:
                    for p in parts:
                        locs.append(Loc.reg(FLT, nf, p.size))
                        nf += 1
                else:
                    for p in parts:
                        locs.append(Loc.stack(stack.alloc(p.size), p.size))
            else:
                for p in parts:
                    if p.group == INT and ni < abi.int_regs:
                        locs.append(Loc.reg(INT, ni, p.size))
                        ni += 1
                    elif p.group == FLT and nf < abi.float_regs:
                        locs.append(Loc.reg(FLT, nf, p.size))
                        nf += 1
                    else:
                        locs.append(Loc.stack(stack.alloc(p.size), p.size))
        else:
            # 变参整组落栈
            for p in parts:
                locs.append(Loc.stack(stack.alloc(p.size), p.size))

        plan.entries.append(
            ArgEntry(
                position=position,
                orig_type=param.type,
                eff_type=eff,
                variadic=param.variadic,
                parts=parts,
                locs=locs,
            )
        )

    plan.stack_size = stack.size
    plan.rsa_required = signature.variadic and abi.rsa_enabled
    return plan


def allocate_return(return_type: Type, abi: ABI) -> Optional[List[Tuple[Part, Loc]]]:
    """回程返回值的寄存器落位（走 sret 时返回 None）。"""
    if needs_sret(return_type, abi):
        return None
    if isinstance(return_type, Void) or return_type.size == 0:
        return []
    parts = classify_parts(return_type, abi)
    counters = {INT: 0, FLT: 0}
    out: List[Tuple[Part, Loc]] = []
    for p in parts:
        idx = counters[p.group]
        counters[p.group] += 1
        out.append((p, Loc.reg(p.group, idx, p.size)))
    return out
