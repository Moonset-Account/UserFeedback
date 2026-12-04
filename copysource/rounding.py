"""固定舍入规则。

题面只规定“按机器规则舍入到整点”，本库把它固定为 half-up（四舍五入、
.5 向正无穷方向进位），并在 README 中声明。所有运算都使用
:class:`fractions.Fraction`，因此舍入判定是精确的，不存在浮点误差。
"""

from __future__ import annotations

from fractions import Fraction

__all__ = ["round_half_up", "coerce_fraction"]


def round_half_up(value: Fraction | int | str) -> int:
    """把有理数按 half-up 规则舍入为整数。

    对 ``x = n / d``（``d > 0``）返回 ``floor(x + 1/2)``，即
    ``(2n + d) // (2d)``。平局（小数部分恰为 1/2）向正无穷方向进位。
    例如 ``5/2 -> 3``，``-5/2 -> -2``，``7/3 -> 2``。

    ``float`` 不被接受，以免二进制浮点表示带来的隐性舍入。
    """

    frac = coerce_fraction(value, "value")
    return (2 * frac.numerator + frac.denominator) // (2 * frac.denominator)


def coerce_fraction(value: object, name: str = "value") -> Fraction:
    """把 int / Fraction / "p/q" 字符串 / (num, den) 元组转成 Fraction。

    拒绝 bool 与 float：前者会与整数混淆，后者不能保证十进制意图精确。
    分母为零、格式错误或类型不支持时抛出 ValueError/TypeError。
    """

    if isinstance(value, bool):
        raise TypeError(f"{name} 不接受 bool: {value!r}")
    if isinstance(value, float):
        raise TypeError(
            f"{name} 不接受 float（请改用 Fraction 或 'p/q' 字符串）: {value!r}"
        )
    if isinstance(value, tuple):
        if len(value) != 2:
            raise ValueError(f"{name} 的二元组必须是 (分子, 分母): {value!r}")
        numerator, denominator = value
        # bool 混在元组里也要拒绝。
        if isinstance(numerator, bool) or isinstance(denominator, bool):
            raise TypeError(f"{name} 的分子/分母不接受 bool: {value!r}")
        try:
            return Fraction(numerator, denominator)
        except (TypeError, ValueError, ZeroDivisionError) as exc:
            raise ValueError(f"{name} 不是合法有理数: {value!r}") from exc
    if isinstance(value, Fraction):
        return value
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, str):
        try:
            return Fraction(value)
        except (ValueError, ZeroDivisionError) as exc:
            raise ValueError(f"{name} 不是合法有理数字符串: {value!r}") from exc
    raise TypeError(f"{name} 类型不支持: {type(value).__name__}")
