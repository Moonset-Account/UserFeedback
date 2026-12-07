"""仅供本地合成功能测试/演示使用的固定弱群参数。

这组参数由离线 Miller-Rabin 搜索得到（``p = 2q + 1`` 的安全素数型
32 位阶群），运行时会再次经过 :meth:`GroupParams.ensure_valid` 校验。

**安全声明：位数极小，离散对数可被普通计算机瞬间求解，绝不允许用于
真实审计或任何安全场景。** 真实部署必须由调用方提供达到安全强度的
素数阶群参数（例如 256 位阶以上的椭圆曲线群或同等强度的 DSA 子群），
并保证 Pedersen 两个基之间的离散对数关系无人知晓。
"""

from __future__ import annotations

from .group import GroupParams

# 离线生成（随机种子 20261208），并在测试中由 ensure_valid() 复核。
SYNTH_P = 5_791_004_159
SYNTH_Q = 2_895_502_079
SYNTH_G = 3_687_001_883
SYNTH_H = 4_459_551_884

# 手工可验算的极小群：23 = 2*11 + 1，g=4、h=18 均为阶 11 的元素。
TINY_P = 23
TINY_Q = 11
TINY_G = 4
TINY_H = 18


def synthetic_group() -> GroupParams:
    """返回固定的中等偏小合成群（协议测试主用）。"""
    return GroupParams(p=SYNTH_P, q=SYNTH_Q, g=SYNTH_G, h=SYNTH_H)


def tiny_group() -> GroupParams:
    """返回 p=23, q=11 的极小群（底层代数单元测试用）。"""
    return GroupParams(p=TINY_P, q=TINY_Q, g=TINY_G, h=TINY_H)
