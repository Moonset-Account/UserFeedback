"""容量重放引擎。

引擎把预取/容器/清理事件展开为按时间排序的原语操作，逐步重放，并在每次
状态变化后对受影响挂载点与整个节点采样，从而得到：

* 每个挂载点、每个节点随时间的驻留用量（含下载临时空间）；
* 各挂载点、各节点的峰值；
* 每次越限（Breach）时仍在占用空间的层及调用者（Occupant）；
* 清理动作的实际结果（CleanupRecord）。

语义要点（对应题面）：

* 层按内容摘要去重，同一层可被多份镜像、多个容器共享；
* 副本按（节点, 挂载点, 摘要）区分，跨挂载点各自占用空间；
* 下载只占临时空间（archive_size），下载完成即释放；展开需要额外 size；
* 容器切换到新版后，旧层在被本机别的作业引用时保留，否则成为无主驻留副本；
* 清理只删除没有容器引用的副本，且不影响正在下载/展开中的层。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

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

__all__ = [
    "Occupant",
    "Sample",
    "Breach",
    "CleanupRecord",
    "CapacityReport",
    "CapacityPlanner",
]


# ---------------------------------------------------------------------------
# 报告结构
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Occupant:
    """某时刻仍在占用空间的单个层副本及其调用者。"""

    digest: str
    node: str
    mount: str
    resident_size: int
    """展开驻留尺寸；正在下载尚未展开时为 0。"""
    temp_size: int
    """下载临时空间尺寸；无下载时为 0。"""
    prefetch: bool
    """该驻留副本是否由预取产生（尚未被容器接管时仍计入占用）。"""
    containers: tuple[str, ...]
    """引用该副本的容器名（按名称排序）。"""
    jobs: tuple[str, ...]
    """调用者作业标签：容器作业与预取作业的并集，按名称排序。"""

    @property
    def total_size(self) -> int:
        return self.resident_size + self.temp_size


@dataclass(frozen=True)
class Sample:
    """一个时间点上某挂载点或某节点聚合的用量采样。"""

    time: int
    scope: str
    """``mount:<节点>/<挂载点>`` 或 ``node:<节点>``。"""
    resident: int
    """展开副本的驻留总量。"""
    temp: int
    """下载临时空间总量。"""
    capacity: Optional[int]

    @property
    def used(self) -> int:
        return self.resident + self.temp

    @property
    def exceeded(self) -> bool:
        return self.capacity is not None and self.used > self.capacity


@dataclass(frozen=True)
class Breach:
    """一次越限记录：在某时间点某容量域被突破时的占用全景。"""

    time: int
    scope: str
    node: str
    mount: Optional[str]
    used: int
    capacity: Optional[int]
    occupants: tuple[Occupant, ...]
    """该时间点该节点上全部占用者（挂载点级越限时仍给全节点视图，便于定位）。"""

    @property
    def overage(self) -> int:
        if self.capacity is None:
            return 0
        return self.used - self.capacity


@dataclass(frozen=True)
class CleanupRecord:
    """一次清理事件对单个层副本的处理结果。"""

    time: int
    node: str
    mount: str
    digest: str
    removed: bool
    reason: str
    freed: int


@dataclass(frozen=True)
class CapacityReport:
    """完整重放报告。"""

    samples: tuple[Sample, ...]
    breaches: tuple[Breach, ...]
    cleanup_records: tuple[CleanupRecord, ...]
    nodes: tuple[str, ...]

    # -- 时序查询 --------------------------------------------------------

    def timeline(self, node: str, mount: Optional[str] = None) -> tuple[Sample, ...]:
        """返回某节点（或其某挂载点）随时间的采样序列。"""
        prefix = f"mount:{node}/{mount}" if mount is not None else f"node:{node}"
        return tuple(s for s in self.samples if s.scope == prefix)

    # -- 峰值 ------------------------------------------------------------

    def peak(self, node: str, mount: Optional[str] = None) -> Optional[Sample]:
        """返回用量峰值采样（用量相同时取较晚的采样）。"""
        best: Optional[Sample] = None
        for sample in self.timeline(node, mount):
            if best is None or (sample.used, sample.time) >= (best.used, best.time):
                best = sample
        return best

    def resident_peak(self, node: str, mount: Optional[str] = None) -> Optional[Sample]:
        """返回驻留（不含下载临时空间）峰值采样。"""
        best: Optional[Sample] = None
        for sample in self.timeline(node, mount):
            if best is None or (sample.resident, sample.time) >= (
                best.resident,
                best.time,
            ):
                best = sample
        return best

    # -- 越限与占用者 -----------------------------------------------------

    def breaches_for(self, node: str, mount: Optional[str] = None) -> tuple[Breach, ...]:
        """筛选某节点/挂载点的越限记录。"""
        if mount is None:
            return tuple(b for b in self.breaches if b.node == node and b.mount is None)
        return tuple(b for b in self.breaches if b.node == node and b.mount == mount)

    def first_breach(self, node: str, mount: Optional[str] = None) -> Optional[Breach]:
        records = self.breaches_for(node, mount)
        return records[0] if records else None

    def occupants_at(
        self, time: int, node: str, mount: Optional[str] = None
    ) -> tuple[Occupant, ...]:
        """返回某越限时间点记录在案的占用者快照（层及调用者）。

        非越限时间点不会生成占用者快照；需要当前占用全景时请使用引擎的
        :meth:`CapacityPlanner.snapshot_occupants`。
        """
        result: list[Occupant] = []
        for breach in self.breaches:
            if breach.time == time and breach.node == node:
                for occ in breach.occupants:
                    if mount is None or occ.mount == mount:
                        if occ not in result:
                            result.append(occ)
        return tuple(result)


# ---------------------------------------------------------------------------
# 引擎内部可变状态
# ---------------------------------------------------------------------------


@dataclass
class _Copy:
    digest: str
    mount: str
    size: int
    download_size: int
    containers: set[str] = field(default_factory=set)
    prefetch_jobs: set[str] = field(default_factory=set)
    downloading: bool = False
    temp_held: bool = False
    resident: bool = False

    @property
    def jobs(self) -> set[str]:
        return set(self.prefetch_jobs) | {f"container:{c}" for c in self.containers}


@dataclass
class _Mount:
    spec: MountPoint
    copies: dict[str, _Copy] = field(default_factory=dict)

    def resident_bytes(self) -> int:
        return sum(c.size for c in self.copies.values() if c.resident)

    def temp_bytes(self) -> int:
        return sum(
            c.download_size for c in self.copies.values() if c.temp_held
        )

    def used_bytes(self) -> int:
        return self.resident_bytes() + self.temp_bytes()


@dataclass
class _Container:
    name: str
    node: str
    mount: str
    image: str
    job: str


# 原语操作的阶段排序（同一时间点按此顺序应用）
_RANK_CLEANUP = 0
_RANK_STOP = 1
_RANK_START = 2
_RANK_SWITCH = 3
_RANK_PF_DOWNLOAD_START = 4
_RANK_PF_DOWNLOAD_END = 5
_RANK_PF_EXTRACT = 6


class CapacityPlanner:
    """容量预估引擎。

    :param layers: 全量层定义（按摘要索引）。
    :param images: 全量镜像定义。
    :param nodes: 节点及其挂载点/容量。
    :param initial_copies: 初始已知实际副本（跨挂载点）。
    :param initial_containers: 初始容器引用。
    """

    def __init__(
        self,
        layers: list[Layer],
        images: list[Image],
        nodes: list[Node],
        initial_copies: Optional[list[LayerCopy]] = None,
        initial_containers: Optional[list[Container]] = None,
        initial_refs: Optional[list[ContainerRef]] = None,
    ) -> None:
        self.layers: dict[str, Layer] = {}
        for layer in layers:
            if layer.digest in self.layers:
                raise ValueError(f"重复的层摘要: {layer.digest}")
            self.layers[layer.digest] = layer

        self.images: dict[str, Image] = {}
        for image in images:
            if image.name in self.images:
                raise ValueError(f"重复的镜像名: {image.name}")
            for digest in image.layers:
                if digest not in self.layers:
                    raise ValueError(
                        f"镜像 {image.name!r} 引用了未定义的层 {digest!r}"
                    )
            self.images[image.name] = image

        self.node_specs: dict[str, Node] = {}
        self.mount_specs: dict[tuple[str, str], MountPoint] = {}
        for node in nodes:
            if node.name in self.node_specs:
                raise ValueError(f"重复的节点名: {node.name}")
            self.node_specs[node.name] = node
            for mount in node.mounts:
                self.mount_specs[(node.name, mount.name)] = mount

        self._mounts: dict[tuple[str, str], _Mount] = {
            key: _Mount(spec=spec) for key, spec in self.mount_specs.items()
        }

        self.containers: dict[str, _Container] = {}
        self.samples: list[Sample] = []
        self.breaches: list[Breach] = []
        self.cleanup_records: list[CleanupRecord] = []

        for copy in initial_copies or []:
            self._load_initial_copy(copy)
        for container in initial_containers or []:
            self._load_initial_container(container)
        for ref in initial_refs or []:
            self._load_initial_ref(ref)

    # ------------------------------------------------------------------
    # 初始化
    # ------------------------------------------------------------------

    def _require_mount(self, node: str, mount: str) -> _Mount:
        key = (node, mount)
        if key not in self._mounts:
            raise ValueError(f"未知挂载点: {node}/{mount}")
        return self._mounts[key]

    def _require_layer(self, digest: str) -> Layer:
        if digest not in self.layers:
            raise ValueError(f"未知层摘要: {digest}")
        return self.layers[digest]

    def _load_initial_copy(self, copy: LayerCopy) -> None:
        mount = self._require_mount(copy.node, copy.mount)
        self._require_layer(copy.digest)
        if copy.digest in mount.copies:
            raise ValueError(
                f"初始副本重复: {copy.node}/{copy.mount} 上的 {copy.digest}"
            )
        layer = self.layers[copy.digest]
        mount.copies[copy.digest] = _Copy(
            digest=copy.digest,
            mount=copy.mount,
            size=copy.size if copy.size is not None else layer.size,
            download_size=layer.download_size,
            resident=True,
        )

    def _load_initial_container(self, container: Container) -> None:
        if container.name in self.containers:
            raise ValueError(f"重复的容器名: {container.name}")
        if container.node not in self.node_specs:
            raise ValueError(f"未知节点: {container.node}")
        self._require_mount(container.node, container.mount)
        if container.image not in self.images:
            raise ValueError(f"未知镜像: {container.image}")
        self.containers[container.name] = _Container(
            name=container.name,
            node=container.node,
            mount=container.mount,
            image=container.image,
            job=f"container:{container.name}",
        )
        for digest in self.images[container.image].layers:
            state = self._require_mount(container.node, container.mount).copies.get(
                digest
            )
            if state is None:
                raise ValueError(
                    f"容器 {container.name!r} 引用的层 {digest} 在 "
                    f"{container.node}/{container.mount} 上没有副本"
                )
            state.containers.add(container.name)

    def _load_initial_ref(self, ref: ContainerRef) -> None:
        if ref.container not in self.containers:
            raise ValueError(
                f"ContainerRef 引用了未声明的容器: {ref.container!r}"
            )
        state = self._require_mount(ref.node, ref.mount).copies.get(ref.digest)
        if state is None:
            raise ValueError(
                f"容器引用 {ref.container!r} -> {ref.digest} 在 "
                f"{ref.node}/{ref.mount} 上没有副本"
            )
        state.containers.add(ref.container)

    # ------------------------------------------------------------------
    # 重放入口
    # ------------------------------------------------------------------

    def run(self, events: list[Event]) -> CapacityReport:
        """按时间顺序重放事件并返回本次重放的完整报告。

        引擎的副本/容器状态在多次 ``run`` 之间保持累积（模拟同一台机器上
        连续到达的事件流）；报告输出（采样、越限、清理记录）每次重放独立生成。
        """
        self.samples: list[Sample] = []
        self.breaches: list[Breach] = []
        self.cleanup_records: list[CleanupRecord] = []
        ops = self._expand(events)
        ops.sort(key=lambda item: item[0])
        # 初始状态采样与越限检查
        for node_name in self.node_specs:
            self._sample_node(node_name, time=0)
        for _time, _rank, _seq, action in ops:
            action()
        return CapacityReport(
            samples=tuple(self.samples),
            breaches=tuple(self.breaches),
            cleanup_records=tuple(self.cleanup_records),
            nodes=tuple(self.node_specs),
        )

    def _expand(self, events: list[Event]) -> list:
        ops: list[tuple[int, int, int, object]] = []
        seq = 0

        def add(time: int, rank: int, action: object) -> None:
            nonlocal seq
            ops.append((time, rank, seq, action))
            seq += 1

        for event in events:
            if isinstance(event, PrefetchImage):
                self._validate_prefetch(event)
                for digest in self.images[event.image].layers:
                    # 同组内保持下载开始 -> 下载结束 -> 展开的相对顺序
                    add(
                        event.download_start,
                        _RANK_PF_DOWNLOAD_START,
                        lambda e=event, d=digest: self._pf_download_start(e, d),
                    )
                    add(
                        event.download_end,
                        _RANK_PF_DOWNLOAD_END,
                        lambda e=event, d=digest: self._pf_download_end(e, d),
                    )
                    add(
                        event.extract_end,
                        _RANK_PF_EXTRACT,
                        lambda e=event, d=digest: self._pf_extract(e, d),
                    )
            elif isinstance(event, StartContainer):
                add(
                    event.time,
                    _RANK_START,
                    lambda e=event: self._start_container(e),
                )
            elif isinstance(event, SwitchContainer):
                add(
                    event.time,
                    _RANK_SWITCH,
                    lambda e=event: self._switch_container(e),
                )
            elif isinstance(event, StopContainer):
                add(event.time, _RANK_STOP, lambda e=event: self._stop_container(e))
            elif isinstance(event, CleanupLayer):
                add(event.time, _RANK_CLEANUP, lambda e=event: self._cleanup(e))
            else:
                raise ValueError(f"不支持的事件类型: {type(event).__name__}")
        return ops

    # ------------------------------------------------------------------
    # 预取
    # ------------------------------------------------------------------

    def _validate_prefetch(self, event: PrefetchImage) -> None:
        if event.node not in self.node_specs:
            raise ValueError(f"未知节点: {event.node}")
        self._require_mount(event.node, event.mount)
        if event.image not in self.images:
            raise ValueError(f"未知镜像: {event.image}")

    def _get_or_create_copy(self, mount: _Mount, digest: str) -> _Copy:
        state = mount.copies.get(digest)
        if state is None:
            layer = self.layers[digest]
            state = _Copy(
                digest=digest,
                mount=mount.spec.name,
                size=layer.size,
                download_size=layer.download_size,
            )
            mount.copies[digest] = state
        return state

    def _pf_download_start(self, event: PrefetchImage, digest: str) -> None:
        mount = self._require_mount(event.node, event.mount)
        state = self._get_or_create_copy(mount, digest)
        if state.resident:
            # 内容寻址去重：已有驻留副本，无需再次下载/展开
            return
        if state.downloading:
            return
        state.downloading = True
        state.temp_held = True
        state.prefetch_jobs.add(event.job)
        self._sample_node(event.node, event.download_start)

    def _pf_download_end(self, event: PrefetchImage, digest: str) -> None:
        mount = self._require_mount(event.node, event.mount)
        state = mount.copies.get(digest)
        if state is None or not state.downloading:
            return
        state.temp_held = False
        state.downloading = False
        self._sample_node(event.node, event.download_end)

    def _pf_extract(self, event: PrefetchImage, digest: str) -> None:
        mount = self._require_mount(event.node, event.mount)
        state = mount.copies.get(digest)
        if state is None or state.resident:
            return
        if not state.prefetch_jobs:
            # 下载被去重跳过且无驻留：理论上不会发生，防御性返回
            return
        # 展开需要额外的驻留空间；下载临时空间此刻已释放
        state.resident = True
        self._sample_node(event.node, event.extract_end)

    # ------------------------------------------------------------------
    # 容器生命周期
    # ------------------------------------------------------------------

    def _start_container(self, event: StartContainer) -> None:
        if event.container in self.containers:
            raise ValueError(f"容器已存在，不能重复启动: {event.container}")
        if event.image not in self.images:
            raise ValueError(f"未知镜像: {event.image}")
        mount = self._require_mount(event.node, event.mount)
        for digest in self.images[event.image].layers:
            state = mount.copies.get(digest)
            if state is None or not state.resident:
                raise ValueError(
                    f"启动容器 {event.container!r} 时层 {digest} 在 "
                    f"{event.node}/{event.mount} 上没有驻留副本"
                )
        container = _Container(
            name=event.container,
            node=event.node,
            mount=event.mount,
            image=event.image,
            job=f"container:{event.container}",
        )
        self.containers[event.container] = container
        for digest in self.images[event.image].layers:
            mount.copies[digest].containers.add(event.container)
            # 容器接管后，该副本不再只归属于预取
        self._sample_node(event.node, event.time)

    def _switch_container(self, event: SwitchContainer) -> None:
        container = self.containers.get(event.container)
        if container is None:
            raise ValueError(f"切换失败，容器不存在: {event.container}")
        if event.node != container.node:
            raise ValueError(
                f"切换事件节点 {event.node!r} 与容器所在节点 {container.node!r} 不一致"
            )
        mount = self._require_mount(event.node, event.mount)
        if event.image not in self.images:
            raise ValueError(f"未知镜像: {event.image}")
        new_layers = set(self.images[event.image].layers)
        for digest in new_layers:
            state = mount.copies.get(digest)
            if state is None or not state.resident:
                raise ValueError(
                    f"切换容器 {event.container!r} 时层 {digest} 在 "
                    f"{event.node}/{event.mount} 上没有驻留副本"
                )
        old_image = self.images[container.image]
        # 原子转移引用：先移除旧镜像独有层的引用，再添加新镜像层引用
        for digest in old_image.layers:
            if digest not in new_layers:
                mount.copies[digest].containers.discard(event.container)
        for digest in new_layers:
            mount.copies[digest].containers.add(event.container)
        container.mount = event.mount
        container.image = event.image
        self._sample_node(event.node, event.time)

    def _stop_container(self, event: StopContainer) -> None:
        container = self.containers.get(event.container)
        if container is None:
            raise ValueError(f"停止失败，容器不存在: {event.container}")
        if event.node != container.node:
            raise ValueError(
                f"停止事件节点 {event.node!r} 与容器所在节点 {container.node!r} 不一致"
            )
        mount = self._require_mount(container.node, container.mount)
        for digest in self.images[container.image].layers:
            state = mount.copies.get(digest)
            if state is not None:
                state.containers.discard(event.container)
        del self.containers[event.container]
        self._sample_node(event.node, event.time)

    # ------------------------------------------------------------------
    # 清理
    # ------------------------------------------------------------------

    def _cleanup(self, event: CleanupLayer) -> None:
        mount = self._require_mount(event.node, event.mount)
        for digest in event.digests:
            self._require_layer(digest)
            state = mount.copies.get(digest)
            if state is None:
                self.cleanup_records.append(
                    CleanupRecord(event.time, event.node, event.mount, digest, False, "副本不存在", 0)
                )
                continue
            if state.downloading or state.temp_held:
                self.cleanup_records.append(
                    CleanupRecord(
                        event.time, event.node, event.mount, digest, False, "层正在下载/展开中", 0
                    )
                )
                continue
            if state.containers:
                self.cleanup_records.append(
                    CleanupRecord(
                        event.time,
                        event.node,
                        event.mount,
                        digest,
                        False,
                        f"仍被容器引用: {sorted(state.containers)}",
                        0,
                    )
                )
                continue
            freed = state.size if state.resident else 0
            del mount.copies[digest]
            self.cleanup_records.append(
                CleanupRecord(event.time, event.node, event.mount, digest, True, "已删除", freed)
            )
        self._sample_node(event.node, event.time)

    # ------------------------------------------------------------------
    # 采样、峰值与越限
    # ------------------------------------------------------------------

    def _node_used(self, node: str) -> tuple[int, int]:
        resident = 0
        temp = 0
        for mount in self.node_specs[node].mounts:
            state = self._mounts[(node, mount.name)]
            resident += state.resident_bytes()
            temp += state.temp_bytes()
        return resident, temp

    def _sample_node(self, node: str, time: int) -> None:
        node_spec = self.node_specs[node]
        for mount_spec in node_spec.mounts:
            state = self._mounts[(node, mount_spec.name)]
            sample = Sample(
                time=time,
                scope=f"mount:{node}/{mount_spec.name}",
                resident=state.resident_bytes(),
                temp=state.temp_bytes(),
                capacity=mount_spec.capacity,
            )
            self.samples.append(sample)
            if sample.exceeded:
                self._record_breach(
                    time=time,
                    node=node,
                    mount=mount_spec.name,
                    used=sample.used,
                    capacity=mount_spec.capacity,
                )
        resident, temp = self._node_used(node)
        node_sample = Sample(
            time=time,
            scope=f"node:{node}",
            resident=resident,
            temp=temp,
            capacity=node_spec.capacity,
        )
        self.samples.append(node_sample)
        if node_sample.exceeded:
            self._record_breach(
                time=time,
                node=node,
                mount=None,
                used=node_sample.used,
                capacity=node_spec.capacity,
            )

    def _record_breach(
        self, time: int, node: str, mount: Optional[str], used: int, capacity: Optional[int]
    ) -> None:
        occupants = self._occupants(node, mount)
        self.breaches.append(
            Breach(
                time=time,
                scope=f"mount:{node}/{mount}" if mount else f"node:{node}",
                node=node,
                mount=mount,
                used=used,
                capacity=capacity,
                occupants=tuple(occupants),
            )
        )

    def _occupants(self, node: str, mount_filter: Optional[str]) -> list[Occupant]:
        result: list[Occupant] = []
        mount_names = (
            [mount_filter]
            if mount_filter is not None
            else [m.name for m in self.node_specs[node].mounts]
        )
        for mount_name in mount_names:
            state = self._mounts[(node, mount_name)]
            for digest in sorted(state.copies):
                copy = state.copies[digest]
                if not copy.resident and not copy.temp_held:
                    continue
                result.append(
                    Occupant(
                        digest=digest,
                        node=node,
                        mount=mount_name,
                        resident_size=copy.size if copy.resident else 0,
                        temp_size=copy.download_size if copy.temp_held else 0,
                        prefetch=bool(copy.prefetch_jobs) and not copy.containers,
                        containers=tuple(sorted(copy.containers)),
                        jobs=tuple(sorted(copy.jobs)),
                    )
                )
        return result

    def snapshot_occupants(
        self, node: str, mount: Optional[str] = None
    ) -> tuple[Occupant, ...]:
        """重放结束后（或任意时刻由调用方暂停时）查看当前占用者。"""
        if node not in self.node_specs:
            raise ValueError(f"未知节点: {node}")
        if mount is not None and (node, mount) not in self._mounts:
            raise ValueError(f"未知挂载点: {node}/{mount}")
        return tuple(self._occupants(node, mount))
