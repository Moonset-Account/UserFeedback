"""函数签名：位置实参、变参与返回类型。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Tuple

from framebridge.types import Type, Void


@dataclass(frozen=True)
class Param:
    """一个形参：类型与是否属于可变参数部分（``...`` 之后）。"""

    type: Type
    variadic: bool = False


class Signature:
    """函数类型描述。

    ``fixed_params`` 为固定部分，``variadic`` 为 True 时其后还可以追加
    若干变参实参；``return_type`` 为 :class:`framebridge.types.Void` 表示无返回值。
    """

    def __init__(
        self,
        params: List[Param] | List[Type] | None = None,
        return_type: Type | None = None,
        variadic: bool = False,
        name: str = "<anon>",
    ):
        laid: List[Param] = []
        for p in params or []:
            if isinstance(p, Param):
                laid.append(p)
            else:
                laid.append(Param(p, False))
        if any(p.variadic for p in laid) and not variadic:
            raise ValueError("存在 variadic 形参时签名必须声明 variadic=True")
        if variadic and any(p.variadic for p in laid):
            # 允许直接传入 Param(..., variadic=True)，此时不再重复声明
            pass
        self.params: Tuple[Param, ...] = tuple(laid)
        self.variadic: bool = variadic or any(p.variadic for p in laid)
        self.return_type: Type = return_type if return_type is not None else Void()
        self.name = name
        for p in self.params:
            if isinstance(p.type, Void):
                raise TypeError("Void 不能作为实参类型")

    def with_variadic_values(self, var_types: List[Type]) -> "Signature":
        """基于固定部分追加变参类型，返回一份完整签名。"""
        if not self.variadic:
            raise ValueError("该签名不是变参签名")
        params = list(self.params) + [Param(t, True) for t in var_types]
        return Signature(
            params=params,
            return_type=self.return_type,
            variadic=True,
            name=self.name,
        )

    def __repr__(self) -> str:  # pragma: no cover - 调试辅助
        ps = ", ".join(
            ("... " if p.variadic else "") + type(p.type).__name__ for p in self.params
        )
        return f"Signature({self.name}({ps})) -> {type(self.return_type).__name__}"
