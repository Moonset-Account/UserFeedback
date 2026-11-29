"""容量预估模块的输入数据模型。

所有模型均为不可变 dataclass，便于在测试与引擎之间安全传递。层以
``digest``（内容摘要）唯一标识，因此同一摘要天然可被多份镜像、多个容器以及
不同挂载点上的副本共享。

尺寸约定（统一为整数单位，例如字节）：

* ``Layer.size``：展开后驻留尺寸；
* ``Layer.archive_size``：下载产物（压缩包）尺寸，下载阶段只占用这部分
  *临时*空间，展开时还需要额外的 ``size`` 空间。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

__all__ = [
    "Layer",
    "Image",
    "MountPoint",
    "Node",
    "LayerCopy",
    "ContainerRef",
    "Container",
    "Event",
    "PrefetchImage",
    "StartContainer",
    "SwitchContainer",
    "StopContainer",
    "CleanupLayer",
]


@dataclass(frozen=True)
class Layer:
    """按内容摘要标识的镜像层。

    :param digest: 内容摘要，全局唯一标识一个层。
    :param size: 展开后的驻留尺寸。
    :param archive_size: 下载产物尺寸；默认取 ``size``。
    """

    digest: str
    size: int
    archive_size: Optional[int] = None

    def __post_init__(self) -> None:
        if not isinstance(self.digest, str) or not self.digest:
            raise ValueError("Layer.digest 必须是非空字符串")
        if self.size <= 0:
            raise ValueError(f"层 {self.digest!r} 的 size 必须为正数")
        if self.archive_size is not None and self.archive_size <= 0:
            raise ValueError(f"层 {self.digest!r} 的 archive_size 必须为正数")

    @property
    def download_size(self) -> int:
        """下载产物（临时空间）尺寸。"""
        return self.archive_size if self.archive_size is not None else self.size


@dataclass(frozen=True)
class Image:
    """由一组层摘要构成的镜像。"""

    name: str
    layers: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("Image.name 不能为空")
        if not self.layers:
            raise ValueError(f"镜像 {self.name!r} 至少需要一个层")
        if len(set(self.layers)) != len(self.layers):
            raise ValueError(f"镜像 {self.name!r} 中存在重复层摘要")


@dataclass(frozen=True)
class MountPoint:
    """节点上的一个挂载点（独立容量域）。

    :param name: 挂载点名，节点内唯一。
    :param capacity: 容量上限；``None`` 表示该挂载点不限容。
    """

    name: str
    capacity: Optional[int] = None

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("MountPoint.name 不能为空")
        if self.capacity is not None and self.capacity <= 0:
            raise ValueError("挂载点容量必须为正数或 None")


@dataclass(frozen=True)
class Node:
    """一台机器节点，包含若干挂载点及可选的节点级总容量。"""

    name: str
    mounts: tuple[MountPoint, ...]
    capacity: Optional[int] = None

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("Node.name 不能为空")
        if not self.mounts:
            raise ValueError(f"节点 {self.name!r} 至少需要一个挂载点")
        names = [m.name for m in self.mounts]
        if len(set(names)) != len(names):
            raise ValueError(f"节点 {self.name!r} 的挂载点名重复: {names}")
        if self.capacity is not None and self.capacity <= 0:
            raise ValueError("节点容量必须为正数或 None")


@dataclass(frozen=True)
class LayerCopy:
    """某层在某节点某挂载点上的已知实际副本（初始状态）。"""

    digest: str
    node: str
    mount: str
    size: int

    def __post_init__(self) -> None:
        if self.size <= 0:
            raise ValueError("LayerCopy.size 必须为正数")


@dataclass(frozen=True)
class ContainerRef:
    """容器对层的当前引用（初始状态）。"""

    container: str
    digest: str
    node: str
    mount: str


@dataclass(frozen=True)
class Container:
    """容器初始状态：位于某节点的某挂载点上，引用某镜像。"""

    name: str
    node: str
    mount: str
    image: str


# ---------------------------------------------------------------------------
# 事件
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Event:
    """事件基类。``time`` 为整数时间点（离散时间轴）。"""

    time: int

    def __post_init__(self) -> None:
        if self.time < 0:
            raise ValueError("事件时间不能为负数")


@dataclass(frozen=True)
class PrefetchImage(Event):
    """预取一个镜像的全部层到指定节点/挂载点。

    每个层的生命周期：

    1. ``download_start``：开始下载，挂载点占用临时 ``archive_size``；
    2. ``download_end``：下载完成，临时空间释放；
    3. ``extract_end``：展开完成，驻留 ``size``，副本标记为预取来源。

    同一层在同一挂载点已有驻留副本时自动跳过（内容寻址去重）。
    """

    node: str
    mount: str
    image: str
    download_start: int
    download_end: int
    extract_end: int
    job: str = "prefetch"

    def __post_init__(self) -> None:
        super().__post_init__()
        if not (self.download_start <= self.download_end <= self.extract_end):
            raise ValueError(
                "预取时间线必须满足 download_start <= download_end <= extract_end"
            )
        if self.download_start < self.time:
            raise ValueError("download_start 不能早于事件时间")


@dataclass(frozen=True)
class StartContainer(Event):
    """在某节点/挂载点上启动一个引用指定镜像的新容器。"""

    container: str
    node: str
    mount: str
    image: str
    job: str = "start"


@dataclass(frozen=True)
class SwitchContainer(Event):
    """容器滚动切换到新镜像。

    旧层引用在同一时间点原子转移到新镜像；旧层若仍被本机别的作业（容器或
    预取）引用则保留，否则成为无调用者的驻留副本，等待显式清理。
    """

    container: str
    node: str
    mount: str
    image: str
    job: str = "switch"


@dataclass(frozen=True)
class StopContainer(Event):
    """停止容器：释放其全部层引用，但不删除任何副本。"""

    container: str
    node: str
    job: str = "stop"


@dataclass(frozen=True)
class CleanupLayer(Event):
    """清理事件：删除指定挂载点上零容器引用的层副本。

    正在下载/展开中的层不受影响；若层仍被容器引用则跳过并保留记录原因。
    """

    node: str
    mount: str
    digests: tuple[str, ...] = field(default_factory=tuple)
    job: str = "cleanup"

    def __post_init__(self) -> None:
        super().__post_init__()
        if not self.digests:
            raise ValueError("CleanupLayer 至少要指定一个层摘要")
