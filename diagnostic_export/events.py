"""结构化事件定义。

诊断包导出模块处理混合的事件流，包含三类题面规定的事件：

- ``Nameplate``         设备铭牌（设备 -> 原厂生产批次）
- ``BoardReplacement``  板件更换记录（换板前后板件代号独立计算）
- ``BatchReference``    原厂批次引用

另支持 ``BoardRegistration``（板件登记，允许延后登记到已有批次）。

事件既可直接构造，也可用 :func:`parse_event` 从字典解析。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional


@dataclass(frozen=True)
class Nameplate:
    """设备铭牌事件：登记设备及其所属原厂生产批次。"""

    device: str
    serial: str
    model: str
    batch: str
    type: str = "nameplate"


@dataclass(frozen=True)
class BoardReplacement:
    """板件更换事件：``old_board`` 被 ``new_board`` 替换。

    首次装板时 ``old_board`` 为 ``None``。换板前后的板件在导出时
    各自独立计算代号，互不可推导。
    """

    device: str
    old_board: Optional[str]
    new_board: str
    type: str = "board_replacement"


@dataclass(frozen=True)
class BatchReference:
    """原厂批次引用事件：登记原厂批次的外部参照信息。"""

    batch: str
    oem: str
    description: str = ""
    type: str = "batch_reference"


@dataclass(frozen=True)
class BoardRegistration:
    """板件登记事件：把板件登记到某设备 / 批次。

    允许在批次已建立（甚至已部分外发）之后延后登记。
    """

    board: str
    device: str
    batch: str
    type: str = "board_registration"


_EVENT_TYPES = {
    "nameplate": Nameplate,
    "board_replacement": BoardReplacement,
    "batch_reference": BatchReference,
    "board_registration": BoardRegistration,
}


def parse_event(raw: Mapping[str, Any]):
    """把字典形式的结构化事件解析为对应的事件对象。

    ``raw`` 必须含 ``type`` 字段；其余字段与事件构造参数同名。
    未知类型或缺字段抛出 ``ValueError``。
    """

    if "type" not in raw:
        raise ValueError("事件缺少 type 字段")
    event_type = raw["type"]
    cls = _EVENT_TYPES.get(event_type)
    if cls is None:
        raise ValueError(f"未知事件类型: {event_type!r}")
    kwargs = {k: v for k, v in raw.items() if k != "type"}
    try:
        return cls(**kwargs)
    except TypeError as exc:
        raise ValueError(f"事件 {event_type!r} 字段不合法: {exc}") from exc
