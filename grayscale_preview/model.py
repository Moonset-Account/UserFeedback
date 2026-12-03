"""数据模型：坐标矩形与处理链操作。

处理链由四种操作组成，均可直接用 Python 对象构造，也可从 JSON 风格的
dict 规格解析（见 :func:`parse_operation`）：

* :class:`CropOp`   裁切（当前坐标中的半开矩形）
* :class:`MirrorOp` 镜像（左右 / 上下 / 双向）
* :class:`FilterOp` 带权滤波（非负整数核，边界最近像素扩展）
* :class:`SampleOp` 隔点取样（给定步长与起始偏移）
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence


def is_int(value: Any) -> bool:
    """判断是否为真正的整数（排除 bool，因为 ``bool`` 是 ``int`` 子类）。"""
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass(frozen=True)
class Rect:
    """半开矩形 ``[y0, y1) x [x0, x1)``，坐标顺序为 ``(行 y, 列 x)``。"""

    y0: int
    x0: int
    y1: int
    x1: int

    def __post_init__(self) -> None:
        for name in ("y0", "x0", "y1", "x1"):
            if not is_int(getattr(self, name)):
                raise TypeError(f"Rect.{name} 必须是整数，收到 {getattr(self, name)!r}")
        if self.y0 < 0 or self.x0 < 0:
            raise ValueError(f"矩形坐标不能为负: {self!r}")
        if self.y1 < self.y0 or self.x1 < self.x0:
            raise ValueError(f"矩形要求 y1>=y0 且 x1>=x0（半开区间）: {self!r}")

    @property
    def height(self) -> int:
        return self.y1 - self.y0

    @property
    def width(self) -> int:
        return self.x1 - self.x0

    def contains(self, y: int, x: int) -> bool:
        return self.y0 <= y < self.y1 and self.x0 <= x < self.x1

    def bounds_check(self, height: int, width: int, what: str = "矩形") -> None:
        """确认矩形完整落在 ``height x width`` 的阵列内（允许边界等于尺寸）。"""
        if self.y1 > height or self.x1 > width:
            raise ValueError(
                f"{what} {self} 超出阵列范围 {height}x{width}；"
                f"坐标约定为 (y, x) 半开区间"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "y0": self.y0,
            "x0": self.x0,
            "y1": self.y1,
            "x1": self.x1,
            # 同时给出左上角 + 尺寸形式，便于阅读与对接。
            "y": self.y0,
            "x": self.x0,
            "height": self.height,
            "width": self.width,
        }

    @classmethod
    def coerce(cls, obj: Any) -> "Rect":
        """把 ``Rect``、四元序列或多种 dict 形式统一成 :class:`Rect`。"""
        if isinstance(obj, Rect):
            return obj
        if isinstance(obj, dict):
            return cls._from_dict(obj)
        if isinstance(obj, (list, tuple)):
            if len(obj) != 4:
                raise ValueError(f"矩形四元组必须包含 4 个整数 (y0,x0,y1,x1)，收到 {obj!r}")
            return cls(obj[0], obj[1], obj[2], obj[3])  # type: ignore[arg-type]
        raise TypeError(f"无法把 {obj!r} 解释为矩形")

    @staticmethod
    def _from_dict(data: dict[str, Any]) -> "Rect":
        if all(k in data for k in ("y0", "x0", "y1", "x1")):
            return Rect(data["y0"], data["x0"], data["y1"], data["x1"])
        if all(k in data for k in ("top", "left", "bottom", "right")):
            return Rect(data["top"], data["left"], data["bottom"], data["right"])
        if all(k in data for k in ("y", "x", "height", "width")):
            y, x = data["y"], data["x"]
            return Rect(y, x, y + data["height"], x + data["width"])
        if all(k in data for k in ("y", "x", "h", "w")):
            y, x = data["y"], data["x"]
            return Rect(y, x, y + data["h"], x + data["w"])
        raise ValueError(
            f"无法识别的矩形描述（支持 y0/x0/y1/x1 或 y/x/height/width）: {data!r}"
        )


@dataclass(frozen=True)
class CropOp:
    """裁切当前阵列的半开矩形 ``[y0,y1) x [x0,x1)``，结果非空。"""

    y0: int
    x0: int
    y1: int
    x1: int

    def __post_init__(self) -> None:
        Rect(self.y0, self.x0, self.y1, self.x1)
        if self.y1 <= self.y0 or self.x1 <= self.x0:
            raise ValueError("裁切区域必须非空（y1>y0 且 x1>x0）")

    @property
    def kind(self) -> str:
        return "crop"

    def rect(self) -> Rect:
        return Rect(self.y0, self.x0, self.y1, self.x1)

    def params(self) -> dict[str, Any]:
        return {"y0": self.y0, "x0": self.x0, "y1": self.y1, "x1": self.x1}

    @classmethod
    def from_spec(cls, spec: dict[str, Any]) -> "CropOp":
        rect = Rect.coerce(spec["rect"]) if "rect" in spec else Rect.coerce(spec)
        return cls(rect.y0, rect.x0, rect.y1, rect.x1)


_MIRROR_ALIASES: dict[str, str] = {
    "horizontal": "horizontal",
    "h": "horizontal",
    "x": "horizontal",
    "lr": "horizontal",
    "fliplr": "horizontal",
    "left-right": "horizontal",
    "left_right": "horizontal",
    "左右": "horizontal",
    "左右镜像": "horizontal",
    "水平": "horizontal",
    "水平镜像": "horizontal",
    "vertical": "vertical",
    "v": "vertical",
    "y": "vertical",
    "tb": "vertical",
    "flipud": "vertical",
    "top-bottom": "vertical",
    "top_bottom": "vertical",
    "上下": "vertical",
    "上下镜像": "vertical",
    "垂直": "vertical",
    "垂直镜像": "vertical",
    "both": "both",
    "hv": "both",
    "xy": "both",
    "flipboth": "both",
    "双向": "both",
    "双向镜像": "both",
}


@dataclass(frozen=True)
class MirrorOp:
    """镜像操作。

    ``axis="horizontal"``（默认）表示左右镜像，即反转列 ``x -> W-1-x``；
    ``axis="vertical"`` 表示上下镜像，反转行 ``y -> H-1-y``；
    ``axis="both"`` 同时反转两者。
    """

    axis: str = "horizontal"

    def __post_init__(self) -> None:
        if self.axis not in _MIRROR_ALIASES.values():
            raise ValueError(
                f"未知镜像方向 {self.axis!r}，可选 horizontal/vertical/both"
            )

    @property
    def kind(self) -> str:
        return "mirror"

    def canonical_axis(self) -> str:
        return _MIRROR_ALIASES[self.axis]

    def params(self) -> dict[str, Any]:
        return {"axis": self.canonical_axis()}

    @classmethod
    def from_spec(cls, spec: dict[str, Any]) -> "MirrorOp":
        raw = spec.get("axis", spec.get("direction", spec.get("flip", "horizontal")))
        key = str(raw).strip().lower()
        if key not in _MIRROR_ALIASES:
            raise ValueError(f"未知镜像方向 {raw!r}")
        return cls(_MIRROR_ALIASES[key])


@dataclass(frozen=True)
class FilterOp:
    """带权滤波（互相关形式，核不翻转）。

    对输出像素 ``(y, x)``，核位 ``(ky, kx)`` 采样源坐标
    ``(y + ky - anchor_y, x + kx - anchor_x)``，越界后按最近像素钳制到
    边界。锚点默认为 ``(kh // 2, kw // 2)``（奇数核即几何中心）。

    * 权重必须是非负整数；权重为 0 的核位完全忽略（不取值、不传播影响）。
    * ``normalize=True``（默认）时输出加权平均的最近整数（非负数值下
      半入）；``rounding="floor"`` 时向下取整。
    * ``normalize=False`` 时输出整数加权和；全零核输出 0 且不依赖任何像素。
    """

    kernel: tuple[tuple[int, ...], ...]
    normalize: bool = True
    rounding: str = "half_up"
    anchor_y: int | None = None
    anchor_x: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.normalize, bool):
            raise TypeError("normalize 必须是 bool")
        if self.rounding not in ("half_up", "floor"):
            raise ValueError("rounding 仅支持 'half_up' 或 'floor'")
        kernel = self.kernel
        if not isinstance(kernel, (list, tuple)) or len(kernel) == 0:
            raise ValueError("滤波核必须是非空二维整数阵列")
        normalized: list[tuple[int, ...]] = []
        width: int | None = None
        for row in kernel:
            if not isinstance(row, (list, tuple)) or len(row) == 0:
                raise ValueError("滤波核的每一行必须是非空阵列")
            new_row: list[int] = []
            for weight in row:
                if not is_int(weight):
                    raise TypeError(f"滤波权重必须是整数，收到 {weight!r}")
                if weight < 0:
                    raise ValueError(f"滤波权重必须非负，收到 {weight}")
                new_row.append(int(weight))
            if width is None:
                width = len(new_row)
            elif len(new_row) != width:
                raise ValueError("滤波核各行宽度必须一致")
            normalized.append(tuple(new_row))
        object.__setattr__(self, "kernel", tuple(normalized))
        for name, anchor in (("anchor_y", self.anchor_y), ("anchor_x", self.anchor_x)):
            if anchor is not None and not is_int(anchor):
                raise TypeError(f"{name} 必须是整数或 None")

    @property
    def kind(self) -> str:
        return "filter"

    @property
    def kernel_height(self) -> int:
        return len(self.kernel)

    @property
    def kernel_width(self) -> int:
        return len(self.kernel[0])

    def anchors(self) -> tuple[int, int]:
        return (
            self.anchor_y if self.anchor_y is not None else self.kernel_height // 2,
            self.anchor_x if self.anchor_x is not None else self.kernel_width // 2,
        )

    def params(self) -> dict[str, Any]:
        return {
            "kernel": [list(row) for row in self.kernel],
            "normalize": self.normalize,
            "rounding": self.rounding,
            "anchor_y": self.anchor_y,
            "anchor_x": self.anchor_x,
        }

    @classmethod
    def from_spec(cls, spec: dict[str, Any]) -> "FilterOp":
        if "kernel" not in spec:
            raise ValueError("filter 操作缺少 kernel")
        anchor_y = spec.get("anchor_y")
        anchor_x = spec.get("anchor_x")
        anchor = spec.get("anchor")
        if anchor is not None:
            if isinstance(anchor, (list, tuple)) and len(anchor) == 2:
                anchor_y = anchor[0] if anchor_y is None else anchor_y
                anchor_x = anchor[1] if anchor_x is None else anchor_x
            elif is_int(anchor):
                anchor_y = anchor if anchor_y is None else anchor_y
                anchor_x = anchor if anchor_x is None else anchor_x
        return cls(
            kernel=spec["kernel"],
            normalize=bool(spec.get("normalize", True)),
            rounding=str(spec.get("rounding", "half_up")),
            anchor_y=anchor_y,
            anchor_x=anchor_x,
        )


@dataclass(frozen=True)
class SampleOp:
    """隔点取样：按步长与偏移抽取 ``offset + k*step`` 的行/列。

    ``step`` 为取样间距（2 表示每隔一个点取一个，即取索引 0,2,4,...）。
    两个轴可分别指定，例如 ``step=(2, 3)``、``offset=(1, 0)``。
    """

    step_y: int = 2
    step_x: int = 2
    offset_y: int = 0
    offset_x: int = 0

    def __post_init__(self) -> None:
        for name in ("step_y", "step_x", "offset_y", "offset_x"):
            if not is_int(getattr(self, name)):
                raise TypeError(f"SampleOp.{name} 必须是整数")
        if self.step_y < 1 or self.step_x < 1:
            raise ValueError("取样步长 step 必须 >= 1")
        if self.offset_y < 0 or self.offset_x < 0:
            raise ValueError("取样偏移 offset 必须 >= 0")

    @property
    def kind(self) -> str:
        return "sample"

    def params(self) -> dict[str, Any]:
        return {
            "step_y": self.step_y,
            "step_x": self.step_x,
            "offset_y": self.offset_y,
            "offset_x": self.offset_x,
        }

    @classmethod
    def from_spec(cls, spec: dict[str, Any]) -> "SampleOp":
        if "step_y" in spec or "step_x" in spec:
            step_y = spec.get("step_y", spec.get("step", 2))
            step_x = spec.get("step_x", spec.get("step", 2))
            offset_y = spec.get("offset_y", spec.get("offset", spec.get("start", 0)))
            offset_x = spec.get("offset_x", spec.get("offset", spec.get("start", 0)))
            return cls(int(step_y), int(step_x), int(offset_y), int(offset_x))
        step = spec.get("step", 2)
        if isinstance(step, (list, tuple)):
            if len(step) != 2:
                raise ValueError("step 二元组必须是 (step_y, step_x)")
            step_y, step_x = step
        else:
            step_y = step_x = step
        offset = spec.get("offset", spec.get("start", 0))
        if isinstance(offset, (list, tuple)):
            if len(offset) != 2:
                raise ValueError("offset 二元组必须是 (offset_y, offset_x)")
            offset_y, offset_x = offset
        else:
            offset_y = offset_x = offset
        return cls(int(step_y), int(step_x), int(offset_y), int(offset_x))


Operation = CropOp | MirrorOp | FilterOp | SampleOp

_OP_TYPES: dict[str, type] = {
    "crop": CropOp,
    "mirror": MirrorOp,
    "flip": MirrorOp,
    "filter": FilterOp,
    "conv": FilterOp,
    "convolution": FilterOp,
    "weighted_filter": FilterOp,
    "sample": SampleOp,
    "subsample": SampleOp,
    "stride": SampleOp,
    "downsample": SampleOp,
    "隔点取样": SampleOp,
    "裁切": CropOp,
    "裁剪": CropOp,
    "镜像": MirrorOp,
    "滤波": FilterOp,
    "带权滤波": FilterOp,
}


def parse_operation(spec: Any) -> Operation:
    """把一个操作（Op 对象或 dict 规格）解析成类型化操作对象。"""
    if isinstance(spec, (CropOp, MirrorOp, FilterOp, SampleOp)):
        return spec
    if not isinstance(spec, dict):
        raise TypeError(f"处理链操作必须是 dict 或 Operation，收到 {type(spec)!r}")
    kind = str(spec.get("op", spec.get("type", spec.get("kind", "")))).strip().lower()
    if kind not in _OP_TYPES:
        raise ValueError(
            f"未知处理操作 {kind!r}；支持 crop/mirror/filter/sample"
        )
    return _OP_TYPES[kind].from_spec(spec)


def parse_chain(chain: Sequence[Any] | None) -> list[Operation]:
    """解析整条处理链；``None`` 表示空链（直通）。"""
    if chain is None:
        return []
    if not isinstance(chain, (list, tuple)):
        raise TypeError("chain 必须是操作规格的列表")
    return [parse_operation(spec) for spec in chain]
