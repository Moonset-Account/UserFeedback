"""组合逻辑门的四值求值。

门输入为高阻时按未知参与运算（高阻不是合法逻辑电平）；
任何未知输入通常使输出未知，短路可确定的情形除外。
门本身产生的驱动永远不会是高阻。
"""

from __future__ import annotations

from typing import Callable, Dict

from .values import Value


def _known_bits(values: list[Value]):
    """返回 (是否全部已知, 已知位布尔列表)。"""
    bits: list[bool] = []
    all_known = True
    for value in values:
        if value is Value.ZERO:
            bits.append(False)
        elif value is Value.ONE:
            bits.append(True)
        else:  # X 或 Z 对门而言都是未知
            all_known = False
            bits.append(False)
    return all_known, bits


def gate_not(values: list[Value]) -> Value:
    (a,) = values
    if a is Value.ZERO:
        return Value.ONE
    if a is Value.ONE:
        return Value.ZERO
    return Value.X


def gate_buf(values: list[Value]) -> Value:
    (a,) = values
    if a is Value.ZERO or a is Value.ONE:
        return a
    return Value.X


def gate_and(values: list[Value]) -> Value:
    all_known, bits = _known_bits(values)
    if all_known:
        return Value.ONE if all(bits) else Value.ZERO
    # 存在确定的 0 即可确定输出 0（控制位短路）。
    if any(value is Value.ZERO for value in values):
        return Value.ZERO
    return Value.X


def gate_or(values: list[Value]) -> Value:
    all_known, bits = _known_bits(values)
    if all_known:
        return Value.ONE if any(bits) else Value.ZERO
    # 存在确定的 1 即可确定输出 1（控制位短路）。
    if any(value is Value.ONE for value in values):
        return Value.ONE
    return Value.X


def gate_nand(values: list[Value]) -> Value:
    result = gate_and(values)
    return gate_not([result]) if result.is_known else Value.X


def gate_nor(values: list[Value]) -> Value:
    result = gate_or(values)
    return gate_not([result]) if result.is_known else Value.X


def gate_xor(values: list[Value]) -> Value:
    all_known, bits = _known_bits(values)
    if not all_known:
        return Value.X
    parity = 0
    for bit in bits:
        parity ^= int(bit)
    return Value.ONE if parity else Value.ZERO


def gate_xnor(values: list[Value]) -> Value:
    result = gate_xor(values)
    return gate_not([result]) if result.is_known else Value.X


GATE_FUNCTIONS: Dict[str, Callable[[list[Value]], Value]] = {
    "NOT": gate_not,
    "BUF": gate_buf,
    "AND": gate_and,
    "OR": gate_or,
    "NAND": gate_nand,
    "NOR": gate_nor,
    "XOR": gate_xor,
    "XNOR": gate_xnor,
}
