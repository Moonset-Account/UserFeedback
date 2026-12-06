"""差量执行算子：设备/站点读数累计、活跃设备数与站点告警的增量维护。

数据流语义：
1. 整数读数先按设备累计，再按站点累计；
2. 设备累计值达到设备门槛即计入所属站点的活跃设备数；
3. 站点累计值达到站点告警门槛即触发站点告警。

执行语义：
- 一批变更（增 / 删 / 更正 / 站点更名 / 设备迁站）在同一个逻辑时刻原子可见；
- 站点更名与设备迁站是带原值的新旧记录，撤回只作用于原站点，绝不扣到新站；
- 每个逻辑时刻只对外发出真正发生变化的告警与活跃数；
  批内先越过门槛再跌回，不产生短暂报警（按整批净变化判定）；
- 支持从任一已提交逻辑时刻取检查点并续跑；
- 同一批重复投递按内容核对：内容一致为幂等重放（不改变状态），
  批号相同但内容不同则拒绝且不改变状态。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple, Union

__all__ = [
    "AddReading",
    "DeleteReading",
    "CorrectReading",
    "RenameSite",
    "MoveDevice",
    "Change",
    "SiteAlarmChanged",
    "SiteActiveCountChanged",
    "BatchResult",
    "Checkpoint",
    "DeltaOperator",
    "content_hash",
]


# ---------------------------------------------------------------------------
# 变更记录（一批变更由若干条记录组成）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AddReading:
    """新增一条整数读数：device_id 在 site_id 累计 value。"""

    device_id: str
    site_id: str
    value: int


@dataclass(frozen=True)
class DeleteReading:
    """撤回一条已提交的读数：从 device_id / site_id 扣减 value（value >= 0）。"""

    device_id: str
    site_id: str
    value: int


@dataclass(frozen=True)
class CorrectReading:
    """更正一条读数：old_value -> new_value，差额同时作用于设备与站点。"""

    device_id: str
    site_id: str
    old_value: int
    new_value: int


@dataclass(frozen=True)
class RenameSite:
    """站点更名：带原值的新旧记录。

    撤回记录作用于 old_site，新增记录作用于 new_site；
    value 为更名时刻原站点的累计值（原值），用于一致性核对。
    """

    old_site: str
    new_site: str
    value: int


@dataclass(frozen=True)
class MoveDevice:
    """设备迁站：带原值的新旧记录。

    撤回记录（device_id, old_site, value）只扣原站点，
    新增记录（device_id, new_site, value）只加新站点；
    value 为设备迁站时刻的累计值（原值），用于一致性核对。
    """

    device_id: str
    old_site: str
    new_site: str
    value: int


Change = Union[AddReading, DeleteReading, CorrectReading, RenameSite, MoveDevice]


# ---------------------------------------------------------------------------
# 输出事件
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SiteAlarmChanged:
    """站点告警状态发生变化。"""

    site_id: str
    old: bool
    new: bool


@dataclass(frozen=True)
class SiteActiveCountChanged:
    """站点活跃设备数发生变化。"""

    site_id: str
    old: int
    new: int


Event = Union[SiteAlarmChanged, SiteActiveCountChanged]


@dataclass(frozen=True)
class BatchResult:
    """批次执行结果。

    status:
      - "applied"   批次已提交，logical_time 为新提交的逻辑时刻；
      - "duplicate" 同批号同内容，幂等重放，状态与逻辑时刻不变；
      - "rejected"  校验失败或批号冲突，状态与逻辑时刻不变，reason 给出原因。
    """

    status: str
    logical_time: int
    events: Tuple[Event, ...] = ()
    reason: Optional[str] = None


# ---------------------------------------------------------------------------
# 批次内容摘要（用于重复投递核对）
# ---------------------------------------------------------------------------


def _change_to_dict(change: Change) -> dict:
    if isinstance(change, AddReading):
        return {"type": "add", "device": change.device_id, "site": change.site_id, "value": change.value}
    if isinstance(change, DeleteReading):
        return {"type": "delete", "device": change.device_id, "site": change.site_id, "value": change.value}
    if isinstance(change, CorrectReading):
        return {
            "type": "correct",
            "device": change.device_id,
            "site": change.site_id,
            "old_value": change.old_value,
            "new_value": change.new_value,
        }
    if isinstance(change, RenameSite):
        return {"type": "rename_site", "old_site": change.old_site, "new_site": change.new_site, "value": change.value}
    if isinstance(change, MoveDevice):
        return {
            "type": "move_device",
            "device": change.device_id,
            "old_site": change.old_site,
            "new_site": change.new_site,
            "value": change.value,
        }
    raise TypeError(f"未知变更类型: {type(change)!r}")


def content_hash(changes: Iterable[Change]) -> str:
    """对一批变更内容计算确定性摘要（与批次对象的标识无关，只看内容）。"""

    payload = json.dumps(
        [_change_to_dict(c) for c in changes],
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# 检查点
# ---------------------------------------------------------------------------


class Checkpoint:
    """某一已提交逻辑时刻的完整状态快照。

    快照在取出时已与算子内部状态脱钩；restore 时再次拷贝，
    同一个 Checkpoint 可安全地用于多次续跑。请将其视为只读。
    """

    __slots__ = (
        "logical_time",
        "device_active_threshold",
        "site_alarm_threshold",
        "device_total",
        "device_site",
        "site_total",
        "site_devices",
        "batches",
    )

    def __init__(
        self,
        logical_time: int,
        device_active_threshold: int,
        site_alarm_threshold: int,
        device_total: Dict[str, int],
        device_site: Dict[str, str],
        site_total: Dict[str, int],
        site_devices: Dict[str, frozenset],
        batches: Dict[str, str],
    ) -> None:
        self.logical_time = logical_time
        self.device_active_threshold = device_active_threshold
        self.site_alarm_threshold = site_alarm_threshold
        self.device_total = device_total
        self.device_site = device_site
        self.site_total = site_total
        self.site_devices = site_devices
        self.batches = batches

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Checkpoint):
            return NotImplemented
        return (
            self.logical_time == other.logical_time
            and self.device_active_threshold == other.device_active_threshold
            and self.site_alarm_threshold == other.site_alarm_threshold
            and self.device_total == other.device_total
            and self.device_site == other.device_site
            and self.site_total == other.site_total
            and self.site_devices == other.site_devices
            and self.batches == other.batches
        )

    def __repr__(self) -> str:
        return (
            f"Checkpoint(logical_time={self.logical_time}, "
            f"devices={len(self.device_total)}, sites={len(self.site_total)}, "
            f"batches={len(self.batches)})"
        )


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------


class _BatchRejected(Exception):
    """批次校验失败（内部使用，整批回滚）。"""


def _active_count_of(site: str, device_total: Dict[str, int], site_devices: Dict[str, set], threshold: int) -> int:
    return sum(1 for d in site_devices.get(site, ()) if device_total.get(d, 0) >= threshold)


def _alarm_of(site: str, site_total: Dict[str, int], threshold: int) -> bool:
    return site_total.get(site, 0) >= threshold


def _require_int(value: object, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _BatchRejected(f"{what} 必须为整数，得到 {value!r}")
    return value


# ---------------------------------------------------------------------------
# 差量执行算子
# ---------------------------------------------------------------------------


class DeltaOperator:
    """支持增删与更正的差量执行算子。

    参数：
        device_active_threshold: 设备活跃门槛（正整数），设备累计值达到即计入站点活跃数；
        site_alarm_threshold:    站点告警门槛（正整数），站点累计值达到即触发告警。
    """

    def __init__(self, device_active_threshold: int, site_alarm_threshold: int) -> None:
        for name, v in (("device_active_threshold", device_active_threshold), ("site_alarm_threshold", site_alarm_threshold)):
            if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
                raise ValueError(f"{name} 必须为正整数，得到 {v!r}")
        self.device_active_threshold = device_active_threshold
        self.site_alarm_threshold = site_alarm_threshold
        self._device_total: Dict[str, int] = {}
        self._device_site: Dict[str, str] = {}
        self._site_total: Dict[str, int] = {}
        self._site_devices: Dict[str, set] = {}
        self._time = 0
        self._batches: Dict[str, str] = {}  # batch_id -> 内容摘要
        self._snapshots: Dict[int, Checkpoint] = {0: self._snapshot()}

    # ---------------- 只读视图 ----------------

    @property
    def logical_time(self) -> int:
        """当前已提交的逻辑时刻。"""

        return self._time

    def device_total(self, device_id: str) -> int:
        return self._device_total.get(device_id, 0)

    def device_site(self, device_id: str) -> Optional[str]:
        return self._device_site.get(device_id)

    def site_total(self, site_id: str) -> int:
        return self._site_total.get(site_id, 0)

    def active_count(self, site_id: str) -> int:
        return _active_count_of(site_id, self._device_total, self._site_devices, self.device_active_threshold)

    def site_alarm(self, site_id: str) -> bool:
        return _alarm_of(site_id, self._site_total, self.site_alarm_threshold)

    def known_batch(self, batch_id: str) -> Optional[str]:
        """已提交批号的内容摘要；未提交过返回 None。"""

        return self._batches.get(batch_id)

    # ---------------- 批次执行 ----------------

    def apply_batch(self, batch_id: str, changes: Iterable[Change]) -> BatchResult:
        """应用一批变更。整批原子生效，在同一个逻辑时刻对外可见。"""

        changes = tuple(changes)
        try:
            digest = content_hash(changes)
        except TypeError as exc:
            return BatchResult(status="rejected", logical_time=self._time, reason=str(exc))

        known = self._batches.get(batch_id)
        if known is not None:
            if known == digest:
                return BatchResult(status="duplicate", logical_time=self._time)
            return BatchResult(
                status="rejected",
                logical_time=self._time,
                reason=f"批号 {batch_id!r} 已按不同内容提交，拒绝",
            )

        # 在副本上试算，任何校验失败都不影响已提交状态（整批回滚）。
        device_total = dict(self._device_total)
        device_site = dict(self._device_site)
        site_total = dict(self._site_total)
        site_devices = {s: set(ds) for s, ds in self._site_devices.items()}
        before: Dict[str, Tuple[int, bool]] = {}

        def touch(site: str) -> None:
            if site not in before:
                before[site] = (
                    _active_count_of(site, device_total, site_devices, self.device_active_threshold),
                    _alarm_of(site, site_total, self.site_alarm_threshold),
                )

        try:
            for change in changes:
                self._apply_one(change, device_total, device_site, site_total, site_devices, touch)
        except _BatchRejected as exc:
            return BatchResult(status="rejected", logical_time=self._time, reason=str(exc))

        # 整批净变化：只发真正改变的告警与活跃数。
        events: List[Event] = []
        for site in sorted(before):
            old_active, old_alarm = before[site]
            new_active = _active_count_of(site, device_total, site_devices, self.device_active_threshold)
            new_alarm = _alarm_of(site, site_total, self.site_alarm_threshold)
            if old_active != new_active:
                events.append(SiteActiveCountChanged(site, old_active, new_active))
            if old_alarm != new_alarm:
                events.append(SiteAlarmChanged(site, old_alarm, new_alarm))

        self._device_total = device_total
        self._device_site = device_site
        self._site_total = site_total
        self._site_devices = site_devices
        self._time += 1
        self._batches[batch_id] = digest
        self._snapshots[self._time] = self._snapshot()
        return BatchResult(status="applied", logical_time=self._time, events=tuple(events))

    # ---------------- 单条变更应用（作用于试算副本） ----------------

    def _apply_one(
        self,
        change: Change,
        device_total: Dict[str, int],
        device_site: Dict[str, str],
        site_total: Dict[str, int],
        site_devices: Dict[str, set],
        touch,
    ) -> None:
        if isinstance(change, AddReading):
            self._apply_add(change, device_total, device_site, site_total, site_devices, touch)
        elif isinstance(change, DeleteReading):
            self._apply_delete(change, device_total, device_site, site_total, site_devices, touch)
        elif isinstance(change, CorrectReading):
            self._apply_correct(change, device_total, device_site, site_total, site_devices, touch)
        elif isinstance(change, RenameSite):
            self._apply_rename(change, device_total, device_site, site_total, site_devices, touch)
        elif isinstance(change, MoveDevice):
            self._apply_move(change, device_total, device_site, site_total, site_devices, touch)
        else:
            raise _BatchRejected(f"未知变更类型: {type(change)!r}")

    @staticmethod
    def _check_non_negative(device_total: Dict[str, int], site_total: Dict[str, int], device: str, site: str) -> None:
        if device_total[device] < 0:
            raise _BatchRejected(f"设备 {device!r} 累计值将变为负数 {device_total[device]}")
        if site_total[site] < 0:
            raise _BatchRejected(f"站点 {site!r} 累计值将变为负数 {site_total[site]}")

    def _apply_add(self, c: AddReading, device_total, device_site, site_total, site_devices, touch) -> None:
        value = _require_int(c.value, "AddReading.value")
        cur_site = device_site.get(c.device_id)
        if cur_site is not None and cur_site != c.site_id:
            raise _BatchRejected(
                f"设备 {c.device_id!r} 已位于站点 {cur_site!r}，须使用 MoveDevice 迁站"
            )
        touch(c.site_id)
        device_total[c.device_id] = device_total.get(c.device_id, 0) + value
        device_site[c.device_id] = c.site_id
        site_devices.setdefault(c.site_id, set()).add(c.device_id)
        site_total[c.site_id] = site_total.get(c.site_id, 0) + value
        self._check_non_negative(device_total, site_total, c.device_id, c.site_id)

    def _apply_delete(self, c: DeleteReading, device_total, device_site, site_total, site_devices, touch) -> None:
        value = _require_int(c.value, "DeleteReading.value")
        if value < 0:
            raise _BatchRejected(f"DeleteReading.value 必须非负，得到 {value}")
        cur_site = device_site.get(c.device_id)
        if cur_site is None:
            raise _BatchRejected(f"设备 {c.device_id!r} 不存在，无法撤回读数")
        if cur_site != c.site_id:
            raise _BatchRejected(f"设备 {c.device_id!r} 位于站点 {cur_site!r}，不在 {c.site_id!r}")
        touch(c.site_id)
        device_total[c.device_id] -= value
        site_total[c.site_id] -= value
        self._check_non_negative(device_total, site_total, c.device_id, c.site_id)

    def _apply_correct(self, c: CorrectReading, device_total, device_site, site_total, site_devices, touch) -> None:
        old_value = _require_int(c.old_value, "CorrectReading.old_value")
        new_value = _require_int(c.new_value, "CorrectReading.new_value")
        cur_site = device_site.get(c.device_id)
        if cur_site is None:
            raise _BatchRejected(f"设备 {c.device_id!r} 不存在，无法更正读数")
        if cur_site != c.site_id:
            raise _BatchRejected(f"设备 {c.device_id!r} 位于站点 {cur_site!r}，不在 {c.site_id!r}")
        touch(c.site_id)
        delta = new_value - old_value
        device_total[c.device_id] += delta
        site_total[c.site_id] += delta
        self._check_non_negative(device_total, site_total, c.device_id, c.site_id)

    def _apply_rename(self, c: RenameSite, device_total, device_site, site_total, site_devices, touch) -> None:
        value = _require_int(c.value, "RenameSite.value")
        if c.old_site == c.new_site:
            raise _BatchRejected(f"站点更名的新旧名称相同: {c.old_site!r}")
        if c.old_site not in site_total:
            raise _BatchRejected(f"原站点 {c.old_site!r} 不存在")
        if c.new_site in site_total:
            raise _BatchRejected(f"新站点 {c.new_site!r} 已存在，更名不允许合并站点")
        touch(c.old_site)
        touch(c.new_site)
        if site_total[c.old_site] != value:
            raise _BatchRejected(
                f"站点 {c.old_site!r} 原值不符：记录值 {value}，当前累计 {site_total[c.old_site]}"
            )
        # 撤回只作用于原站点，新增只作用于新站点。
        site_total[c.new_site] = site_total.pop(c.old_site)
        devices = site_devices.pop(c.old_site, set())
        site_devices[c.new_site] = devices
        for d in devices:
            device_site[d] = c.new_site

    def _apply_move(self, c: MoveDevice, device_total, device_site, site_total, site_devices, touch) -> None:
        value = _require_int(c.value, "MoveDevice.value")
        if c.old_site == c.new_site:
            raise _BatchRejected(f"设备迁站的新旧站点相同: {c.old_site!r}")
        cur_site = device_site.get(c.device_id)
        if cur_site is None:
            raise _BatchRejected(f"设备 {c.device_id!r} 不存在，无法迁站")
        if cur_site != c.old_site:
            raise _BatchRejected(f"设备 {c.device_id!r} 当前位于 {cur_site!r}，不在原站点 {c.old_site!r}")
        touch(c.old_site)
        touch(c.new_site)
        if device_total[c.device_id] != value:
            raise _BatchRejected(
                f"设备 {c.device_id!r} 原值不符：记录值 {value}，当前累计 {device_total[c.device_id]}"
            )
        # 撤回记录只扣原站点，新增记录只加新站点；设备累计值原样携带。
        site_devices[c.old_site].discard(c.device_id)
        site_devices.setdefault(c.new_site, set()).add(c.device_id)
        device_site[c.device_id] = c.new_site
        site_total[c.old_site] -= value
        site_total[c.new_site] = site_total.get(c.new_site, 0) + value
        if site_total[c.old_site] < 0:
            raise _BatchRejected(f"站点 {c.old_site!r} 累计值将变为负数 {site_total[c.old_site]}")

    # ---------------- 检查点与续跑 ----------------

    def _snapshot(self) -> Checkpoint:
        return Checkpoint(
            logical_time=self._time,
            device_active_threshold=self.device_active_threshold,
            site_alarm_threshold=self.site_alarm_threshold,
            device_total=dict(self._device_total),
            device_site=dict(self._device_site),
            site_total=dict(self._site_total),
            site_devices={s: frozenset(ds) for s, ds in self._site_devices.items()},
            batches=dict(self._batches),
        )

    def checkpoint(self) -> Checkpoint:
        """取当前已提交逻辑时刻的检查点。"""

        return self._snapshot()

    def checkpoint_at(self, logical_time: int) -> Checkpoint:
        """取任一已提交逻辑时刻的检查点（本算子实例保留全部已提交时刻的快照）。"""

        try:
            return self._snapshots[logical_time]
        except KeyError:
            raise KeyError(
                f"逻辑时刻 {logical_time} 无已提交检查点（可用范围 0..{self._time}）"
            ) from None

    @classmethod
    def restore(cls, checkpoint: Checkpoint) -> "DeltaOperator":
        """从检查点恢复算子并续跑；已提交批次的核对信息一并恢复。"""

        op = cls(checkpoint.device_active_threshold, checkpoint.site_alarm_threshold)
        op._device_total = dict(checkpoint.device_total)
        op._device_site = dict(checkpoint.device_site)
        op._site_total = dict(checkpoint.site_total)
        op._site_devices = {s: set(ds) for s, ds in checkpoint.site_devices.items()}
        op._time = checkpoint.logical_time
        op._batches = dict(checkpoint.batches)
        op._snapshots = {op._time: op._snapshot()}
        return op
