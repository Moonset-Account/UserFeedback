"""framebridge —— 合成 ABI 之间的调用帧桥接库。

子模块：

* :mod:`framebridge.types`     整数/浮点/数组/嵌套结构组成的类型树与布局
* :mod:`framebridge.abi`       合成 ABI 描述（寄存器分组、传参规则、字节序）
* :mod:`framebridge.signature` 函数签名、变参、返回值与隐藏指针规则
* :mod:`framebridge.frame`     帧/寄存器/栈/寄存器保存区抽象
* :mod:`framebridge.allocate`  类型分块与参数落位（落栈/拆分策略）
* :mod:`framebridge.encode`    逻辑值与物理帧的编解码
* :mod:`framebridge.bridge`    源帧解码、目标帧生成、回程结果映射

本库只做纯软件的布局与搬运模拟，不包含任何真实目标的调用约定攻击或利用代码。
"""

from framebridge.types import (
    Type,
    Void,
    Int,
    Float,
    Array,
    Struct,
    Field,
    i8,
    i16,
    i32,
    i64,
    u8,
    u16,
    u32,
    u64,
    f32,
    f64,
)
from framebridge.abi import ABI, INT, FLT, north_abi, south_abi
from framebridge.signature import Signature, Param
from framebridge.frame import Frame, Memory
from framebridge.allocate import (
    Part,
    Loc,
    ArgEntry,
    Plan,
    REG,
    STACK,
    classify_parts,
    allocate,
    needs_sret,
)
from framebridge.encode import (
    serialize,
    deserialize,
    equal_values,
    mask_padding,
    encode_frame,
    decode_frame,
    encode_return,
    decode_return,
)
from framebridge.bridge import Bridge, round_trip

__all__ = [
    # 类型树
    "Type",
    "Void",
    "Int",
    "Float",
    "Array",
    "Struct",
    "Field",
    "i8",
    "i16",
    "i32",
    "i64",
    "u8",
    "u16",
    "u32",
    "u64",
    "f32",
    "f64",
    # ABI
    "ABI",
    "INT",
    "FLT",
    "north_abi",
    "south_abi",
    # 签名
    "Signature",
    "Param",
    # 帧
    "Frame",
    "Memory",
    # 分块/落位
    "Part",
    "Loc",
    "ArgEntry",
    "Plan",
    "REG",
    "STACK",
    "classify_parts",
    "allocate",
    "needs_sret",
    # 编解码
    "serialize",
    "deserialize",
    "equal_values",
    "mask_padding",
    "encode_frame",
    "decode_frame",
    "encode_return",
    "decode_return",
    # 桥接
    "Bridge",
    "round_trip",
]
