"""反向核算引擎。

职责：
1. 校验输入（桶边界、映射快照、记录、撤回引用、层聚合、目标区间）；
2. 按记录到达时刻的映射快照做分组路由——撤回沿原事件路由，键重映射
   不改变既有输入所属；
3. 把每层折叠区间上的整数聚合展开为有限整数域线性等式（不同层覆盖
   同一底桶时共享同一套未知取值）；
4. 逐层与联立可解性判定，报告"各层单独可解却联立冲突"的记录；
5. 对各组在目标区间上的净值做最小/最大优化，并重建达到两端的轨迹。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .model import (
    Bucket,
    ConflictReport,
    GroupResult,
    LayerDiagnostic,
    LayerSpec,
    MappingSnapshot,
    Record,
    ReplaySolution,
    Trajectory,
    TrajectoryEvent,
)
from .solver import LinearSystem

MAX_UNKNOWNS = 12


class ReverseAccountingError(ValueError):
    """反向核算输入不合法。"""


@dataclass
class _Routed:
    """记录路由后的内部表示。"""

    record: Record
    seq: int
    group: str
    bucket_index: int
    unknown_index: Optional[int]  # 该事件取值绑定的未知变量下标
    sign: int  # 插入 +1，撤回 -1
    known_value: Optional[int]  # 已知事件的定值


def _as_buckets(buckets) -> list[Bucket]:
    result: list[Bucket] = []
    for b in buckets:
        if isinstance(b, Bucket):
            result.append(b)
        else:
            start, end = b
            result.append(Bucket(int(start), int(end)))
    if not result:
        raise ReverseAccountingError("至少需要一个时间桶")
    for i, b in enumerate(result):
        if b.start >= b.end:
            raise ReverseAccountingError(f"桶 {b} 不是非空左闭右开区间")
        if i > 0 and b.start != result[i - 1].end:
            raise ReverseAccountingError(
                "桶必须首尾相接连续平铺："
                f"{result[i - 1]} 与 {b} 之间存在间隙或重叠"
            )
    return result


def _validate_records(records: list[Record]) -> None:
    seen: set[str] = set()
    for r in records:
        if not r.record_id:
            raise ReverseAccountingError("记录缺少 record_id")
        if r.record_id in seen:
            raise ReverseAccountingError(f"记录 id 重复：{r.record_id}")
        seen.add(r.record_id)
        if r.is_retraction:
            if r.value is not None or r.domain is not None:
                raise ReverseAccountingError(
                    f"撤回记录 {r.record_id} 不得自带取值/值域，"
                    "其取值沿被撤回记录"
                )
            continue
        if r.value is not None and r.domain is not None:
            raise ReverseAccountingError(
                f"记录 {r.record_id} 不能同时指定定值与值域"
            )
        if r.value is None and r.domain is None:
            raise ReverseAccountingError(
                f"记录 {r.record_id} 必须指定定值 value 或值域 domain"
            )
        if r.domain is not None:
            lo, hi = r.domain
            if not isinstance(lo, int) or not isinstance(hi, int) or lo > hi:
                raise ReverseAccountingError(
                    f"记录 {r.record_id} 的值域 {r.domain} 不是有限整数区间"
                )

    by_id = {r.record_id: r for r in records}
    index_of = {r.record_id: i for i, r in enumerate(records)}
    for r in records:
        if r.is_retraction:
            target = by_id.get(r.retracts)
            if target is None:
                raise ReverseAccountingError(
                    f"撤回 {r.record_id} 引用了不存在的记录 {r.retracts}"
                )
            if target.is_retraction:
                raise ReverseAccountingError(
                    f"撤回 {r.record_id} 不能引用另一条撤回 {target.record_id}"
                )
            if index_of[r.record_id] <= index_of[target.record_id]:
                raise ReverseAccountingError(
                    f"撤回 {r.record_id} 必须晚于被撤回记录 {target.record_id}"
                )
            if r.timestamp < target.timestamp:
                raise ReverseAccountingError(
                    f"撤回 {r.record_id} 的时间戳早于被撤回记录 "
                    f"{target.record_id}"
                )


def _route(
    records: list[Record],
    buckets: list[Bucket],
    snapshots: list[MappingSnapshot],
) -> list[_Routed]:
    if not snapshots:
        raise ReverseAccountingError("至少需要一个分组映射快照")
    snaps = sorted(snapshots, key=lambda s: s.effective_at)

    def group_at(timestamp: int, key: str) -> str:
        active = None
        for snap in snaps:
            if snap.effective_at <= timestamp:
                active = snap
            else:
                break
        if active is None:
            raise ReverseAccountingError(
                f"时间戳 {timestamp} 早于最早的映射快照 {snaps[0].effective_at}"
            )
        if key not in active.key_to_group:
            raise ReverseAccountingError(
                f"键 {key!r} 在 {timestamp} 生效的映射中没有分组"
            )
        return active.key_to_group[key]

    def bucket_index(timestamp: int) -> int:
        for i, b in enumerate(buckets):
            if b.contains(timestamp):
                return i
        raise ReverseAccountingError(
            f"时间戳 {timestamp} 不属于任何桶 {buckets[0].start}.."
            f"{buckets[-1].end}"
        )

    unknown_index: dict[str, int] = {}
    for r in records:
        if r.is_unknown:
            unknown_index[r.record_id] = len(unknown_index)
    if len(unknown_index) > MAX_UNKNOWNS:
        raise ReverseAccountingError(
            f"未知原始值数量 {len(unknown_index)} 超过上限 {MAX_UNKNOWNS}"
        )

    by_id = {r.record_id: r for r in records}
    routed: list[_Routed] = []
    # 记录插入时绑定的分组：撤回必须沿用，不受后续重映射影响。
    insert_group: dict[str, str] = {}
    for seq, r in enumerate(records):
        bidx = bucket_index(r.timestamp)
        if r.is_retraction:
            original = by_id[r.retracts]
            group = insert_group[original.record_id]
            uidx = unknown_index.get(original.record_id)
            known = None if original.is_unknown else original.value
            routed.append(
                _Routed(r, seq, group, bidx, uidx, -1, known)
            )
        else:
            group = group_at(r.timestamp, r.key)
            insert_group[r.record_id] = group
            uidx = unknown_index.get(r.record_id)
            known = None if r.is_unknown else r.value
            routed.append(
                _Routed(r, seq, group, bidx, uidx, +1, known)
            )
    return routed


def _check_interval_aligned(
    start: int, end: int, buckets: list[Bucket], what: str
) -> None:
    if start >= end:
        raise ReverseAccountingError(f"{what} 不是非空区间：[{start}, {end})")
    starts = {b.start for b in buckets}
    ends = {b.end for b in buckets}
    if start not in starts or end not in ends:
        raise ReverseAccountingError(
            f"{what} [{start}, {end}) 的端点必须与桶边界对齐"
        )


def _bucket_span(
    start: int, end: int, buckets: list[Bucket]
) -> range:
    lo = next(i for i, b in enumerate(buckets) if b.start == start)
    hi = next(i for i, b in enumerate(buckets) if b.end == end)
    return range(lo, hi + 1)  # 含端点桶；hi 为 end 所在桶的下标


def _build_equations(
    layer: LayerSpec,
    routed: list[_Routed],
    buckets: list[Bucket],
):
    """把一层聚合展开为 (coeff, rhs, tag) 列表。"""

    equations = []
    for (group, start, end), rhs in layer.aggregates.items():
        _check_interval_aligned(start, end, buckets, f"层 {layer.name} 的区间")
        span = set(_bucket_span(start, end, buckets))
        coeff: dict[int, int] = {}
        const = 0
        for ev in routed:
            if ev.group != group or ev.bucket_index not in span:
                continue
            if ev.unknown_index is not None:
                coeff[ev.unknown_index] = coeff.get(ev.unknown_index, 0) + ev.sign
            else:
                const += ev.sign * ev.known_value
        tag = (layer.name, group, start, end)
        equations.append((coeff, rhs - const, tag))
    return equations


def _layer_bucket_coverage(layer: LayerSpec, buckets: list[Bucket]) -> set[int]:
    covered: set[int] = set()
    for (_group, start, end) in layer.aggregates:
        covered.update(_bucket_span(start, end, buckets))
    return covered


def _event_value(ev: _Routed, assignment: dict[int, int]) -> int:
    if ev.unknown_index is not None:
        return ev.sign * assignment[ev.unknown_index]
    return ev.sign * ev.known_value


def reverse_replay(
    buckets,
    snapshots: list[MappingSnapshot],
    records: list[Record],
    layers: list[LayerSpec],
    target: tuple[int, int],
) -> ReplaySolution:
    """对连续批处理回放做反向核算。

    参数
    ----
    buckets:
        连续平铺、首尾相接的左闭右开时间桶（``Bucket`` 或 ``(start, end)``）。
    snapshots:
        带生效时间的分组映射快照；路由只看事件到达时刻生效的快照。
    records:
        底层记录，按到达顺序给出；支持定值插入、有限整数域未知插入
        （至多 12 个）与精确撤回。
    layers:
        每层的稀疏整数聚合，层内区间可把多个底桶折叠为不等长区间。
    target:
        目标净值区间 ``(start, end)``，端点须与桶边界对齐。

    返回
    ----
    ReplaySolution
    """

    bucket_list = _as_buckets(buckets)
    _validate_records(list(records))
    target_start, target_end = target
    _check_interval_aligned(
        target_start, target_end, bucket_list, "目标区间"
    )
    target_span = set(_bucket_span(target_start, target_end, bucket_list))

    layer_names = [layer.name for layer in layers]
    if len(set(layer_names)) != len(layer_names):
        raise ReverseAccountingError("层名称必须唯一")
    for layer in layers:
        if not layer.name:
            raise ReverseAccountingError("层名称不能为空字符串")

    routed = _route(list(records), bucket_list, list(snapshots))
    unknown_ids = tuple(
        r.record_id for r in records if r.is_unknown
    )
    domains = [r.domain for r in records if r.is_unknown]

    per_layer_eqs = {
        layer.name: _build_equations(layer, routed, bucket_list)
        for layer in layers
    }

    # ---- 逐层可解性 -------------------------------------------------- #
    diagnostics: list[LayerDiagnostic] = []
    layer_feasible: dict[str, bool] = {}
    for layer in layers:
        system = LinearSystem(list(domains))
        for coeff, rhs, tag in per_layer_eqs[layer.name]:
            system.add_equation(coeff, rhs, tag)
        ok, _witness, bad_tags = system.check_feasible()
        layer_feasible[layer.name] = ok
        diagnostics.append(
            LayerDiagnostic(
                layer=layer.name,
                feasible=ok,
                violated=[tag for tag in bad_tags if tag is not None],
            )
        )

    # ---- 联立系统 ---------------------------------------------------- #
    joint = LinearSystem(list(domains))
    for layer in layers:
        for coeff, rhs, tag in per_layer_eqs[layer.name]:
            joint.add_equation(coeff, rhs, tag)
    joint_ok, joint_witness, _bad = joint.check_feasible()

    conflict = ConflictReport()
    reason = ""
    if not joint_ok:
        if all(layer_feasible.values()):
            # 每层单独可解、联立冲突：定位共享底桶与共享记录。
            coverages = {
                layer.name: _layer_bucket_coverage(layer, bucket_list)
                for layer in layers
            }
            share_count: dict[int, int] = {}
            for cov in coverages.values():
                for idx in cov:
                    share_count[idx] = share_count.get(idx, 0) + 1
            shared_idx = sorted(i for i, c in share_count.items() if c >= 2)
            shared_buckets = tuple(
                (bucket_list[i].start, bucket_list[i].end) for i in shared_idx
            )
            shared_records = tuple(
                ev.record.record_id
                for ev in routed
                if ev.bucket_index in set(shared_idx)
            )
            conflicting = tuple(
                name
                for name, cov in coverages.items()
                if any(i in cov for i in shared_idx)
            )
            conflict = ConflictReport(
                present=True,
                reason=(
                    "各层聚合单独都存在可行赋值，但共享底桶上的未知取值"
                    "必须同时满足所有层，联立后无解"
                ),
                shared_record_ids=shared_records,
                shared_buckets=shared_buckets,
                conflicting_layers=conflicting,
            )
            reason = "多层聚合联立冲突（每层单独可解）"
        else:
            bad = [d.layer for d in diagnostics if not d.feasible]
            reason = f"以下层自身聚合即无解：{', '.join(bad)}"
        return ReplaySolution(
            feasible=False,
            unknown_ids=unknown_ids,
            groups={},
            layer_diagnostics=tuple(diagnostics),
            conflict=conflict,
            reason=reason,
        )

    # ---- 各组目标区间净值的最小/最大 --------------------------------- #
    all_groups = sorted({ev.group for ev in routed})
    results: dict[str, GroupResult] = {}
    for group in all_groups:
        events = [
            ev
            for ev in routed
            if ev.group == group and ev.bucket_index in target_span
        ]
        if not events:
            continue
        objective: dict[int, int] = {}
        const = 0
        for ev in events:
            if ev.unknown_index is not None:
                j = ev.unknown_index
                objective[j] = objective.get(j, 0) + ev.sign
            else:
                const += ev.sign * ev.known_value

        min_v, max_v, min_assign, max_assign = joint.optimize(
            objective, warm_start=joint_witness
        )

        def build_trajectory(assignment: dict[int, int], net: int) -> Trajectory:
            traj_events = []
            check_sum = 0
            for ev in sorted(events, key=lambda e: (e.record.timestamp, e.seq)):
                signed = _event_value(ev, assignment)
                check_sum += signed
                b = bucket_list[ev.bucket_index]
                traj_events.append(
                    TrajectoryEvent(
                        record_id=ev.record.record_id,
                        timestamp=ev.record.timestamp,
                        key=ev.record.key,
                        group=ev.group,
                        signed_value=signed,
                        kind="retraction" if ev.record.is_retraction else "insert",
                        bucket=(b.start, b.end),
                    )
                )
            if check_sum != net:
                raise ReverseAccountingError(
                    f"内部错误：组 {group} 轨迹净值 {check_sum} 与端点 {net} 不一致"
                )
            full = {
                unknown_ids[j]: assignment[j]
                for j in range(len(unknown_ids))
            }
            return Trajectory(assignment=full, events=tuple(traj_events), net=net)

        results[group] = GroupResult(
            group=group,
            feasible=True,
            min_net=const + min_v,
            max_net=const + max_v,
            min_trajectory=build_trajectory(min_assign, const + min_v),
            max_trajectory=build_trajectory(max_assign, const + max_v),
        )

    return ReplaySolution(
        feasible=True,
        unknown_ids=unknown_ids,
        groups=results,
        layer_diagnostics=tuple(diagnostics),
        conflict=ConflictReport(),
        witness={unknown_ids[j]: joint_witness[j] for j in range(len(unknown_ids))},
    )
