"""合成 ABI 描述。

一个 :class:`ABI` 完整描述一套合成调用约定：

* 整数/浮点两个寄存器分组的槽位数与槽宽；
* 结构体分块后的落栈策略（整组落栈或按块拆分）；
* 大返回值阈值与隐藏指针占用的分组；
* 变参标量提升规则、变参是否允许走寄存器以及寄存器保存区（RSA）布局；
* 多字节标量的字节序。

库内置两套刻意不同的合成 ABI：``north_abi`` 与 ``south_abi``，
用于在同一帧上产生不同的落位，从而真正验证往返桥接。
"""

from __future__ import annotations

from dataclasses import dataclass

# 寄存器分组标签
INT = "int"
FLT = "float"

# 落栈策略
SPILL_ALL = "all_or_nothing"   # 任一块放不下 -> 整个实参落栈
SPILL_SPLIT = "split"          # 寄存器与栈之间逐块拆分

# 变参浮点规则
VAR_FP_PROMOTE_F64 = "promote_f64"   # 浮点变参统一提升为 f64
VAR_FP_AS_IS = "as_is"               # 保持原宽度

# 变参寄存器规则
VAR_REGS_ALLOWED = "regs_allowed"    # 变参可继续消耗寄存器
VAR_STACK_ONLY = "stack_only"        # 变参整组走栈（仍写 RSA 快照）


@dataclass(frozen=True)
class ABI:
    """一套合成 ABI 的完整参数化描述。"""

    name: str
    endian: str                       # "little" / "big"
    int_regs: int                     # 整数寄存器槽数
    float_regs: int                   # 浮点寄存器槽数
    slot_size: int                    # 每个寄存器槽的字节宽度（合成值，固定 8）
    spill_policy: str                 # SPILL_ALL / SPILL_SPLIT
    hfa_max: int                      # 单个 HFA 允许占用的最大连续浮点槽数
    large_return_size: int            # 返回值超过该字节数即走隐藏指针
    variadic_promote_int: bool        # 小于 int 的整数变参提升为 32 位
    variadic_promote_float: str       # VAR_FP_PROMOTE_F64 / VAR_FP_AS_IS
    variadic_reg_usage: str           # VAR_REGS_ALLOWED / VAR_STACK_ONLY
    rsa_enabled: bool                 # 是否为变参维护寄存器保存区
    rsa_int_size: int                 # RSA 中整数分组预留槽数（<= int_regs）
    rsa_float_size: int               # RSA 中浮点分组预留槽数（<= float_regs）
    stack_slot_size: int = 8          # 栈块的统一槽宽

    def __post_init__(self) -> None:
        if self.endian not in ("little", "big"):
            raise ValueError("endian 只能是 'little' 或 'big'")
        if self.spill_policy not in (SPILL_ALL, SPILL_SPLIT):
            raise ValueError(f"未知落栈策略 {self.spill_policy!r}")
        if self.slot_size != 8:
            raise ValueError("本合成实现的寄存器槽宽固定为 8 字节")
        if self.hfa_max < 1:
            raise ValueError("hfa_max 至少为 1")
        if self.variadic_promote_float not in (
            VAR_FP_PROMOTE_F64,
            VAR_FP_AS_IS,
        ):
            raise ValueError("未知变参浮点提升规则")
        if self.variadic_reg_usage not in (VAR_REGS_ALLOWED, VAR_STACK_ONLY):
            raise ValueError("未知变参寄存器规则")
        if self.rsa_int_size > self.int_regs or self.rsa_float_size > self.float_regs:
            raise ValueError("RSA 预留槽不能超过对应寄存器分组大小")


def north_abi() -> ABI:
    """北端 ABI：小端，整组落栈，HFA 最多 4 槽，变参可走寄存器。"""
    return ABI(
        name="north",
        endian="little",
        int_regs=8,
        float_regs=8,
        slot_size=8,
        spill_policy=SPILL_ALL,
        hfa_max=4,
        large_return_size=16,
        variadic_promote_int=True,
        variadic_promote_float=VAR_FP_PROMOTE_F64,
        variadic_reg_usage=VAR_REGS_ALLOWED,
        rsa_enabled=True,
        rsa_int_size=8,
        rsa_float_size=8,
    )


def south_abi() -> ABI:
    """南端 ABI：大端，允许逐块拆分，HFA 最多 2 槽，变参整组走栈。"""
    return ABI(
        name="south",
        endian="big",
        int_regs=6,
        float_regs=6,
        slot_size=8,
        spill_policy=SPILL_SPLIT,
        hfa_max=2,
        large_return_size=12,
        variadic_promote_int=True,
        variadic_promote_float=VAR_FP_PROMOTE_F64,
        variadic_reg_usage=VAR_STACK_ONLY,
        rsa_enabled=True,
        rsa_int_size=6,
        rsa_float_size=6,
    )
