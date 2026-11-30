"""类型树：整数、浮点、数组与嵌套结构。

布局规则是自包含的合成规则（不依赖任何真实平台的头文件）：

* 每个类型有 ``size``（字节）与 ``alignment``（字节对齐）；
* 整数/浮点按自身宽度对齐；数组对齐 = 元素对齐；结构对齐 = 最大字段对齐；
* 结构字段依次摆放，按对齐要求插入填充；结构体尾部补到自身对齐的整数倍；
* 布局本身与字节序无关，字节序只影响多字节标量的序列化。
"""

from __future__ import annotations

from dataclasses import dataclass, field as _dc_field
from typing import Any, List, Mapping, Sequence, Tuple


class Type:
    """所有类型的抽象基类。"""

    size: int = 0
    alignment: int = 1
    #: 供分块器使用的标签，"int" / "float" / "array" / "struct" / "void"
    kind: str = "type"

    def is_float_scalar(self) -> bool:
        return self.kind == "float"

    def is_int_scalar(self) -> bool:
        return self.kind == "int"


class Void(Type):
    """空类型，用于无返回值函数。不能作为实参类型。"""

    size = 0
    alignment = 1
    kind = "void"

    def __repr__(self) -> str:  # pragma: no cover - 调试辅助
        return "Void()"


@dataclass(frozen=True)
class Int(Type):
    """整数标量。

    ``signed`` 决定取值范围检查与反序列化时的符号扩展，宽度必须是 1/2/4/8。
    """

    width: int
    signed: bool = True

    kind = "int"

    def __post_init__(self) -> None:
        if self.width not in (1, 2, 4, 8):
            raise ValueError(f"不支持的整数宽度: {self.width}")
        object.__setattr__(self, "size", self.width)
        object.__setattr__(self, "alignment", self.width)


@dataclass(frozen=True)
class Float(Type):
    """IEEE-754 浮点标量，宽度 4（f32）或 8（f64）。"""

    width: int

    kind = "float"

    def __post_init__(self) -> None:
        if self.width not in (4, 8):
            raise ValueError(f"不支持的浮点宽度: {self.width}")
        object.__setattr__(self, "size", self.width)
        object.__setattr__(self, "alignment", self.width)


@dataclass(frozen=True)
class Array(Type):
    """定长数组 ``element[count]``。"""

    element: Type
    count: int

    kind = "array"

    def __post_init__(self) -> None:
        if self.count < 0:
            raise ValueError("数组长度不能为负")
        object.__setattr__(self, "size", self.element.size * self.count)
        object.__setattr__(self, "alignment", self.element.alignment)


@dataclass(frozen=True)
class Field:
    """结构体具名字段。"""

    name: str
    type: Type
    offset: int = 0


@dataclass(frozen=True)
class Struct(Type):
    """具名字段组成的结构体，按声明顺序做 C 风格自然对齐布局。"""

    name: str
    fields: Tuple[Field, ...]
    size: int = _dc_field(default=0)
    alignment: int = _dc_field(default=1)

    kind = "struct"

    def __init__(self, name: str, fields: Sequence[Tuple[str, Type] | Field]):
        if not fields:
            raise ValueError("空结构体不在本合成 ABI 支持范围内")
        laid_out: List[Field] = []
        max_align = 1
        cursor = 0
        for f in fields:
            if isinstance(f, Field):
                ftype, fname = f.type, f.name
            else:
                fname, ftype = f
            if not isinstance(fname, str) or not fname:
                raise ValueError("字段名必须是非空字符串")
            pad = (-cursor) % ftype.alignment
            cursor += pad
            laid_out.append(Field(fname, ftype, cursor))
            cursor += ftype.size
            max_align = max(max_align, ftype.alignment)
        # 尾部填充到结构体对齐的整数倍
        tail = (-cursor) % max_align
        cursor += tail
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "fields", tuple(laid_out))
        object.__setattr__(self, "size", cursor)
        object.__setattr__(self, "alignment", max_align)

    def field(self, name: str) -> Field:
        for f in self.fields:
            if f.name == name:
                return f
        raise KeyError(f"结构体 {self.name!r} 没有字段 {name!r}")


# ---------------------------------------------------------------------------
# 常用标量单例
# ---------------------------------------------------------------------------
i8 = Int(1, True)
i16 = Int(2, True)
i32 = Int(4, True)
i64 = Int(8, True)
u8 = Int(1, False)
u16 = Int(2, False)
u32 = Int(4, False)
u64 = Int(8, False)
f32 = Float(4)
f64 = Float(8)


# ---------------------------------------------------------------------------
# 结构遍历辅助
# ---------------------------------------------------------------------------
def walk_leaf_ranges(t: Type, base: int = 0) -> List[Tuple[int, Type]]:
    """返回 ``[(绝对偏移, 标量类型), ...]``，按内存顺序覆盖所有叶子标量。"""
    if t.kind in ("int", "float"):
        return [(base, t)]
    if t.kind == "array":
        assert isinstance(t, Array)
        out: List[Tuple[int, Type]] = []
        for i in range(t.count):
            out.extend(walk_leaf_ranges(t.element, base + i * t.element.size))
        return out
    if t.kind == "struct":
        assert isinstance(t, Struct)
        out = []
        for fld in t.fields:
            out.extend(walk_leaf_ranges(fld.type, base + fld.offset))
        return out
    if t.kind == "void":
        return []
    raise TypeError(f"无法遍历类型 {t!r}")


def float_leaves(t: Type) -> List[Float] | None:
    """若类型是齐次浮点聚合（HFA），返回同宽浮点叶子列表；否则返回 None。

    HFA 判定（合成规则）：

    * 所有叶子标量都是浮点，且宽度完全相同；
    * 至少包含一个叶子；
    * 标量浮点自身也视作单元素 HFA，由分块器统一处理。
    """
    if t.kind == "float":
        assert isinstance(t, Float)
        return [t]
    if t.kind == "array":
        assert isinstance(t, Array)
        sub = float_leaves(t.element)
        if sub is None:
            return None
        out: List[Float] = []
        for _ in range(t.count):
            out.extend(sub)
        return out if out else None
    if t.kind == "struct":
        assert isinstance(t, Struct)
        out = []
        for fld in t.fields:
            sub = float_leaves(fld.type)
            if sub is None:
                return None
            out.extend(sub)
        return out if out else None
    return None


def check_value_shape(t: Type, value: Any) -> None:
    """对逻辑值做轻量形状检查，尽早报出调用方的构造错误。"""
    if t.kind in ("int", "float"):
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise TypeError(f"{t} 期望 int/float，得到 {type(value).__name__}")
        return
    if t.kind == "array":
        assert isinstance(t, Array)
        if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
            raise TypeError(f"{t} 期望序列，得到 {type(value).__name__}")
        if len(value) != t.count:
            raise ValueError(f"{t} 期望 {t.count} 个元素，得到 {len(value)}")
        for item in value:
            check_value_shape(t.element, item)
        return
    if t.kind == "struct":
        assert isinstance(t, Struct)
        if not isinstance(value, Mapping):
            raise TypeError(f"{t} 期望字段映射，得到 {type(value).__name__}")
        names = {f.name for f in t.fields}
        missing = names - set(value)
        extra = set(value) - names
        if missing or extra:
            raise ValueError(
                f"{t.name} 字段不匹配，缺失={sorted(missing)} 多余={sorted(extra)}"
            )
        for fld in t.fields:
            check_value_shape(fld.type, value[fld.name])
        return
    raise TypeError(f"无法检查类型 {t!r}")
