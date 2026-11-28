"""GF(256) 有限域运算，域多项式 0x11d（x^8 + x^4 + x^3 + x^2 + 1）。

生成元取 0x03（该多项式下的标准本原元）。所有运算只针对 0..255 的字节值。
"""

# 域多项式：x^8 + x^4 + x^3 + x^2 + 1。
# 注意它与 AES 的 0x11b 不同：在 0x11d 下 0x03 不是本原元，0x02 才是。
FIELD_POLYNOMIAL = 0x11D
# 0x02 是该域下的本原元（生成元）。
GENERATOR = 0x02


def _build_tables():
    """构造对数表与反对数（指数）表。

    exp[i] = GENERATOR ** i（mod 域多项式），i 取 0..509（两倍周期，
    方便乘法直接相加查表而不做额外取模判断）；log 为其逆映射。
    """
    exp = [0] * 510
    log = [0] * 256
    value = 1
    for i in range(255):
        exp[i] = value
        log[value] = i
        value <<= 1
        if value & 0x100:
            value ^= FIELD_POLYNOMIAL
    # 补齐 255..509 的周期延拓。
    for i in range(255, 510):
        exp[i] = exp[i - 255]
    return exp, log


_EXP, _LOG = _build_tables()


def gf256_add(a: int, b: int) -> int:
    """GF(256) 加法即按位异或；减法与加法相同。"""
    return (a ^ b) & 0xFF


def gf256_mul(a: int, b: int) -> int:
    """GF(256) 乘法：基于对数表的指数相加。"""
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def gf256_inv(a: int) -> int:
    """GF(256) 乘法逆元；0 没有逆元。"""
    if a == 0:
        raise ZeroDivisionError("GF(256) 中 0 不存在乘法逆元")
    return _EXP[255 - _LOG[a]]


def gf256_div(a: int, b: int) -> int:
    """GF(256) 除法 a / b；除数为 0 时抛 ZeroDivisionError。"""
    if b == 0:
        raise ZeroDivisionError("GF(256) 中不能除以 0")
    if a == 0:
        return 0
    return _EXP[(_LOG[a] - _LOG[b]) % 255]
