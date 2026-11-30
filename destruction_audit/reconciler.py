"""销毁证明核对核心逻辑。

核对思路
========
1. 以每个对象的现行（最高版本号）版本为核对单位，通过切片/组合映射把
   对象字节坐标映射到去重块的块内坐标。
2. 结合跨库复制完成时刻，为每个对象生成三类处置要求：
   - 原生库中现行版本自身的块实例（存在时刻 = 版本创建时刻）；
   - 已完成跨库复制在目的库落地的块实例（存在时刻 = 复制完成时刻），
     复制从历史版本读取时按该版本的切片映射独立成项；
   - 处理中复制（completed_at 为 None）将要落地的目的库副本（in_flight，
     尚无存在时刻）。后两类副本即使源端收到完整销毁回执，仍须持有自己的
     处置证明。
3. 物理抹除回执按块内坐标覆盖物理实例；断开引用回执按对象坐标覆盖引用，
   且不能替代物理抹除（只断开引用的区间计入 ONLY_DISCONNECT 缺口）。
   回执生效时间与实例存在时刻取 max：早于副本存在时刻的回执不可能作用于
   该副本，会产生告警并把证明时刻钳制到副本存在时刻。
4. 逐对象求所有副本来源上的覆盖：全覆盖给出可证明销毁的最早时刻，
   否则给出尚待处理的区间、原因与副本来源。
5. 整个计算只依赖回执的 effective_at 与实例存在时刻，与回执输入次序无关。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from .intervals import intersect, merge
from .model import (
    Block,
    Copy,
    DispositionType,
    GapReason,
    InFlightReplication,
    ObjectProofResult,
    ObjectVersion,
    PendingGap,
    ProofStatus,
    Provenance,
    Receipt,
    Replication,
    SliceEntry,
)


@dataclass(frozen=True)
class Requirement:
    """现行对象的一段对象字节，在某个物理块实例上提出的处置要求。"""

    object_id: str
    object_start: int
    object_end: int
    copy_id: str
    block_id: str
    block_start: int
    block_end: int
    present_at: Optional[int]
    origin: str  # "native" | "replication" | "in_flight"
    replication_id: Optional[str]
    source_copy_id: Optional[str]
    in_flight: bool = False


class DestructionProofReconciler:
    """根据谱系、复制、回执计算逐对象销毁证明结论。"""

    def __init__(
        self,
        copies: Sequence[Copy],
        blocks: Sequence[Block],
        versions: Sequence[ObjectVersion],
        replications: Sequence[Replication] = (),
        receipts: Sequence[Receipt] = (),
    ) -> None:
        self.copies = {c.copy_id: c for c in copies}
        if len(self.copies) != len(copies):
            raise ValueError("资料库 copy_id 重复")
        self.blocks = {b.block_id: b for b in blocks}
        if len(self.blocks) != len(blocks):
            raise ValueError("块 block_id 重复")

        self.versions: Dict[str, List[ObjectVersion]] = {}
        for version in versions:
            self._validate_version(version)
            self.versions.setdefault(version.object_id, []).append(version)
        for object_id, group in self.versions.items():
            numbers = [v.version_no for v in group]
            if len(set(numbers)) != len(numbers):
                raise ValueError(f"对象 {object_id} 存在重复版本号 {numbers}")
            group.sort(key=lambda v: v.version_no)

        self.replications = list(replications)
        self.replication_by_id: Dict[str, Replication] = {}
        for replication in self.replications:
            if replication.replication_id in self.replication_by_id:
                raise ValueError(f"replication_id 重复: {replication.replication_id}")
            self.replication_by_id[replication.replication_id] = replication
        for replication in self.replications:
            self._validate_replication(replication)

        self.receipts: Dict[str, Receipt] = {}
        for receipt in receipts:
            if receipt.receipt_id in self.receipts:
                raise ValueError(f"receipt_id 重复: {receipt.receipt_id}")
            self._validate_receipt(receipt)
            self.receipts[receipt.receipt_id] = receipt

        # 物理抹除回执索引：(copy_id, block_id) -> 回执列表
        self.erase_index: Dict[Tuple[str, str], List[Receipt]] = {}
        # 断开引用回执索引：object_id -> 回执列表
        self.disconnect_index: Dict[str, List[Receipt]] = {}
        for receipt in self.receipts.values():
            if receipt.disposition is DispositionType.PHYSICAL_ERASE:
                self.erase_index.setdefault(
                    (receipt.copy_id, receipt.block_id), []
                ).append(receipt)
            else:
                self.disconnect_index.setdefault(receipt.object_id, []).append(receipt)

    # ------------------------------------------------------------------
    # 输入校验
    # ------------------------------------------------------------------
    def _validate_version(self, version: ObjectVersion) -> None:
        if version.native_copy_id not in self.copies:
            raise ValueError(
                f"对象 {version.object_id} v{version.version_no} 的原生库 "
                f"{version.native_copy_id} 未登记"
            )
        for entry in version.slices:
            block = self.blocks.get(entry.block_id)
            if block is None:
                raise ValueError(
                    f"对象 {version.object_id} 引用了未登记的块 {entry.block_id}"
                )
            if entry.block_end > block.length:
                raise ValueError(
                    f"对象 {version.object_id} 的切片超出块 {entry.block_id} 长度"
                )

    def _find_version(self, object_id: str, version_no: int) -> ObjectVersion:
        group = self.versions.get(object_id)
        if not group:
            raise ValueError(f"未登记的对象 {object_id}")
        for version in group:
            if version.version_no == version_no:
                return version
        raise ValueError(f"对象 {object_id} 不存在版本 {version_no}")

    def _validate_replication(self, replication: Replication) -> None:
        if replication.source_copy_id not in self.copies:
            raise ValueError(
                f"复制 {replication.replication_id} 引用了未登记的源资料库 "
                f"{replication.source_copy_id}"
            )
        if replication.dest_copy_id not in self.copies:
            raise ValueError(
                f"复制 {replication.replication_id} 引用了未登记的目的资料库 "
                f"{replication.dest_copy_id}"
            )
        if replication.source_copy_id == replication.dest_copy_id:
            raise ValueError(
                f"复制 {replication.replication_id} 的源库与目的库不能相同"
            )
        source_version = self._find_version(
            replication.source_object_id, replication.source_version_no
        )
        for start, end in merge(replication.ranges):
            if end > source_version.size:
                raise ValueError(
                    f"复制 {replication.replication_id} 区间 ({start}, {end}) "
                    f"超出源版本大小 {source_version.size}"
                )

    def _validate_receipt(self, receipt: Receipt) -> None:
        if receipt.disposition is DispositionType.PHYSICAL_ERASE:
            if receipt.copy_id not in self.copies:
                raise ValueError(
                    f"回执 {receipt.receipt_id} 引用了未登记的资料库 {receipt.copy_id}"
                )
            block = self.blocks.get(receipt.block_id)
            if block is None:
                raise ValueError(
                    f"回执 {receipt.receipt_id} 引用了未登记的块 {receipt.block_id}"
                )
            if receipt.end > block.length:
                raise ValueError(
                    f"回执 {receipt.receipt_id} 范围超出块 {receipt.block_id} 长度"
                )
            return
        # DISCONNECT_REFERENCE
        if receipt.object_id not in self.versions:
            raise ValueError(
                f"回执 {receipt.receipt_id} 引用了未登记的对象 {receipt.object_id}"
            )
        head = self.head_version(receipt.object_id)
        if receipt.end > head.size:
            raise ValueError(
                f"回执 {receipt.receipt_id} 范围超出对象 {receipt.object_id} 大小"
            )

    # ------------------------------------------------------------------
    # 核对
    # ------------------------------------------------------------------
    def head_version(self, object_id: str) -> ObjectVersion:
        return max(self.versions[object_id], key=lambda v: v.version_no)

    def _requirements_for(self, version: ObjectVersion) -> List[Requirement]:
        """把现行对象字节展开到承载它的全部物理块实例，以及处理中复制。

        三类处置要求：
        1. 原生库中现行版本自身的块实例；
        2. 已完成跨库复制在目的库落地的块实例——即使复制读取的历史版本
           的块范围与现行版本不同，也按复制实际搬运的对象坐标独立成项，
           源端迟到回执不能替代；
        3. 处理中复制将要落地的目的库副本（in_flight），此刻尚无
           present_at，源端销毁回执同样不能替代。
        去重块被多个对象引用时，各对象独立看到承载自己字节的实例。
        """
        requirements: List[Requirement] = []
        requirements.extend(self._native_requirements(version))
        requirements.extend(self._replication_requirements(version))
        requirements.extend(self._in_flight_requirements(version))
        requirements.sort(
            key=lambda r: (
                r.object_start, r.copy_id, r.block_id, r.block_start
            )
        )
        return requirements

    def _native_requirements(self, version: ObjectVersion) -> List[Requirement]:
        result: List[Requirement] = []
        for entry in version.slices:
            result.append(
                Requirement(
                    object_id=version.object_id,
                    object_start=entry.object_start,
                    object_end=entry.object_end,
                    copy_id=version.native_copy_id,
                    block_id=entry.block_id,
                    block_start=entry.block_start,
                    block_end=entry.block_end,
                    present_at=version.created_at,
                    origin="native",
                    replication_id=None,
                    source_copy_id=None,
                )
            )
        return result

    def _replication_requirements(
        self, version: ObjectVersion
    ) -> List[Requirement]:
        result: List[Requirement] = []
        for replication in self.replications:
            if replication.completed_at is None:
                continue
            if replication.source_object_id != version.object_id:
                continue
            source_version = self._find_version(
                version.object_id, replication.source_version_no
            )
            copied_ranges = merge(replication.ranges)
            for entry in source_version.slices:
                for copied_range in copied_ranges:
                    overlap = intersect(
                        (entry.object_start, entry.object_end), copied_range
                    )
                    if overlap is None:
                        continue
                    offset = overlap[0] - entry.object_start
                    length = overlap[1] - overlap[0]
                    block_start = entry.block_start + offset
                    result.append(
                        Requirement(
                            object_id=version.object_id,
                            object_start=overlap[0],
                            object_end=overlap[1],
                            copy_id=replication.dest_copy_id,
                            block_id=entry.block_id,
                            block_start=block_start,
                            block_end=block_start + length,
                            present_at=replication.completed_at,
                            origin="replication",
                            replication_id=replication.replication_id,
                            source_copy_id=replication.source_copy_id,
                        )
                    )
        return result

    def _in_flight_requirements(
        self, version: ObjectVersion
    ) -> List[Requirement]:
        result: List[Requirement] = []
        for replication in self.replications:
            if replication.completed_at is not None:
                continue
            if replication.source_object_id != version.object_id:
                continue
            source_version = self._find_version(
                version.object_id, replication.source_version_no
            )
            copied_ranges = merge(replication.ranges)
            for entry in source_version.slices:
                for copied_range in copied_ranges:
                    overlap = intersect(
                        (entry.object_start, entry.object_end), copied_range
                    )
                    if overlap is None:
                        continue
                    offset = overlap[0] - entry.object_start
                    length = overlap[1] - overlap[0]
                    block_start = entry.block_start + offset
                    result.append(
                        Requirement(
                            object_id=version.object_id,
                            object_start=overlap[0],
                            object_end=overlap[1],
                            copy_id=replication.dest_copy_id,
                            block_id=entry.block_id,
                            block_start=block_start,
                            block_end=block_start + length,
                            present_at=None,
                            origin="in_flight",
                            replication_id=replication.replication_id,
                            source_copy_id=replication.source_copy_id,
                            in_flight=True,
                        )
                    )
        return result

    def _in_flight_for(self, version: ObjectVersion) -> List[InFlightReplication]:
        """处理中、且读取了该对象某版本字节的复制（结构化摘要）。"""
        result: List[InFlightReplication] = []
        for replication in self.replications:
            if replication.completed_at is not None:
                continue
            if replication.source_object_id != version.object_id:
                continue
            source_version = self._find_version(
                replication.source_object_id, replication.source_version_no
            )
            clipped = merge(
                hit
                for hit in (
                    intersect(rng, (0, source_version.size))
                    for rng in replication.ranges
                )
                if hit is not None
            )
            if not clipped:
                continue
            result.append(
                InFlightReplication(
                    replication_id=replication.replication_id,
                    source_copy_id=replication.source_copy_id,
                    dest_copy_id=replication.dest_copy_id,
                    source_version_no=replication.source_version_no,
                    ranges=tuple(clipped),
                )
            )
        result.sort(key=lambda item: item.replication_id)
        return result

    def _erase_timed_coverage(
        self, requirement: Requirement
    ) -> Tuple[List[Tuple[int, int, int]], List[Receipt]]:
        """返回 (带证明时刻的物理抹除覆盖片[块坐标], 命中的回执)。

        处理中复制（present_at 为 None）目的端实例尚不存在，物理抹除
        回执无从附着，因此永远不产生覆盖。
        """
        receipts = self.erase_index.get(
            (requirement.copy_id, requirement.block_id), []
        )
        window = (requirement.block_start, requirement.block_end)
        timed: List[Tuple[int, int, int]] = []
        hit_receipts: List[Receipt] = []
        if requirement.in_flight:
            return timed, hit_receipts
        for receipt in receipts:
            hit = intersect(window, (receipt.start, receipt.end))
            if hit is None:
                continue
            hit_receipts.append(receipt)
            proven_time = max(receipt.effective_at, requirement.present_at)
            timed.append((hit[0], hit[1], proven_time))
        return timed, hit_receipts

    def reconcile_object(self, object_id: str) -> ObjectProofResult:
        if object_id not in self.versions:
            raise ValueError(f"未登记的对象 {object_id}")
        head = self.head_version(object_id)
        requirements = self._requirements_for(head)
        if not requirements:
            raise RuntimeError(f"对象 {object_id} 没有解析出任何物理副本要求")

        warnings: List[str] = []
        # 每个对象字节坐标上的全部处置要求（可能来自多个副本/来源）
        per_point: Dict[int, List[Requirement]] = {
            point: [] for point in range(head.size)
        }
        for requirement in requirements:
            for point in range(requirement.object_start, requirement.object_end):
                per_point[point].append(requirement)

        # 每个对象坐标必须在其“每一个”承载副本上都取得物理抹除证明，
        # 该坐标才可证明；证明时刻取各副本证明时刻的最晚值。
        point_times: Dict[int, int] = {}
        gap_records: List[Tuple[int, int, GapReason, Provenance]] = []

        for point in range(head.size):
            point_requirements = per_point[point]
            if not point_requirements:
                raise RuntimeError(
                    f"对象 {object_id} 内部错误：坐标 {point} 无任何处置要求"
                )
            point_proven_time: Optional[int] = None
            point_pending = False
            for requirement in point_requirements:
                timed, hit_receipts = self._erase_timed_coverage(requirement)
                for receipt in hit_receipts:
                    if (
                        requirement.present_at is not None
                        and receipt.effective_at < requirement.present_at
                    ):
                        warnings.append(
                            f"回执 {receipt.receipt_id} 生效时刻 "
                            f"{receipt.effective_at} 早于副本 "
                            f"{requirement.copy_id}/{requirement.block_id} "
                            f"存在时刻 {requirement.present_at}，"
                            "证明时刻以存在时刻为准"
                        )
                # 该要求在当前坐标（块内单点）上的物理抹除时刻
                block_point = (
                    requirement.block_start + (point - requirement.object_start)
                )
                erase_time: Optional[int] = None
                for b_start, b_end, proven_time in timed:
                    if b_start <= block_point < b_end:
                        erase_time = (
                            proven_time if erase_time is None
                            else max(erase_time, proven_time)
                        )

                provenance = Provenance(
                    copy_id=requirement.copy_id,
                    present_at=requirement.present_at,
                    origin=requirement.origin,
                    replication_id=requirement.replication_id,
                    source_copy_id=requirement.source_copy_id,
                )
                if erase_time is not None:
                    point_proven_time = (
                        erase_time if point_proven_time is None
                        else max(point_proven_time, erase_time)
                    )
                    continue

                # 该副本在此坐标缺少物理抹除：判断是否仅断开了引用
                point_pending = True
                disconnected = any(
                    receipt.start <= point < receipt.end
                    for receipt in self.disconnect_index.get(object_id, [])
                )
                reason = (
                    GapReason.ONLY_DISCONNECT if disconnected
                    else GapReason.NO_RECEIPT
                )
                gap_records.append((point, point + 1, reason, provenance))

            if not point_pending:
                if point_proven_time is None:
                    raise RuntimeError(
                        f"对象 {object_id} 内部错误：坐标 {point} 无证明时刻"
                    )
                point_times[point] = point_proven_time

        merged_gaps = self._merge_gaps(gap_records)
        in_flight = tuple(self._in_flight_for(head))

        if not merged_gaps:
            if len(point_times) != head.size:
                raise RuntimeError(
                    f"对象 {object_id} 内部错误：证明坐标未铺满 [0, {head.size})"
                )
            proven_at = max(point_times.values())
            return ObjectProofResult(
                object_id=object_id,
                head_version_no=head.version_no,
                status=ProofStatus.PROVEN,
                size=head.size,
                proven_at=proven_at,
                pending_gaps=(),
                in_flight=in_flight,
                warnings=tuple(dict.fromkeys(warnings)),
            )

        return ObjectProofResult(
            object_id=object_id,
            head_version_no=head.version_no,
            status=ProofStatus.PENDING,
            size=head.size,
            proven_at=None,
            pending_gaps=tuple(merged_gaps),
            in_flight=in_flight,
            warnings=tuple(dict.fromkeys(warnings)),
        )

    @staticmethod
    def _merge_gaps(
        gap_records: List[Tuple[int, int, GapReason, Provenance]]
    ) -> List[PendingGap]:
        """合并同 (reason, provenance) 的相邻缺口。"""
        gap_records.sort(
            key=lambda record: (
                record[0],
                record[3].copy_id,
                record[2].value,
            )
        )
        merged: List[PendingGap] = []
        for start, end, reason, provenance in gap_records:
            if (
                merged
                and merged[-1].end == start
                and merged[-1].reason is reason
                and merged[-1].provenance == provenance
            ):
                merged[-1] = PendingGap(
                    start=merged[-1].start,
                    end=end,
                    reason=reason,
                    provenance=provenance,
                )
            else:
                merged.append(
                    PendingGap(
                        start=start, end=end, reason=reason, provenance=provenance
                    )
                )
        return merged

    def reconcile_all(self) -> List[ObjectProofResult]:
        """对全部登记对象核对，按 object_id 排序；结论与回执输入次序无关。"""
        return [
            self.reconcile_object(object_id)
            for object_id in sorted(self.versions)
        ]


def reconcile(
    copies: Sequence[Copy],
    blocks: Sequence[Block],
    versions: Sequence[ObjectVersion],
    replications: Sequence[Replication] = (),
    receipts: Sequence[Receipt] = (),
) -> List[ObjectProofResult]:
    """便捷函数：一次性构建核对器并返回全部对象结论。"""
    return DestructionProofReconciler(
        copies=copies,
        blocks=blocks,
        versions=versions,
        replications=replications,
        receipts=receipts,
    ).reconcile_all()
