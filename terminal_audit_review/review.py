"""离线复核核心逻辑。

判断原则（全部基于已验签证据的离线一致性比较）：

1. 同盘相邻尾签按 ``partition_seq`` 排序：
   - 计数器 +1（并通过摘要锚点校验）→ 连续；
   - 前一计数恰为 ``counter_max``、后一计数为 0（并通过锚点校验）
     → 正常回绕。正常回绕与设备重置允许出现在同一编号（0）附近，
     但二者由"是否跨盘/是否双签绑定"区分；
   - 其他倒退、跳号或摘要锚点断裂 → 确定计数缺失。
2. 跨盘边（尾签 → 替换盘首签）只有在首签与双人维护记录同时明确
   绑定重置前后两段身份时才判为"已核准换盘"；任一绑定条件不满足
   都判为"证据不足"。
3. 每条边只依据其自身两端证据定性：另一条分叉上的补签/核准不会
   修改本链判断。
4. 同一尾签的重复采集在内容一致时去重；内容冲突则登记 Finding。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from .models import (
    Chain,
    Finding,
    Gap,
    GapKind,
    HeadSignature,
    MaintenanceRecord,
    ReviewInput,
    ReviewResult,
    TailSignature,
    gap_label,
)

# 节点类型标识。
TAIL_NODE = "tail"
HEAD_NODE = "head"


@dataclass(frozen=True)
class _Node:
    node_id: str
    kind: str
    disk_id: str
    partition_seq: Optional[int]
    counter: int
    digest: str
    head: Optional[HeadSignature] = None
    tail: Optional[TailSignature] = None


def _tail_node_id(tail: TailSignature) -> str:
    # 同一物理尾签以 (盘, 分区序号, 计数器, 摘要) 唯一标识；
    # 重复采集得到相同内容时自然去重。
    return f"tail:{tail.disk_id}:{tail.partition_seq}:{tail.counter}:{tail.digest}"


def _head_node_id(head: HeadSignature) -> str:
    return (
        f"head:{head.new_disk_id}:{head.anchor_digest}:"
        f"{head.old_tail_digest}:{head.maintenance_event_id}"
    )


class OfflineReviewer:
    """对一批已验签证据执行离线复核。

    典型用法::

        result = OfflineReviewer(review_input).run()
    """

    def __init__(self, review_input: ReviewInput) -> None:
        self._input = review_input
        self._counter_max = review_input.counter_max
        self._findings: List[Finding] = []

        self._nodes: Dict[str, _Node] = {}
        self._tails_by_digest: Dict[str, _Node] = {}
        self._nodes_by_disk: Dict[str, List[_Node]] = {}
        self._maintenance_by_event: Dict[str, MaintenanceRecord] = {}

        self._adjacency: Dict[str, List[str]] = {}
        self._gaps_by_edge: Dict[Tuple[str, str], Gap] = {}

    # ------------------------------------------------------------------
    # 公开入口
    # ------------------------------------------------------------------
    def run(self) -> ReviewResult:
        self._index_maintenance()
        self._index_tails()
        self._index_heads()
        self._build_same_disk_edges()
        self._build_replacement_edges()
        chains = self._enumerate_chains()
        return ReviewResult(
            chains=tuple(chains),
            gaps=tuple(self._gaps_by_edge.values()),
            findings=tuple(self._findings),
            node_ids=tuple(sorted(self._nodes)),
        )

    # ------------------------------------------------------------------
    # 证据索引与基础校验
    # ------------------------------------------------------------------
    def _index_maintenance(self) -> None:
        for record in self._input.maintenance_records:
            existing = self._maintenance_by_event.get(record.event_id)
            if existing is not None:
                if existing != record:
                    self._findings.append(
                        Finding(
                            code="duplicate_maintenance_conflict",
                            message=(
                                f"维护记录编号 {record.event_id} 出现内容不一致的重复提交"
                            ),
                            related_id=record.event_id,
                        )
                    )
                continue
            self._maintenance_by_event[record.event_id] = record

    def _index_tails(self) -> None:
        seen_collections: Dict[str, str] = {}
        for tail in self._input.tails:
            self._check_counter_range(tail.counter, tail.digest)
            node_id = _tail_node_id(tail)

            # 重复采集登记：内容一致（node_id 相同）只记录采集号。
            for collection_id in tail.collection_ids:
                owner = seen_collections.get(collection_id)
                if owner is None:
                    seen_collections[collection_id] = node_id
                elif owner != node_id:
                    self._findings.append(
                        Finding(
                            code="duplicate_collection_conflict",
                            message=(
                                f"采集 {collection_id} 对应了内容不同的尾签，"
                                "重复采集内容冲突"
                            ),
                            related_id=collection_id,
                        )
                    )

            existing = self._nodes.get(node_id)
            if existing is not None:
                # 完全相同的尾签被重复采集：去重，仅留 Finding 痕迹。
                self._findings.append(
                    Finding(
                        code="duplicate_tail_collection",
                        message=(
                            f"尾签 {node_id} 被重复采集，内容一致，已去重"
                        ),
                        related_id=node_id,
                    )
                )
                continue

            node = _Node(
                node_id=node_id,
                kind=TAIL_NODE,
                disk_id=tail.disk_id,
                partition_seq=tail.partition_seq,
                counter=tail.counter,
                digest=tail.digest,
                tail=tail,
            )
            self._nodes[node_id] = node
            self._nodes_by_disk.setdefault(tail.disk_id, []).append(node)

            if tail.digest in self._tails_by_digest:
                self._findings.append(
                    Finding(
                        code="digest_collision",
                        message=(
                            f"摘要锚点 {tail.digest} 被多个不同尾签引用，"
                            "锚点唯一性被破坏"
                        ),
                        related_id=tail.digest,
                    )
                )
            else:
                self._tails_by_digest[tail.digest] = node

        self._detect_same_disk_seq_conflicts()

    def _detect_same_disk_seq_conflicts(self) -> None:
        for disk_id, nodes in self._nodes_by_disk.items():
            by_seq: Dict[int, List[_Node]] = {}
            for node in nodes:
                by_seq.setdefault(node.partition_seq, []).append(node)
            for seq, group in by_seq.items():
                if len(group) > 1:
                    self._findings.append(
                        Finding(
                            code="same_seq_conflict",
                            message=(
                                f"盘 {disk_id} 的分区序号 {seq} 存在多个不同尾签，"
                                "同盘顺序证据冲突"
                            ),
                            related_id=disk_id,
                        )
                    )

    def _index_heads(self) -> None:
        seen_collections: Dict[str, str] = {}
        heads_by_disk: Dict[str, List[HeadSignature]] = {}
        for head in self._input.heads:
            self._check_counter_range(head.counter, head.anchor_digest)
            for collection_id in head.collection_ids:
                owner = seen_collections.get(collection_id)
                if owner is None:
                    seen_collections[collection_id] = _head_node_id(head)
                elif owner != _head_node_id(head):
                    self._findings.append(
                        Finding(
                            code="duplicate_collection_conflict",
                            message=(
                                f"采集 {collection_id} 对应了内容不同的首签，"
                                "重复采集内容冲突"
                            ),
                            related_id=collection_id,
                        )
                    )

            node_id = _head_node_id(head)
            if node_id in self._nodes:
                self._findings.append(
                    Finding(
                        code="duplicate_head_collection",
                        message=f"首签 {node_id} 被重复采集，内容一致，已去重",
                        related_id=node_id,
                    )
                )
                continue

            node = _Node(
                node_id=node_id,
                kind=HEAD_NODE,
                disk_id=head.new_disk_id,
                partition_seq=None,
                counter=head.counter,
                digest=head.anchor_digest,
                head=head,
            )
            self._nodes[node_id] = node
            self._nodes_by_disk.setdefault(head.new_disk_id, []).append(node)
            heads_by_disk.setdefault(head.new_disk_id, []).append(head)

        for disk_id, heads in heads_by_disk.items():
            if len(heads) > 1:
                self._findings.append(
                    Finding(
                        code="multiple_heads_same_disk",
                        message=(
                            f"替换盘 {disk_id} 存在多个不同首签，重置起点不唯一"
                        ),
                        related_id=disk_id,
                    )
                )

    def _check_counter_range(self, counter: int, related_id: str) -> None:
        if counter > self._counter_max:
            self._findings.append(
                Finding(
                    code="counter_out_of_range",
                    message=(
                        f"计数器值 {counter} 超过声明的最大值 "
                        f"{self._counter_max}"
                    ),
                    related_id=related_id,
                )
            )

    # ------------------------------------------------------------------
    # 同盘边
    # ------------------------------------------------------------------
    def _build_same_disk_edges(self) -> None:
        for disk_id, nodes in self._nodes_by_disk.items():
            heads = sorted(
                (n for n in nodes if n.kind == HEAD_NODE),
                key=lambda n: n.node_id,
            )
            tails = sorted(
                (n for n in nodes if n.kind == TAIL_NODE),
                key=lambda n: (
                    n.partition_seq if n.partition_seq is not None else -1,
                    n.counter,
                    n.node_id,
                ),
            )

            # 首签是该盘重置后的起点：仅当首签唯一时，由它接到该盘
            # 第一条尾签。同一盘出现多个不同首签属于证据冲突（已在
            # 索引阶段登记 Finding），它们之间不得构造同盘边。
            ordered: List[_Node] = []
            if len(heads) == 1:
                ordered.append(heads[0])
            ordered.extend(tails)

            for predecessor, successor in zip(ordered, ordered[1:]):
                gap = self._classify_same_disk(predecessor, successor)
                self._store_edge(predecessor.node_id, successor.node_id, gap)

    def _classify_same_disk(
        self, predecessor: _Node, successor: _Node
    ) -> Gap:
        anchor_ok = self._anchor_chain_ok(predecessor, successor)
        prev_counter = predecessor.counter
        next_counter = successor.counter

        if not anchor_ok:
            return Gap(
                predecessor.node_id,
                successor.node_id,
                GapKind.DEFINITE_LOSS,
                (
                    "同盘摘要锚点断裂：后继分区的 prev_digest 未指向前驱摘要，"
                    "中间分区记录缺失"
                ),
            )

        if next_counter == prev_counter + 1:
            return Gap(
                predecessor.node_id,
                successor.node_id,
                GapKind.CONTINUOUS,
                "同盘计数器连续递增，摘要锚点匹配",
            )

        if prev_counter == self._counter_max and next_counter == 0:
            return Gap(
                predecessor.node_id,
                successor.node_id,
                GapKind.NORMAL_WRAP,
                (
                    f"计数器在最大值 {self._counter_max} 后回到 0，"
                    "属于同盘正常回绕，摘要锚点匹配"
                ),
            )

        if next_counter <= prev_counter:
            reason = (
                f"同盘计数器由 {prev_counter} 倒退至 {next_counter}，"
                "既非最大值处的正常回绕，也无换盘双签绑定，"
                "判定中间计数缺失"
            )
        else:
            reason = (
                f"同盘计数器由 {prev_counter} 跳号至 {next_counter}，"
                f"缺失 {next_counter - prev_counter - 1} 个计数，"
                "判定计数缺失"
            )
        return Gap(
            predecessor.node_id,
            successor.node_id,
            GapKind.DEFINITE_LOSS,
            reason,
        )

    def _anchor_chain_ok(self, predecessor: _Node, successor: _Node) -> bool:
        """同盘摘要链校验：后继的 prev_digest 必须指向前驱 digest。"""

        # 首签本身没有前驱分区；首签 -> 第一条尾签时要求尾签回指首签锚点。
        successor_tail = successor.tail
        if successor_tail is None:
            # 理论上同盘后继只会是尾签。
            return True
        if successor_tail.prev_digest is None:
            self._findings.append(
                Finding(
                    code="missing_prev_digest",
                    message=(
                        f"尾签 {successor.node_id} 缺少 prev_digest，"
                        "无法完成同盘摘要链校验"
                    ),
                    related_id=successor.node_id,
                )
            )
            return False
        return successor_tail.prev_digest == predecessor.digest

    # ------------------------------------------------------------------
    # 换盘边（尾签 -> 替换盘首签）
    # ------------------------------------------------------------------
    def _build_replacement_edges(self) -> None:
        for node in self._nodes.values():
            if node.kind != HEAD_NODE:
                continue
            head = node.head
            assert head is not None

            predecessor = self._tails_by_digest.get(head.old_tail_digest)
            if predecessor is None:
                # 首签引用的尾签根本不在证据集中：无法形成跨盘边，
                # 该首签作为悬空根节点保留并登记。
                self._findings.append(
                    Finding(
                        code="orphan_head",
                        message=(
                            f"首签 {node.node_id} 引用的旧盘尾签摘要 "
                            f"{head.old_tail_digest} 不在证据集中，"
                            "换盘前身份无法核实"
                        ),
                        related_id=node.node_id,
                    )
                )
                continue

            gap = self._classify_replacement(predecessor, node, head)
            self._store_edge(predecessor.node_id, node.node_id, gap)

    def _classify_replacement(
        self, predecessor: _Node, node: _Node, head: HeadSignature
    ) -> Gap:
        problems: List[str] = []

        # 1) 首签声明的旧盘身份必须与尾签盘一致。
        if head.old_disk_id != predecessor.disk_id:
            problems.append(
                f"首签声明旧盘 {head.old_disk_id} 与尾签实际盘 "
                f"{predecessor.disk_id} 不一致"
            )

        # 2) 换盘把硬件计数从零开始，合规首签计数器必须为 0。
        if head.counter != 0:
            problems.append(
                f"替换盘首签计数器为 {head.counter}，换盘后应从 0 开始"
            )

        # 3) 维护记录必须存在且编号被首签明确绑定。
        record = self._maintenance_by_event.get(head.maintenance_event_id)
        if record is None:
            problems.append(
                f"维护记录 {head.maintenance_event_id} 缺失，"
                "双签绑定不成立"
            )
            return Gap(
                predecessor.node_id,
                node.node_id,
                GapKind.INSUFFICIENT_EVIDENCE,
                "；".join(problems),
            )

        # 4) 维护记录必须明确绑定重置前后的两段身份（盘身份 + 两端锚点）。
        if record.old_disk_id != head.old_disk_id:
            problems.append(
                f"维护记录旧盘 {record.old_disk_id} 与首签声明旧盘 "
                f"{head.old_disk_id} 不一致"
            )
        if record.new_disk_id != head.new_disk_id:
            problems.append(
                f"维护记录新盘 {record.new_disk_id} 与首签新盘 "
                f"{head.new_disk_id} 不一致"
            )
        if record.old_tail_digest != head.old_tail_digest:
            problems.append("维护记录绑定的旧盘尾签摘要与首签引用不一致")
        if record.new_head_digest != head.anchor_digest:
            problems.append("维护记录绑定的新盘首签摘要与实际首签不一致")
        if record.old_disk_id != predecessor.disk_id:
            problems.append(
                f"维护记录旧盘 {record.old_disk_id} 与尾签实际盘 "
                f"{predecessor.disk_id} 不一致"
            )

        if problems:
            return Gap(
                predecessor.node_id,
                node.node_id,
                GapKind.INSUFFICIENT_EVIDENCE,
                "；".join(problems),
                maintenance_event_id=record.event_id,
                retroactive=record.retroactive,
            )

        return Gap(
            predecessor.node_id,
            node.node_id,
            GapKind.APPROVED_REPLACEMENT,
            (
                f"换盘经双人维护记录 {record.event_id} 核准，"
                "首签与维护记录明确绑定重置前后两段盘身份与摘要锚点"
            ),
            maintenance_event_id=record.event_id,
            retroactive=record.retroactive,
        )

    # ------------------------------------------------------------------
    # 图与链
    # ------------------------------------------------------------------
    def _store_edge(self, predecessor_id: str, successor_id: str, gap: Gap) -> None:
        self._adjacency.setdefault(predecessor_id, []).append(successor_id)
        self._gaps_by_edge[(predecessor_id, successor_id)] = gap

    def _enumerate_chains(self) -> List[Chain]:
        successors = {
            pred: set(succs) for pred, succs in self._adjacency.items()
        }
        all_nodes = set(self._nodes)
        has_predecessor = {succ for succs in successors.values() for succ in succs}
        roots = sorted(all_nodes - has_predecessor)

        chains: List[Chain] = []
        chain_index = 0

        def walk(node_id: str, path: List[str]) -> None:
            nonlocal chain_index
            next_nodes = sorted(successors.get(node_id, ()))
            if not next_nodes:
                chain_index += 1
                chains.append(self._build_chain(chain_index, path))
                return
            for successor_id in next_nodes:
                walk(successor_id, path + [successor_id])

        for root in roots:
            walk(root, [root])

        return chains

    def _build_chain(self, index: int, path: Sequence[str]) -> Chain:
        gap_ids: List[str] = []
        open_gap_ids: List[str] = []
        for predecessor_id, successor_id in zip(path, path[1:]):
            gap = self._gaps_by_edge[(predecessor_id, successor_id)]
            edge_id = f"{predecessor_id}->{successor_id}"
            gap_ids.append(edge_id)
            if gap.is_open:
                open_gap_ids.append(edge_id)
        return Chain(
            chain_id=f"chain-{index:04d}",
            node_ids=tuple(path),
            gap_ids=tuple(gap_ids),
            open_gap_ids=tuple(open_gap_ids),
        )


def review(review_input: ReviewInput) -> ReviewResult:
    """便捷函数：对 :class:`ReviewInput` 执行一次离线复核。"""

    return OfflineReviewer(review_input).run()
