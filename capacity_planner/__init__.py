"""本地容量预估模块（按内容摘要标识的镜像层）。

模块对外提供：

* 数据模型：``Layer`` / ``Image`` / ``Node`` / ``MountPoint`` / ``LayerCopy`` /
  ``ContainerRef`` 以及一组预取、容器、清理事件；
* 引擎：``CapacityPlanner``，重放滚动替换过程，给出每个节点随时间的驻留与峰值，
  并在越限时定位仍在占用空间的层及调用者；
* 报告：``CapacityReport`` / ``Occupant`` / ``Sample`` / ``Breach`` /
  ``CleanupRecord``。

只使用 Python 标准库，所有输入均为本地合成数据，不访问任何外部目标。
"""

from .models import (
    CleanupLayer,
    Container,
    ContainerRef,
    Event,
    Image,
    Layer,
    LayerCopy,
    MountPoint,
    Node,
    PrefetchImage,
    StartContainer,
    StopContainer,
    SwitchContainer,
)
from .engine import (
    Breach,
    CapacityPlanner,
    CapacityReport,
    CleanupRecord,
    Occupant,
    Sample,
)

__all__ = [
    # 模型
    "Layer",
    "Image",
    "Node",
    "MountPoint",
    "LayerCopy",
    "ContainerRef",
    "Container",
    "Event",
    "PrefetchImage",
    "StartContainer",
    "SwitchContainer",
    "StopContainer",
    "CleanupLayer",
    # 引擎与报告
    "CapacityPlanner",
    "CapacityReport",
    "Occupant",
    "Sample",
    "Breach",
    "CleanupRecord",
]
